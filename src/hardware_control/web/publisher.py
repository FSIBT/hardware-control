"""Publish instrument parameters and alarms of a running App to an hc_web server.

The timer tick and the alarm slots run in the main (Qt) thread. They put what
they read on a ``queue.Queue``; a worker thread owns the ``Backlog`` (SQLite,
single thread only), pushes with ``WebClient`` and reports the result back with
the ``status_changed`` signal. The worker never touches a Qt object other than
emitting that signal.
"""

import collections
import hashlib
import logging
import math
import queue
import re
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

from platformdirs import user_data_dir
from PyQt6.QtCore import QLockFile, QObject, QTimer, pyqtSignal

from ..base.images import to_jpeg
from .backlog import Backlog, Batch
from hc_web.client import WebClient, WebClientConflict, WebClientError

logger = logging.getLogger(__name__)

CHANNEL_PATTERN = re.compile(r"[A-Za-z0-9_.-]{1,64}")
KINDS = ("sampled", "state")
MAX_BACKOFF = 300.0
MAX_INTERVAL = 86400.0  # the server accepts no longer one
BATCH_SIZE = 500
PRUNE_INTERVAL = 3600.0
# Seconds a time may be ahead of the server's clock, or one interval if that is
# longer. The server rejects a push with a later time.
FUTURE_LIMIT = 60.0
MAX_PENDING = 10000  # items the worker keeps in memory if the backlog fails
_STOP = object()  # queue marker: the worker should finish
_UNKNOWN_STATES = ("None", "nan")


def default_backlog_file(url: str, token: str) -> Path:
    """The default backlog file for pushing to ``url`` with ``token``.

    It depends on the target only (the server and the id of the token, never
    the secret), not on the App: a restarted App finds the rows that were still
    waiting when the previous run ended.
    """
    parts = urllib.parse.urlsplit(url)
    target = f"{parts.scheme.lower()}://{parts.netloc.lower()}{parts.path.rstrip('/')}"
    token_id = token.split(".", 1)[0] if "." in token else ""
    digest = hashlib.sha256(f"{target}|{token_id}".encode()).hexdigest()[:16]
    directory = Path(user_data_dir("hardware-control", "lbnl")) / "web_backlog"
    return directory / f"{digest}.sqlite"


def _sampled_value(raw) -> float | None:
    """``raw`` as a finite float, else None (unknown)."""
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) else None


def _state_value(raw) -> str | None:
    """``raw`` as the string of a state channel, None for unknown."""
    if raw is None or (isinstance(raw, str) and raw in _UNKNOWN_STATES):
        return None
    if isinstance(raw, float) and not math.isfinite(raw):
        return None
    return str(raw)


class _Picture:
    """The newest picture of a stream that waits to be sent."""

    def __init__(self, name: str, label: str | None, interval: float) -> None:
        self.name = name
        self.label = label
        self.interval = interval
        # (array, monotonic time): a thread of the App adds, the worker takes
        self.newest: collections.deque = collections.deque(maxlen=1)
        self.due = 0.0  # monotonic
        self.error = ""  # the last one, to report it only once

    def add(self, data) -> None:
        """Remember a picture. This is called for every one, so it has to be fast."""
        self.newest.append((data, time.monotonic()))

    def failed(self, error: Exception) -> None:
        if str(error) != self.error:
            self.error = str(error)
            logger.warning(f"cannot send the picture {self.name!r}: {error}")


class _Worker:
    """What the worker thread does. Owns the backlog; no Qt except ``emit``."""

    def __init__(
        self,
        client: WebClient,
        backlog_file: Path,
        run: str,
        interval: float,
        channels: list,
        items: queue.Queue,
        stopping: threading.Event,
        emit,
        pictures: list[_Picture] | None = None,
    ) -> None:
        self.client = client
        self.pictures = [] if pictures is None else pictures  # shared, see channels
        self.backlog_file = backlog_file
        self.run_id = run
        self.interval = interval
        self.channels = channels  # shared: the publisher adds or replaces items
        self.items = items
        self.stopping = stopping
        self.emit = emit
        self.deadline = 0.0  # monotonic, set by stop() for the final push
        self.latched: tuple = ()
        self.failures = 0
        self.next_attempt = 0.0  # monotonic
        self.backlog: Backlog | None = None
        # items taken from the queue that the backlog could not store yet
        self.pending: collections.deque = collections.deque()
        self.last_count = 0
        self.store_retry_at = 0.0  # monotonic, after a backlog error
        self.started = time.time()  # nothing of this run is older
        self.declared: list = []  # the channels as the backlog knows them
        self.lock: QLockFile | None = None  # held while the file is in use

    # -- thread -------------------------------------------------------------

    def run(self) -> None:
        try:
            self._open_backlog()
            self._loop()
        except Exception:
            logger.exception("web publisher worker failed")
            self._emit("error", 0, "web publisher worker failed, see the log")
        finally:
            if self.backlog is not None:
                try:
                    self.backlog.close()
                except Exception:
                    logger.exception("cannot close the web backlog")
            if self.lock is not None:
                self.lock.unlock()

    def _emit(self, state: str, count: int, message: str) -> None:
        """Report the status. If the QObject is gone, ask the worker to stop."""
        try:
            self.emit(state, count, message)
        except RuntimeError:
            self.stopping.set()

    def _open_backlog(self) -> None:
        try:
            self.backlog_file.parent.mkdir(parents=True, exist_ok=True)
            self._lock_file()
            self.backlog = Backlog(self.backlog_file)
        except Exception as e:
            logger.warning(
                f"cannot open web backlog {self.backlog_file}: {e}; "
                "buffering in memory only"
            )
            self.backlog = Backlog(Path(":memory:"))
            self._emit("error", 0, f"cannot open {self.backlog_file}: {e}")

    def _lock_file(self) -> None:
        """Make sure that no other program uses the backlog file.

        Two programs with the same token have the same file, and each would
        send the rows of the other one. The lock of a program that crashed does
        not count.
        """
        lock = QLockFile(f"{self.backlog_file}.lock")
        lock.setStaleLockTime(0)
        if lock.tryLock(0):
            self.lock = lock
            return
        if lock.error() != QLockFile.LockError.LockFailedError:
            raise OSError(f"cannot create the lock file {lock.fileName()}")
        _ok, pid, host, name = lock.getLockInfo()
        raise RuntimeError(
            f"it is in use by {name or 'another program'} (process {pid} on "
            f"{host or 'this computer'}, lock file {lock.fileName()}). Does another "
            "program publish with the same token?"
        )

    def _loop(self) -> None:
        next_prune = time.monotonic() + PRUNE_INTERVAL
        while not self.stopping.is_set():
            now = time.monotonic()
            retrying = self.failures > 0
            wait = (self.next_attempt if retrying else next_prune) - now
            try:
                item = self.items.get(timeout=max(wait, 0.0))
            except queue.Empty:
                item = None
            if item is _STOP:
                break
            stop_seen = False
            if item is not None:
                self._keep(item)
                stop_seen = self._drain()
            if stop_seen or self.stopping.is_set():
                break
            now = time.monotonic()
            if self._store_pending() and now >= self.next_attempt:
                ok, count = self._guard(self.backlog.count, self._latest_time())
                if ok and count > 0:
                    self._flush()
                elif ok:
                    self.failures = 0  # nothing waits: no failure to retry
                self._send_pictures()
            if now >= next_prune:
                if self._guard(self.backlog.prune, time.time())[0]:
                    next_prune = now + PRUNE_INTERVAL
        self._drain()
        self._store_pending()
        self._final_push()

    def _drain(self) -> bool:
        """Take everything queued. True if the stop marker came."""
        while True:
            try:
                item = self.items.get_nowait()
            except queue.Empty:
                return False
            if item is _STOP:
                return True
            self._keep(item)

    def _keep(self, item) -> None:
        points, ticks, events, latched = item
        self.latched = latched
        self.pending.append((points, ticks, events))
        while len(self.pending) > MAX_PENDING:
            self.pending.popleft()
            logger.warning(
                f"web backlog cannot store rows, dropped the oldest of {MAX_PENDING}"
            )

    def _store_pending(self) -> bool:
        """Add the kept items to the backlog. False if that failed (kept)."""
        if self.pending and time.monotonic() < self.store_retry_at:
            return False
        while self.pending:
            try:
                channels = list(self.channels)
                if channels != self.declared:
                    self.backlog.declare(channels)
                    self.declared = channels
                self.backlog.add(*self.pending[0], self.interval)
            except Exception as e:
                self._storage_failed(e)
                return False
            self.pending.popleft()
        return True

    def _guard(self, function, *args):
        """``(True, result)``, or ``(False, None)`` after a backlog error."""
        try:
            return True, function(*args)
        except Exception as e:
            self._storage_failed(e)
            return False, None

    def _backoff(self) -> None:
        delay = min(self.interval * 2**self.failures, MAX_BACKOFF)
        self.failures = min(self.failures + 1, 30)
        self.next_attempt = time.monotonic() + delay

    def _storage_failed(self, error: Exception) -> None:
        logger.warning(f"web backlog error: {error}")
        self._backoff()
        self.store_retry_at = self.next_attempt
        self._emit("error", self.last_count + len(self.pending), f"backlog: {error}")

    def _count(self) -> int:
        try:
            self.last_count = self.backlog.count()
        except Exception as e:
            logger.warning(f"cannot count the web backlog: {e}")
        return self.last_count

    # -- pushing ------------------------------------------------------------

    def _body(self, batch: Batch, shutdown: bool) -> dict:
        channels = list(self.channels)
        # Rows of an earlier run can belong to a channel that this one does not
        # publish. The server has to know what it is, and that it is not current.
        current = {c["name"] for c in channels}
        channels += [
            {**c, "active": False} for c in batch.channels if c["name"] not in current
        ]
        return {
            "run": self.run_id,
            "sent_at": time.time(),
            "interval": batch.interval or self.interval,
            "channels": channels,
            "points": batch.points,
            "ticks": batch.ticks,
            "events": batch.events,
            "latched": list(self.latched),
            "shutdown": shutdown,
        }

    def _latest_time(self) -> float:
        """Rows with a later time wait: the clock was, or is now, wrong."""
        return time.time() + max(FUTURE_LIMIT, self.interval)

    def _drop_wrong_times(self, answer: dict) -> None:
        """Drop rows from the future, judged by the clock of the server.

        They were recorded while the clock of this computer was ahead. Without
        this they would be sent, with the wrong time, once that time comes.
        """
        now = answer.get("now")
        if not isinstance(now, int | float):
            return
        ok, rows = self._guard(
            self.backlog.drop_after, now + max(FUTURE_LIMIT, self.interval)
        )
        if ok and rows:
            logger.warning(
                f"dropped {rows} rows with a time in the future, recorded while "
                "the clock of this computer was wrong"
            )

    def _drop_overlap(self, answer: dict) -> None:
        """Drop the rows recorded while another run was publishing (a 409).

        They would mix with the ones of the other run once that one stops. Rows
        of an earlier run of this program stay, and so do the ones since the
        server last heard the other run: it may have crashed.
        """
        try:
            now = float(answer["now"])
            start, end = answer["active"]
            shift = time.time() - now  # from the server's clock to this one
            start = self.started if start is None else max(self.started, start + shift)
            end = float(end) + shift
        except (KeyError, TypeError, ValueError):
            return
        ok, rows = self._guard(self.backlog.drop_between, start, end)
        if ok and rows:
            logger.warning(
                f"dropped {rows} rows recorded while another program published "
                "the same experiment"
            )

    def _nothing_accepted(self) -> WebClientError | None:
        """The error if the server does not even accept a push without rows."""
        try:
            self.client.push(self._body(Batch(), shutdown=False))
        except WebClientError as e:
            return e
        return None

    def _flush(self) -> None:
        """Push the backlog batch by batch; on a failure back off.

        A row is only dropped if the server says that it will never accept it,
        and accepts others. To find such a row, and if a batch is too large
        (413), the rows are sent in smaller batches. Any other failure keeps
        the rows, also an error that did not come from the server itself but
        e.g. from a proxy.
        """
        backlog = self.backlog
        pushed = False
        rejected = None
        size = largest = BATCH_SIZE
        while not self.stopping.is_set():
            ok, batch = self._guard(backlog.take, size, self._latest_time())
            if not ok:
                return
            rows = len(batch)
            if rows == 0:
                break
            try:
                answer = self.client.push(self._body(batch, shutdown=False))
            except WebClientError as e:
                if rows > 1 and e.status == 413:
                    size = largest = rows // 2
                    continue
                if rows > 1 and e.status == 400 and e.permanent:
                    size = rows // 2
                    continue
                if not (e.status in (400, 413) and e.permanent):
                    if e.status == 409:
                        self._drop_overlap(e.answer)
                    self._failed(e)
                    return
                if not pushed:
                    error = self._nothing_accepted()
                    if error is not None:
                        self._failed(error)
                        return
                    pushed = True
                logger.warning(f"web server rejected a row, dropped it: {e}")
                rejected = str(e)
            except Exception as e:  # not a request error: keep rows, back off
                logger.exception("web push failed")
                self._failed(e)
                return
            else:
                pushed = True
                size = min(2 * size, largest)
                self._drop_wrong_times(answer)
            if not self._guard(backlog.remove, batch)[0]:
                return
            # Many batches take a while: store what came in the meantime.
            self._drain()
            if not self._store_pending():
                return
        if pushed or rejected is not None:
            self.failures = 0
            self.next_attempt = 0.0
            count = self._count()
            if rejected is not None:
                self._emit("error", count, rejected)
            else:
                self._emit("connected", count, f"Connected to {self.client.url}")

    def _send_pictures(self) -> None:
        """Send the pictures that are due, if the server accepts our data.

        Old ones are not kept: if this fails, the newest one is sent later.
        """
        for picture in list(self.pictures):
            if self.failures or self.stopping.is_set():
                return
            now = time.monotonic()
            if now < picture.due or not picture.newest:
                continue
            data, taken = item = picture.newest.popleft()
            picture.due = now + picture.interval
            try:
                jpeg = to_jpeg(data)
                age = time.monotonic() - taken
                self.client.send_picture(picture.name, jpeg, picture.label, age)
                picture.error = ""
            except WebClientError as e:
                picture.failed(e)
                if e.status is None and not picture.newest:
                    picture.newest.append(item)  # no answer: try it again
            except Exception as e:  # e.g. the array is not a picture
                picture.failed(e)

    def _failed(self, error: Exception) -> None:
        count = self._count()
        self._backoff()
        status = getattr(error, "status", None)
        if isinstance(error, WebClientConflict) or not (
            isinstance(error, WebClientError) and (status is None or status >= 500)
        ):
            logger.warning(f"web push rejected: {error}")
            self._emit("error", count, str(error))
        else:
            logger.warning(f"web push failed, buffering {count} rows: {error}")
            self._emit("buffering", count, str(error))

    def _final_push(self) -> None:
        """Best effort: send what is left, the last batch with ``shutdown``.

        The client's timeout is lowered for this and put back afterwards.
        """
        backlog = self.backlog
        timeout = self.client.timeout
        size = BATCH_SIZE
        try:
            while True:
                remaining = self.deadline - time.monotonic()
                if remaining <= 0:
                    return
                self.client.timeout = min(timeout, remaining)
                until = self._latest_time()
                batch = backlog.take(size, until)
                rows = len(batch)
                last = backlog.count(until) <= rows
                try:
                    self.client.push(self._body(batch, shutdown=last))
                except WebClientError as e:
                    if e.status == 413 and rows > 1:
                        size = rows // 2
                        continue
                    logger.warning(f"final web push failed: {e}")
                    return
                backlog.remove(batch)
                if last:
                    return
        except Exception:
            logger.exception("final web push failed")
        finally:
            self.client.timeout = timeout


class WebPublisher(QObject):
    """Pushes chosen instrument parameters and alarms of ``app`` to hc_web.

    Register parameters with ``publish()``, then call ``start()``. Pushes go
    out every ``interval`` seconds; while the server cannot be reached the data
    is kept in a backlog file and sent later.

    ``status_changed(state, count, message)`` is emitted when a push was tried:
    ``state`` is "connected", "buffering" (cannot reach the server, ``count``
    rows are waiting) or "error" (the server refused, e.g. another run of this
    experiment is live).
    """

    status_changed = pyqtSignal(str, int, str)

    def __init__(
        self,
        app,
        url: str,
        token: str,
        interval: float = 10.0,
        backlog_file: Path | None = None,
        verify_tls: bool = True,
    ) -> None:
        super().__init__()
        if not interval > 0:
            raise ValueError("interval must be positive")
        if interval > MAX_INTERVAL:
            raise ValueError(f"interval must be at most {MAX_INTERVAL:.0f} s")
        self.app = app
        self.interval = float(interval)
        self.backlog_file = (
            Path(backlog_file)
            if backlog_file is not None
            else default_backlog_file(url, token)
        )
        self.client = WebClient(url, token, verify_tls=verify_tls)
        self.status: tuple[str, int, str] = (
            "buffering",
            0,
            "waiting for the first push",
        )
        self.run_id: str | None = None

        self._channels: list[dict] = []  # declared to the server, read by the worker
        # per channel: instrument, parameter, and what the user chose for it
        self._sources: list[tuple[str, str, dict]] = []
        self._pictures: list[_Picture] = []
        self._latched: tuple = ()
        self._queue: queue.Queue | None = None
        self._thread: threading.Thread | None = None
        self._worker: _Worker | None = None
        self._old_thread: threading.Thread | None = None  # one stop() did not end
        self._stopping: threading.Event | None = None
        self._quit_connected = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self.tick)

        # stored first, so that other receivers see the new status
        self.status_changed.connect(self._set_status)
        alarms = app.alarm_manager
        alarms.alarm_triggered.connect(self._alarm_triggered)
        alarms.alarm_cleared.connect(self._alarm_cleared)

    # -- setup --------------------------------------------------------------

    def publish(
        self,
        instrument: str,
        parameter: str,
        channel: str | None = None,
        kind: str | None = None,
        unit: str | None = None,
        label: str | None = None,
    ) -> None:
        """Send a parameter to the server.

        Parameters
        ----------
        instrument
            The name of the instrument
        parameter
            The name of the parameter
        channel
            The name of the channel on the server, by default
            ``<instrument>_<parameter>``
        kind
            "sampled" for a number, e.g. a voltage, or "state" for a text such as
            "on". All values are sent, but the server keeps only the changes of
            a state. By default this depends on the type that the driver
            declares: a text and True/False are a state, everything else is
            sampled.
        unit
            By default the unit that the App knows, see
            :meth:`~hardware_control.base.App.App.get_unit`
        label
            What the web pages show, by default the name from
            :meth:`~hardware_control.base.App.App.set_name`
        """
        if channel is None:
            channel = f"{instrument}_{parameter}"
        if not CHANNEL_PATTERN.fullmatch(channel):
            raise ValueError(
                f"channel name {channel!r} must be 1-64 characters of "
                "A-Z a-z 0-9 _ . -; pass channel= to choose another one"
            )
        if kind is not None and kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, got {kind!r}")
        for name, text in (("unit", unit), ("label", label)):
            if text is not None and not isinstance(text, str):
                raise TypeError(f"{name} must be a string or None, got {text!r}")
        if any(c["name"] == channel for c in self._channels):
            raise ValueError(f"channel {channel!r} is already published")
        self.app.add_auto_update_instrument_parameter(instrument, parameter)
        chosen = {"name": channel, "kind": kind, "unit": unit, "label": label}
        self._sources.append((instrument, parameter, chosen))
        self._channels.append(self._describe(instrument, parameter, chosen))

    def _describe(self, instrument: str, parameter: str, chosen: dict) -> dict:
        """Fill in what the user did not choose for a channel."""
        app = self.app
        channel = dict(chosen)
        if channel["kind"] is None:
            is_state = app.get_parameter_description(instrument, parameter).type in (
                bool,
                str,
            )
            channel["kind"] = "state" if is_state else "sampled"
        if channel["unit"] is None:
            channel["unit"] = app.get_unit(instrument, parameter) or None
        if channel["label"] is None:
            channel["label"] = app.get_name(instrument, parameter, default="") or None
        return channel

    def _update_channels(self) -> None:
        """Names can change, and remote instruments describe themselves later."""
        for i, source in enumerate(self._sources):
            channel = self._describe(*source)
            if channel != self._channels[i]:
                # a new dictionary: the worker may be reading the old one
                self._channels[i] = channel

    def publish_picture(
        self,
        instrument: str,
        stream: str,
        channel: str | None = None,
        label: str | None = None,
        interval: float = 60.0,
    ) -> None:
        """Send the newest picture of a stream now and then, e.g. of a camera.

        The server only keeps the newest one. It is sent as a JPEG with at most
        1600 pixels in width and height. Nothing is sent if there is no new picture.

        Parameters
        ----------
        instrument
            The name of the instrument
        stream
            The name of the stream, see :meth:`~hardware_control.base.App.App.on_data`
        channel
            The name of the picture on the server, by default
            ``<instrument>_<stream>``
        label
            What the web pages show, by default the name of the picture
        interval
            Seconds between two pictures. They are sent together with the other
            data, so not more often than with the ``interval`` of the publisher.
        """
        if channel is None:
            channel = f"{instrument}_{stream}"
        if not CHANNEL_PATTERN.fullmatch(channel):
            raise ValueError(
                f"channel name {channel!r} must be 1-64 characters of "
                "A-Z a-z 0-9 _ . -; pass channel= to choose another one"
            )
        if label is not None and not isinstance(label, str):
            raise TypeError(f"label must be a string or None, got {label!r}")
        if not interval > 0:
            raise ValueError("interval must be positive")
        if any(p.name == channel for p in self._pictures):
            raise ValueError(f"the picture {channel!r} is already published")
        picture = _Picture(channel, label, interval)
        # not in the GUI thread, which has nothing to do for this
        self.app.on_data(instrument, stream, picture.add, in_thread=True)
        self._pictures.append(picture)

    def start(self) -> None:
        """Start the timer and the worker thread, with a new run id."""
        if self._thread is not None:
            logger.warning("web publisher is already running")
            return
        if self._old_thread is not None and self._old_thread.is_alive():
            raise RuntimeError(
                "the worker of the previous run is still finishing; "
                "wait a moment before start()"
            )
        self.run_id = uuid.uuid4().hex
        self._queue = queue.Queue()
        self._stopping = threading.Event()
        self._worker = _Worker(
            self.client,
            self.backlog_file,
            self.run_id,
            self.interval,
            self._channels,
            self._queue,
            self._stopping,
            self.status_changed.emit,
            self._pictures,
        )
        self._thread = threading.Thread(
            target=self._worker.run, name="web-publisher", daemon=True
        )
        self._thread.start()
        if not self._quit_connected:
            self.app.aboutToQuit.connect(self.stop)
            self._quit_connected = True
        self._timer.start(max(1, round(self.interval * 1000)))

    def stop(self, timeout: float = 3.0) -> None:
        """Send a final push with ``shutdown`` (best effort) and end the worker.

        Safe to call more than once, or without ``start()``. Returns after
        ``timeout`` seconds at the latest.
        """
        self._timer.stop()
        thread, self._thread = self._thread, None
        if thread is None:
            return
        worker, queue_, stopping = self._worker, self._queue, self._stopping
        self._queue = None
        worker.deadline = time.monotonic() + 0.8 * timeout
        stopping.set()
        queue_.put(_STOP)
        thread.join(timeout)
        if thread.is_alive():
            logger.warning("web publisher worker did not finish in time")
            self._old_thread = thread
            self._save_queue(worker, queue_)

    def _save_queue(self, worker: _Worker, queue_: queue.Queue) -> None:
        """Store what the worker did not take yet, it still waits for the server.

        The next start sends it. Nothing to do if the worker does not use the
        file: another program does.
        """
        if worker.lock is None:
            return
        items = []
        while True:
            try:
                item = queue_.get_nowait()
            except queue.Empty:
                break
            if item is not _STOP:
                items.append(item)
        if not items:
            return
        try:
            backlog = Backlog(self.backlog_file)
            try:
                backlog.declare(list(self._channels))
                for points, ticks, events, _latched in items:
                    backlog.add(points, ticks, events, self.interval)
            finally:
                backlog.close()
        except Exception:
            logger.exception(f"cannot store {len(items)} readings for the web monitor")

    # -- main thread slots --------------------------------------------------

    def _set_status(self, state: str, count: int, message: str) -> None:
        self.status = (state, count, message)

    def _alarm_name(self, alarm) -> str:
        """The name of an alarm on the server."""
        return alarm.alias or self.app.get_name(
            alarm.instrument,
            alarm.parameter,
            default=f"{alarm.instrument}:{alarm.parameter}",
        )

    def _latched_aliases(self) -> tuple:
        alarms = self.app.alarm_manager.alarms
        return tuple(self._alarm_name(a) for a in alarms if a.latched)

    def _instrument_offline(self, instrument: str) -> bool:
        """True if the App knows that ``instrument`` is offline.

        Then the value the App still holds is the last one read, not current.
        Not in dummy mode (no hardware is contacted) and not for a virtual
        instrument (no ONLINE parameter, its values are set by the program).
        """
        app = self.app
        if app.dummy or instrument in app.virtual_instruments:
            return False
        try:
            return app.get_instrument_parameter(instrument, "ONLINE") is False
        except Exception as e:
            logger.debug(f"cannot read {instrument}:ONLINE: {e}")
            return False

    def tick(self) -> None:
        """Read the published parameters and queue them for the worker."""
        queue_ = self._queue
        if queue_ is None:
            return
        self._update_channels()
        t = time.time()
        points = []
        offline: dict[str, bool] = {}
        for (instrument, parameter, _), description in zip(
            self._sources, self._channels, strict=True
        ):
            channel, kind = description["name"], description["kind"]
            if instrument not in offline:
                offline[instrument] = self._instrument_offline(instrument)
            try:
                raw = self.app.get_instrument_parameter(instrument, parameter)
            except Exception as e:
                logger.debug(f"cannot read {instrument}:{parameter}: {e}")
                raw = None
            if offline[instrument]:
                raw = None  # the stored value is old: unknown, not current
            if kind == "sampled":
                points.append({"channel": channel, "t": t, "v": _sampled_value(raw)})
                continue
            # Every tick, not only on a change: the server stores a value only
            # if it differs from the stored one or the time in between has a
            # gap, so a repeat costs nothing, while after a gap (a restart, a
            # long outage) the state is known again from the next tick.
            points.append({"channel": channel, "t": t, "v": _state_value(raw)})
        self._latched = self._latched_aliases()
        queue_.put((points, [t], [], self._latched))

    def _queue_event(self, alarm, action: str) -> None:
        queue_ = self._queue
        if queue_ is None:
            return
        t = time.time()
        event = {
            "t": t,
            "alarm": self._alarm_name(alarm),
            "action": action,
            "message": alarm.condition,
        }
        self._latched = self._latched_aliases()
        queue_.put(([], [], [event], self._latched))

    def _alarm_triggered(self, alarm) -> None:
        self._queue_event(alarm, "triggered")

    def _alarm_cleared(self, alarm) -> None:
        self._queue_event(alarm, "cleared")
