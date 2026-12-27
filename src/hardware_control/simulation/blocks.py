"""Building blocks for the values of instruments in dummy mode.

A block computes a value in the units of the instrument from the values that were
set, when it is read. It needs no thread or timer. Use it as the ``dummy_return``
of a parameter::

    self.add_parameter(
        "CH1_V_OUT",
        read_command="VMON?",
        dummy_return=Ramp(follow="CH1_V_SET", rate=13) + Noise(0.1),
    )
"""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..base.Instrument import Instrument


class Block:
    """A value of an instrument in dummy mode; blocks can be added with ``+``."""

    def value(self, instrument: Instrument, now: float) -> float:
        """Return the value at the time ``now``, in the units of the instrument."""
        raise NotImplementedError

    def advance(self, instrument: Instrument, now: float) -> None:
        """Bring the block up to the time ``now``, before a value it follows changes."""

    def follows(self) -> set[str]:
        """The parameters whose set values the block follows."""
        return set()

    def __add__(self, other: Block) -> Block:
        return Sum(self, other)


class Sum(Block):
    """The sum of blocks."""

    def __init__(self, *blocks: Block) -> None:
        self.blocks = blocks

    def value(self, instrument: Instrument, now: float) -> float:
        return sum(block.value(instrument, now) for block in self.blocks)

    def advance(self, instrument: Instrument, now: float) -> None:
        for block in self.blocks:
            block.advance(instrument, now)

    def follows(self) -> set[str]:
        return set().union(*(block.follows() for block in self.blocks))


class _Follower(Block):
    """A block that moves towards the value set for another parameter.

    Until that parameter is set, the block stays at ``start``.
    """

    def __init__(self, follow: str, start: float) -> None:
        self.follow = follow
        self._value = float(start)
        self._time: float | None = None

    def target(self, instrument: Instrument) -> float:
        """The value set for the parameter that is followed, after its pre hooks."""
        sent: Any = instrument._dummy_sent.get(self.follow, self._value)
        return float(sent)

    def value(self, instrument: Instrument, now: float) -> float:
        if self._time is not None and now > self._time:
            self._value = self.move(
                self._value, self.target(instrument), now - self._time
            )
        self._time = now
        return self._value

    def advance(self, instrument: Instrument, now: float) -> None:
        self.value(instrument, now)

    def follows(self) -> set[str]:
        return {self.follow}

    def move(self, value: float, target: float, seconds: float) -> float:
        """Return the value ``seconds`` later."""
        raise NotImplementedError


class Ramp(_Follower):
    """Goes to the value set for ``follow`` at ``rate`` units per second."""

    def __init__(self, follow: str, rate: float, start: float = 0.0) -> None:
        super().__init__(follow, start)
        self.rate = abs(rate)

    def move(self, value: float, target: float, seconds: float) -> float:
        step = self.rate * seconds
        if abs(target - value) <= step:
            return target
        return value + math.copysign(step, target - value)


class Lag(_Follower):
    """Approaches the value set for ``follow`` exponentially, with time constant ``tau``."""

    def __init__(self, follow: str, tau: float, start: float = 0.0) -> None:
        if not tau > 0:
            raise ValueError(f"Lag: tau must be above 0 s, not {tau}")
        super().__init__(follow, start)
        self.tau = tau

    def move(self, value: float, target: float, seconds: float) -> float:
        return value + (target - value) * (1 - math.exp(-seconds / self.tau))


class Noise(Block):
    """Gaussian noise with the standard deviation ``sigma``."""

    def __init__(self, sigma: float) -> None:
        self.sigma = sigma

    def value(self, instrument: Instrument, now: float) -> float:
        return random.gauss(0, self.sigma) if self.sigma else 0.0
