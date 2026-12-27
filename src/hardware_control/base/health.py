"""Information about how the program and its instruments are doing.

All instruments run as threads of one process, so the operating system only
knows the CPU time of each one. Memory can only be given for the whole program.
"""

from dataclasses import dataclass
import datetime
import logging
import time

import psutil

logger = logging.getLogger(__name__)

# A driver reports its online state every 5 s. After this many seconds
# without any message its thread is busy, e.g. waiting for an instrument.
NOT_RESPONDING_TIME = 15.0


@dataclass(frozen=True)
class InstrumentHealth:
    """The state of a single instrument. ``None`` stands for unknown."""

    name: str
    remote: bool
    """The instrument runs in another program"""
    state: str
    """"online", "offline", "not responding", "stopped" (the thread ended) or "dummy
    mode differs" (the instrument runs in another program, in the other mode)"""
    last_message: float | None
    """Seconds since the last message from the instrument"""
    queue: int | None
    """Number of requests that wait for the instrument"""
    cpu: float | None
    """CPU usage of the thread since the last call, in percent of one core"""
    dropped: int = 0
    """Number of arrays of streams that a function did not get, since it was slow"""


@dataclass(frozen=True)
class ProgramHealth:
    """The state of the whole program. ``None`` stands for unknown."""

    cpu: float | None
    """CPU usage since the last call, in percent of one core"""
    memory: int | None
    """Memory in bytes (resident set size)"""
    threads: int | None
    uptime: float
    """Seconds since the App was created"""


class HealthMonitor:
    """Collects the state of an :class:`~hardware_control.base.App.App`.

    This does not need any widgets. Usage of the CPU is given for the time
    between two calls of :meth:`collect`, so the first call cannot return it.

    Parameters
    ----------
    app
        The main app
    """

    def __init__(self, app) -> None:
        self.app = app
        self._process = psutil.Process()
        self._last_time: float | None = None
        self._last_cpu: dict[int | str, float] = {}

    def reset(self) -> None:
        """Forget the last call, so that the next one starts a new measurement."""
        self._last_time = None
        self._last_cpu = {}

    def _cpu_times(self) -> dict[int | str, float]:
        """CPU seconds of every thread, by native id, and of the "program"."""
        times: dict[int | str, float] = {}
        try:
            total = self._process.cpu_times()
            times["program"] = total.user + total.system
            for thread in self._process.threads():
                times[thread.id] = thread.user_time + thread.system_time
        except (psutil.Error, OSError) as e:  # e.g. not allowed on macOS
            logger.debug(f"cannot read all CPU times: {e}")
        return times

    def collect(self) -> tuple[ProgramHealth, list[InstrumentHealth]]:
        """Return the state of the program and of all instruments.

        Virtual instruments are left out, since they don't have a thread.
        """
        now = time.monotonic()
        cpu_times = self._cpu_times()
        elapsed = None if self._last_time is None else now - self._last_time
        last_cpu = self._last_cpu
        self._last_time, self._last_cpu = now, cpu_times

        def cpu(key: int | str | None) -> float | None:
            if not elapsed or key not in cpu_times or key not in last_cpu:
                return None
            return max(0.0, 100 * (cpu_times[key] - last_cpu[key]) / elapsed)

        try:
            memory = self._process.memory_info().rss
            threads = self._process.num_threads()
        except (psutil.Error, OSError):
            memory = threads = None
        uptime = datetime.datetime.now(datetime.UTC) - self.app.birth_time
        program = ProgramHealth(cpu("program"), memory, threads, uptime.total_seconds())

        adapters = {t.name: t for t in self.app.threads}
        instruments = [
            self._instrument(name, adapters.get(name), now, cpu)
            for name in self.app.list_instruments()
            if name not in self.app.virtual_instruments
        ]
        return program, instruments

    def _instrument(self, name: str, adapter, now: float, cpu) -> InstrumentHealth:
        last = self.app.last_messages.get(name)
        age = None if last is None else now - last
        state = "online" if self.app.is_online(name) else "offline"
        remote = name in self.app._remote_instruments
        dropped = self.app.get_dropped_data(name)
        if remote and self.app._remote_instruments[name].dummy_differs:
            state = "dummy mode differs"
        if remote or adapter is None:
            return InstrumentHealth(name, remote, state, age, None, None, dropped)

        if not adapter.is_alive():
            state = "stopped"
        elif age is not None and age > NOT_RESPONDING_TIME:
            state = "not responding"
        queue = sum(len(messages) for messages in adapter.priority_queue.values())
        return InstrumentHealth(
            name, False, state, age, queue, cpu(adapter.native_id), dropped
        )
