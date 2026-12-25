"""Call the functions of the user for the data of a stream, see :mod:`.stream`."""

from collections.abc import Callable
import logging
import threading
import time
from typing import Any

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal

from .stream import Receiver, UserFunction

logger = logging.getLogger(__name__)

# milliseconds for the rest of the GUI between two calls
MIN_PAUSE = 5


class FunctionReceiver(Receiver):
    """Calls a function with the data of a stream.

    This is what :meth:`~.base.App.App.on_data` returns.

    Attributes
    ----------
    dropped : int
        How many arrays the function did not get, since it was too slow
    waiting : int
        How many arrays wait for the function
    """

    def __init__(
        self,
        function: Callable[[Any], Any],
        where: str,
        every: bool,
        max_waiting: int,
    ) -> None:
        super().__init__(where, every, max_waiting)
        self.function = UserFunction(function, where)
        self.on_stop: Callable[[], None] = lambda: None

    def stop(self) -> None:
        """Don't call the function anymore. What is still waiting is dropped."""
        self.on_stop()
        self.close()

    def finish(self, deadline: float) -> None:
        """Called when the program ends, after the instruments were stopped."""
        self.close()


class _Signal(QObject):
    """Lets other threads start something in the GUI thread."""

    new_data = pyqtSignal()


class GuiReceiver(FunctionReceiver):
    """Calls the function in the GUI thread, so that it can use widgets."""

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self._scheduled = False
        self._signal = _Signal()
        self._signal.new_data.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def _notify(self) -> None:
        with self._condition:
            if self._scheduled:
                return
            self._scheduled = True
        self._signal.new_data.emit()

    def _deliver(self) -> None:
        start = time.monotonic()
        data = self.take()
        if data is not None:
            self.function(data)
            del data
        with self._condition:
            self._scheduled = bool(self._queue)
            if not self._scheduled:
                return
        # a slow function gets at most half of the time, so that the GUI still reacts
        pause = int(1000 * (time.monotonic() - start))
        QTimer.singleShot(max(MIN_PAUSE, pause), self._deliver)


class ThreadReceiver(FunctionReceiver):
    """Calls the function in its own thread, for example to save the data."""

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self._thread = threading.Thread(
            target=self._run, name=f"data-{self.function.name}", daemon=True
        )
        self._thread.start()

    def _run(self) -> None:
        while (data := self.take(timeout=None)) is not None:
            self.function(data)
            # don't keep the memory until the next one arrives
            del data

    def finish(self, deadline: float) -> None:
        """Wait until the function got all data, e.g. until everything is saved."""
        self.close(discard=False)
        self._thread.join(max(0.0, deadline - time.monotonic()))
        if self._thread.is_alive():
            logger.error(
                f"{self.where}: '{self.function.name}' did not finish in time, "
                f"{self.waiting + 1} arrays are lost"
            )
