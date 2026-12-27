"""The clock of the simulation."""

import time


class Clock:
    """The time of the simulation in seconds, from ``time.monotonic``."""

    def now(self) -> float:
        """Return the time in seconds."""
        return time.monotonic()


class ManualClock(Clock):
    """A clock that only moves when it is told to, for tests.

    Example::

        clock = ManualClock()
        instrument._clock = clock
        clock.advance(3600)  # a ramp of an hour takes no time
    """

    def __init__(self, start: float = 0.0) -> None:
        self._now = start

    def now(self) -> float:
        """Return the time in seconds."""
        return self._now

    def advance(self, seconds: float) -> None:
        """Move the clock forward."""
        self._now += seconds
