"""A world couples the simulated instruments of an App in dummy mode.

Example::

    world = hc.simulation.World(app)
    world.follow(("hv", "CH0_V_SET"), ("hv", "CH0_V_OUT"), Ramp(1000))
    world.follow(
        ("heater", "CH1_I_OUT"), ("gauge", "PRESSURE"), Lag(30), scale=torr
    )
    world.compute(("detector", "RATE"), rate, inputs=[("hv", "CH0_V_OUT")])
    world.events(("scope", "breakdown"), rate=0.1)
    app.simulation.world = world

Every 0.1 s the App asks the world what its targets read, and sends these values
to the instruments, also to those in other programs. The inputs are the values the
App has: the value read, or, for a parameter that is only set, the value set. So
the App must read the inputs, e.g. for a widget, a dataset, or ``on_change``. The
values of the targets are in the units of the instrument, like those of a
simulator: they go through ``dummy_reply``, the post hooks, and the faults of the
instrument.
"""

from __future__ import annotations

import logging
import math
import random
import threading
from collections.abc import Callable, Iterable
from types import SimpleNamespace
from typing import Any

from .blocks import Block
from .simulator import Fault, FaultHolder

logger = logging.getLogger(__name__)

# (instrument, parameter), and (instrument, fault) for events
Target = tuple[str, str]

# at most this many events of one kind in a step, since each is a request
MAX_EVENTS = 10


def _poisson(generator: random.Random, mean: float) -> int:
    """A random number of events, with ``mean`` on average."""
    if mean <= 0:
        return 0
    limit = math.exp(-mean)
    count, product = 0, generator.random()
    while product > limit and count < MAX_EVENTS:
        count += 1
        product *= generator.random()
    return count


class World(FaultHolder):
    """The coupling of the simulated instruments of an App, only in dummy mode.

    ``faults`` lists the faults of the world, e.g. a vacuum leak, which appear as
    those of the instrument "world"; a fault ``name`` is started by
    ``start_<name>(fault_id, now, **params)`` and stopped by
    ``stop_<name>(fault_id, now, **params)``, as in a
    :class:`~.simulator.Simulator`. A subclass can override :meth:`values` to
    compute anything the helpers cannot. ``seed`` makes events repeatable.
    """

    faults: dict[str, Fault] = {}

    def __init__(self, app: Any, seed: int | None = None) -> None:
        self.app = app
        self.random = random.Random(seed)
        self.lock = threading.RLock()
        self.active: dict[int, tuple[str, dict]] = {}
        self._rules: list[tuple[Target, Callable[[float], Any]]] = []
        self._events: list[tuple[Target, Callable[[], Any], dict[str, Any]]] = []
        self._time: float | None = None
        # what failed, to log it once until it works again
        self._bad: set[Any] = set()

    def value(self, instrument: str, parameter: str) -> Any:
        """The value the App has: the value read, else the value set; or None."""
        entry = getattr(self.app, "_data", {}).get(instrument, {}).get(parameter)
        if not isinstance(entry, dict):
            return None
        value = entry.get("read_value")
        return entry.get("set_value") if value is None else value

    def _inputs(self, inputs: Iterable[Target]) -> list[Any] | None:
        """The values of ``inputs``, or None if one has no value yet."""
        values = [self.value(*source) for source in inputs]
        return None if any(value is None for value in values) else values

    def follow(
        self,
        source: Target,
        target: Target,
        block: Block | None = None,
        scale: Callable[[Any], Any] | None = None,
    ) -> None:
        """``target`` reads ``source``, through ``block`` and then ``scale``.

        E.g. ``Ramp(1000)`` goes to the value of ``source`` at 1000 per second;
        ``scale`` turns the result into the units of ``target``.
        """

        def follow_value(now: float) -> Any:
            value = self.value(*source)
            if value is None:
                return None
            if block is not None:
                # the world gives the target of the block
                value = block.value(SimpleNamespace(_dummy_sent={None: value}), now)  # type: ignore[arg-type]
            return value if scale is None else scale(value)

        self._rules.append((tuple(target), follow_value))  # type: ignore[arg-type]

    def compute(
        self, target: Target, function: Callable[..., Any], inputs: Iterable[Target]
    ) -> None:
        """``target`` reads ``function(*values of inputs)``.

        If an input has no value yet, or the function returns None, the target
        reads its own value.
        """
        inputs = [tuple(source) for source in inputs]

        def compute_value(now: float) -> Any:
            values = self._inputs(inputs)  # type: ignore[arg-type]
            return None if values is None else function(*values)

        self._rules.append((tuple(target), compute_value))  # type: ignore[arg-type]

    def events(
        self,
        target: Target,
        rate: float | Callable[..., float | None],
        inputs: Iterable[Target] = (),
        parameters: dict[str, Any] | None = None,
    ) -> None:
        """Trigger the fault ``target`` = (instrument, fault) at random times.

        ``rate`` is the number of events per second, or a function of the values
        of ``inputs`` that returns it, e.g. breakdowns that depend on the
        voltage. Each event triggers the fault once with ``parameters``, e.g.
        ``{"channel": 0}`` for a breakdown that the simulator of the instrument
        shows in the next trace of channel 0 and then ends.
        """
        inputs = [tuple(source) for source in inputs]

        def event_rate() -> Any:
            if not callable(rate):
                return rate
            values = self._inputs(inputs)  # type: ignore[arg-type]
            return None if values is None else rate(*values)

        self._events.append((tuple(target), event_rate, dict(parameters or {})))  # type: ignore[arg-type]

    def state(self) -> dict:
        """Return the inner state, e.g. for the fault tab; empty by default."""
        return {}

    def _failed(self, key: Any, what: str, error: Exception) -> None:
        if key in self._bad:
            return
        self._bad.add(key)
        logger.error(f"world: {what} failed: {type(error).__name__}: {error}")

    def values(self, now: float) -> dict[Target, Any]:
        """What the targets read at ``now``; None for their own values.

        Override it to compute anything else, and add to ``super().values(now)``.
        """
        result: dict[Target, Any] = {}
        for target, rule in self._rules:
            try:
                result[target] = rule(now)
            except Exception as e:
                self._failed(target, f"the value of {target[0]} {target[1]}", e)
                result[target] = None
            else:
                self._bad.discard(target)
        return result

    def step(self, now: float) -> dict[Target, Any]:
        """Trigger the events since the last step; return :meth:`values`."""
        seconds = 0.0 if self._time is None else max(now - self._time, 0.0)
        self._time = now
        for (instrument, fault), event_rate, parameters in self._events:
            key = ("events", instrument, fault)
            try:
                rate = event_rate()
                count = 0 if rate is None else _poisson(self.random, rate * seconds)
                for _ in range(count):
                    self.app.simulation.trigger_later(instrument, fault, **parameters)
            except Exception as e:
                self._failed(key, f"the event {fault} of {instrument}", e)
            else:
                if count:
                    self._bad.discard(key)
        with self.lock:
            return self.values(now)
