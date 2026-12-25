"""Streams: pictures and traces that go from a driver directly to a function.

A driver creates a stream with :meth:`~.base.Instrument.Instrument.add_stream` and sends
data with :meth:`~.base.Instrument.Instrument.send_stream`. A program uses it with
:meth:`~.base.App.App.on_data`.

Only very few arrays wait at any time, since they can be large. If a function is too slow,
either the oldest one is dropped, or the driver waits.
"""

from collections import deque
from collections.abc import Callable
import logging
import threading
import time
from typing import Any

import zmq

from .messages import Data, More, Subscribe

logger = logging.getLogger(__name__)

MODES = ("latest", "every")
# seconds until a driver that waits is reported in the log
SLOW_TIME = 5.0
# arrays on their way from another program for the mode "latest"
LATEST_ON_THE_WAY = 2


class UserFunction:
    """A function of the user. Errors are logged, but the same one only once in a row."""

    def __init__(self, function: Callable[[Any], Any], where: str) -> None:
        self.function = function
        self.where = where
        self.name = getattr(function, "__name__", type(function).__name__)
        self._last_error = ""

    def __call__(self, data: Any) -> Any:
        """Return the result, or None after an error."""
        try:
            result = self.function(data)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            if error != self._last_error:
                logger.exception(
                    f"Error in the function '{self.name}' for {self.where}"
                )
                self._last_error = error
            return None
        self._last_error = ""
        return result


class Receiver:
    """The data that waits for a single function.

    Parameters
    ----------
    where
        The name of the stream, for messages in the log
    every
        If True, :meth:`put` waits if there is no room. Otherwise only the newest array
        is kept.
    max_waiting
        How many arrays can wait
    """

    def __init__(self, where: str, every: bool, max_waiting: int = 2) -> None:
        if max_waiting < 1:
            raise ValueError("max_waiting must be at least 1")
        self.where = where
        self.every = every
        self.max_waiting = max_waiting if every else 1
        self.dropped = 0
        self.closed = False
        self._queue: deque = deque()
        self._condition = threading.Condition()

    @property
    def waiting(self) -> int:
        """How many arrays wait for the function."""
        return len(self._queue)

    def put(self, data: Any, force: bool = False) -> None:
        """Add data. Any thread can call this.

        With ``force`` this does not wait, but can exceed the limit.
        """
        start = time.monotonic()
        reported = False
        while not self._try_put(data, force):
            self._wait()
            if not reported and time.monotonic() - start > SLOW_TIME:
                logger.warning(f"{self.where} waits, since a function is slow")
                reported = True

    def _try_put(self, data: Any, force: bool) -> bool:
        with self._condition:
            if self.closed:
                self.dropped += 1
                return True
            if len(self._queue) >= self.max_waiting:
                if not self.every:
                    self._queue.popleft()
                    self.dropped += 1
                elif not force:
                    return False
            self._queue.append(data)
            self._condition.notify_all()
        self._notify()
        return True

    def _wait(self) -> None:
        """Wait for a short time until there can be room."""
        with self._condition:
            self._condition.wait_for(
                lambda: self.closed or len(self._queue) < self.max_waiting, timeout=1
            )

    def _notify(self) -> None:
        """Called after data was added, in the thread that added it."""

    def take(self, timeout: float | None = 0) -> Any:
        """Return the oldest data, or None if there is none in time."""
        with self._condition:
            self._condition.wait_for(lambda: self._queue or self.closed, timeout)
            if not self._queue:
                return None
            data = self._queue.popleft()
            self._condition.notify_all()
            return data

    def close(self, discard: bool = True) -> None:
        """Accept no more data. A driver that waits continues."""
        with self._condition:
            self.closed = True
            if discard:
                self.dropped += len(self._queue)
                self._queue.clear()
            self._condition.notify_all()


class Stream:
    """A stream of an instrument, in the program where the instrument runs."""

    def __init__(
        self,
        name: str,
        read: Callable[[], Any] | None = None,
        interval: float = 0.0,
        dummy_return: Any = None,
    ) -> None:
        self.name = name
        self.read = read
        self.interval = interval
        self.dummy_return = dummy_return
        self.next_read = 0.0
        self.read_failed = False
        # of the instrument, can change the data
        self.functions: tuple[UserFunction, ...] = ()
        self.receivers: tuple[Receiver, ...] = ()

    @property
    def is_used(self) -> bool:
        """True if anything needs the data."""
        return bool(self.functions or self.receivers)

    @property
    def dropped(self) -> int:
        """How many arrays were dropped."""
        return sum(receiver.dropped for receiver in self.receivers)

    def add(self, receiver: Receiver) -> None:
        """Send all new data also to this receiver."""
        # a new tuple, since the thread of the instrument can be using the old one
        self.receivers = (*self.receivers, receiver)

    def remove(self, receiver: Receiver) -> None:
        """Don't send data to this receiver anymore."""
        self.receivers = tuple(r for r in self.receivers if r is not receiver)


class RemoteStream:
    """A stream of an instrument in another program, as the App sees it.

    The other program only sends as many arrays as we ask for. So neither the network nor
    this program can fill up, and all functions share the same data.
    """

    def __init__(self, name: str) -> None:
        self.name = name
        self.receivers: tuple[Receiver, ...] = ()
        self._dropped = self._dropped_before = 0
        self._mode = "off"
        self._on_the_way = 0

    add = Stream.add
    remove = Stream.remove

    @property
    def dropped(self) -> int:
        """How many arrays were dropped, here and in the other program."""
        return (
            self._dropped_before
            + self._dropped
            + sum(receiver.dropped for receiver in self.receivers)
        )

    def connected(self) -> None:
        """Called after a new connection, the other program knows nothing about us."""
        self._dropped_before += self._dropped
        self._dropped = 0
        self._mode = "off"
        self._on_the_way = 0

    def handle(self, message: Data) -> None:
        """Pass on new data."""
        self._on_the_way = max(0, self._on_the_way - 1)
        self._dropped = message.dropped
        for receiver in self.receivers:
            receiver.put(message.value, force=True)

    def _wanted(self) -> int:
        """How many arrays there is room for."""
        every = [r for r in self.receivers if r.every]
        if every:
            return min(r.max_waiting - r.waiting for r in every)
        return LATEST_ON_THE_WAY - max(r.waiting for r in self.receivers)

    def update(self, send: Callable[[Any], None]) -> None:
        """Tell the other program what we need now, if that has changed."""
        mode = "off"
        if self.receivers:
            mode = "every" if any(r.every for r in self.receivers) else "latest"
        if mode != self._mode:
            send(Subscribe(self.name, mode))
            self._mode = mode
        if mode == "off":
            self._on_the_way = 0
            return
        more = self._wanted() - self._on_the_way
        if more > 0:
            send(More(self.name, more))
            self._on_the_way += more


class AppReceiver(Receiver):
    """The data that waits in a remote program until the App asks for it.

    Only the thread of the main loop can use the connection. ``wait`` is called if this
    thread itself has to wait for the App.
    """

    def __init__(self, where: str, every: bool, wait: Callable[[], None]) -> None:
        super().__init__(where, every, max_waiting=1)
        self.wanted = 0
        self._wait_for_app = wait
        self._thread = threading.get_ident()

    def _wait(self) -> None:
        if threading.get_ident() == self._thread:
            self._wait_for_app()
        else:
            super()._wait()


def ask_remote_streams(remote: Any, streams: list[RemoteStream]) -> None:
    """Ask another program for the data that we have room for."""
    if not remote.connected:
        return
    try:
        for stream in streams:
            stream.update(remote.send)
    except zmq.Again:
        logger.debug("'%s' does not take messages, trying again later", remote.name)
