"""The condition of an alarm."""

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
import math
import time
from pathlib import Path
from typing import Any, ClassVar

COMPARATORS = {
    ">": lambda v, t: v > t,
    "≥": lambda v, t: v >= t,
    "<": lambda v, t: v < t,
    "≤": lambda v, t: v <= t,
}
SAME_COMPARATORS = {">=": "≥", "<=": "≤"}


@dataclass
class Alarm:
    """A condition for the value of a parameter, e.g. "the pressure is above 10".

    An alarm for a readback that does not follow its setpoint::

        Alarm("psu", "CH1_V", compare_to="CH1_V_SET", threshold=0.5, duration=10)

    goes off if the two differ by more than 0.5 for longer than 10 s.
    """

    instrument: str
    parameter: str
    alias: str = ""  # name for people, by default the one of the parameter
    comparator: str = ">"  # ">", "≥", "<", "≤"
    threshold: float = math.nan  # required
    duration: float = 0.0  # seconds the condition must hold
    # a sound file, or a function that gets the alarm. None only shows the alarm.
    action: str | Path | Callable[["Alarm"], Any] | None = None
    latched: bool = False  # becomes True when alarm fires
    _t0: float = 0.0  # private – when the limit was first crossed
    # also trigger if there is no new number for this many seconds (0 is off),
    # e.g. since the instrument is offline. Use a time that is several times
    # longer than the time between two updates.
    no_data_after: float = 0.0
    # Another parameter, e.g. the setpoint. The threshold is then for the difference
    # between the two, without its sign. Use "instrument:parameter" for a parameter
    # of another instrument.
    compare_to: str | None = None
    alarm_id: int = field(init=False)
    # when the alarm went off, as in time.time(), or None after it was cleared
    triggered_at: float | None = field(init=False, default=None)

    _next_id: ClassVar[int] = 0

    def __post_init__(self) -> None:
        self.comparator = SAME_COMPARATORS.get(self.comparator, self.comparator)
        if self.comparator not in COMPARATORS:
            raise ValueError(
                f"Unknown comparator '{self.comparator}', use one of"
                f" {', '.join(COMPARATORS)}"
            )
        if isinstance(self.threshold, str):
            self.threshold = float(self.threshold)
        if math.isnan(float(self.threshold)):
            raise ValueError("An alarm needs a threshold")
        Alarm._next_id += 1
        self.alarm_id = Alarm._next_id
        self.no_data = False  # True if the alarm triggered since there was no data
        self._last_data = time.monotonic()
        # When the condition was met, as [start, end] in seconds since 1970. The end
        # is None if it still is. Clearing the alarm does not change this.
        self.times: deque[list[float | None]] = deque(maxlen=1000)

    @property
    def reference(self) -> tuple[str, str] | None:
        """The instrument and the parameter of ``compare_to``."""
        if self.compare_to is None:
            return None
        instrument, separator, parameter = self.compare_to.partition(":")
        if separator:
            return instrument, parameter
        return self.instrument, self.compare_to

    @property
    def condition(self) -> str:
        """The condition as text, e.g. "psu:V > 10"."""
        value = f"{self.instrument}:{self.parameter}"
        if self.compare_to is not None:
            value = f"|{value} - {self.compare_to}|"
        return f"{value} {self.comparator} {self.threshold}"

    @property
    def is_met(self) -> bool:
        """True as long as the condition is met, also after the alarm was cleared."""
        return bool(self.times) and self.times[-1][1] is None

    def _set_met(self, is_met: bool, start: float) -> None:
        """Keep track of when the condition was met."""
        if is_met and not self.is_met:
            self.times.append([start, None])
        elif not is_met and self.is_met:
            self.times[-1][1] = time.time()

    def evaluate(self, value: Any, new_data: bool = True) -> bool:
        """Returns True when alarm becomes *newly* active.

        Note: once an alarm latches (``latched=True``), it stays latched even
        if the condition clears. It must be explicitly reset by calling
        :meth:`clear`. This is intentional — it ensures alarms are
        acknowledged by the user rather than silently auto-clearing.

        Parameters
        ----------
        value
            The new value, or the difference if there is a ``compare_to``
        new_data
            False if only the parameter in ``compare_to`` has a new value
        """

        try:
            v = float(value)
        except (TypeError, ValueError):
            return False

        if math.isnan(v):
            return False
        if new_data:
            self._last_data = time.monotonic()

        now = time.time()
        if not COMPARATORS[self.comparator](v, self.threshold):
            self._t0 = 0
            self._set_met(False, now)
            return False

        if self._t0 == 0:
            self._t0 = now
        if self.duration > 0 and (now - self._t0) < self.duration:
            return False
        self._set_met(True, self._t0)
        if self.latched:
            return False
        self.latched = True
        self.triggered_at = now
        return True  # NEWLY triggered

    def evaluate_no_data(self) -> bool:
        """Returns True when the alarm becomes *newly* active since there is no data."""
        if self.no_data_after <= 0 or self.latched:
            return False
        missing = time.monotonic() - self._last_data
        if missing < self.no_data_after:
            return False
        self._set_met(True, time.time() - missing)
        self.latched = True
        self.triggered_at = time.time()
        self.no_data = True
        return True

    def clear(self) -> None:
        """Reset the alarm. It goes off again if the condition is still met."""
        self.latched = False
        self.triggered_at = None
        self.no_data = False
        self._last_data = time.monotonic()
        self._t0 = 0.0
