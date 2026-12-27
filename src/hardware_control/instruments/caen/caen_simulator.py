"""The simulator of the CAEN R series in dummy mode.

Each channel ramps towards its set voltage while it is on, and towards 0 while
it is off. The output is limited by the set current into the load (constant
current); after ``trip_time`` at the limit the channel trips, and its output
goes to 0 at once (``POWER_DOWN`` KILL) or ramps down (RAMP). The state is
computed when a value is read, so a trip between two reads happened at its
time. All values are in the units of the instrument: V, uA, V/s.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import TYPE_CHECKING, Any

from ...simulation import (
    NOT_SIMULATED,
    Fault,
    Simulator,
    simulates,
    simulates_set,
)

if TYPE_CHECKING:
    from ...base.Instrument import Instrument

DEFAULT_LOAD = 1e9
"""The load in ohm of a channel that the setting ``load`` does not name."""

STATUS_BITS = {
    "ON_OFF": 1,
    "RAMPING_UP": 2,
    "RAMPING_DOWN": 4,
    "OVER_CURRENT": 8,
    "MAX_VOLTAGE": 64,
    "TRIPPED": 128,
    "KILL": 2048,
}


@dataclass
class Channel:
    """The state of one channel at the time ``t``."""

    on: bool = False
    v_set: float = 0.0
    i_set: float = 15.0  # uA
    ramp_up: float = 13.0
    ramp_down: float = 13.0
    v_max: float = 3000.0
    power_down: str = "KILL"
    v: float = 0.0
    t: float | None = None
    # the time the output reached the current limit, while it stays there
    limited_since: float | None = None
    tripped: bool = False
    killed: bool = False
    slow: bool = False
    # faults that end when the channel is switched on again
    ending: tuple[int, ...] = ()

    def goal(self, load: float) -> tuple[float, float]:
        """The voltage the output moves to, and the current limit in V."""
        if not self.on:
            return 0.0, math.inf
        limit = self.i_set * 1e-6 * load
        return min(self.v_set, self.v_max, limit), limit

    def rates(self) -> tuple[float, float]:
        """The ramp rates up and down in V/s."""
        factor = 0.1 if self.slow else 1.0
        return self.ramp_up * factor, self.ramp_down * factor

    def at_limit(self, load: float) -> bool:
        """Whether the current limit holds the output below the set voltage."""
        goal, limit = self.goal(load)
        return self.on and limit < min(self.v_set, self.v_max) and self.v >= goal

    def trip(self) -> None:
        self.on = False
        self.tripped = True
        self.limited_since = None
        if self.power_down == "KILL":
            self.v = 0.0


class CaenSimulator(Simulator):
    """A CAEN R series with a resistive load on each channel.

    Settings: ``load``, a dict of channel to ohm (1 Gohm for the others), and
    ``trip_time`` in s at the current limit before a channel trips.
    """

    settings = {"load": {}, "trip_time": 1.0}
    faults = {
        "over_current": Fault("The channel trips at once.", channel=int),
        "slow_ramp": Fault("The channel ramps 10 times slower.", channel=int),
        "kill": Fault("The channel is killed: off, 0 V at once.", channel=int),
    }

    def __init__(self, instrument: Instrument, **settings: Any) -> None:
        super().__init__(instrument, **settings)
        count = sum(
            1
            for name in instrument.read_commands
            if name.startswith("CH") and name.endswith("_V_OUT")
        )
        self.channels = [Channel() for _ in range(count)]
        self.faults = {
            name: Fault(fault.description, channel=range(count))
            for name, fault in type(self).faults.items()
        }

    def update_settings(self, now: float, **values: Any) -> None:
        """Bring every channel up to ``now`` with the old load, then change it."""
        # before the channels advance, so that a wrong value changes nothing
        self.check_settings(values)
        with self.lock:
            for channel in range(len(self.channels)):
                self.channel(channel, now)
            super().update_settings(now, **values)

    def check_settings(self, values: dict[str, Any]) -> None:
        """Also check that ``load`` maps channels to ohm, e.g. ``{0: 5e6}``."""
        super().check_settings(values)
        load = values.get("load", {})
        for channel, ohm in load.items():
            if not isinstance(channel, int) or isinstance(channel, bool):
                raise ValueError(f"load: the channel {channel!r} is not a number")
            if not isinstance(ohm, int | float) or isinstance(ohm, bool) or ohm <= 0:
                raise ValueError(
                    f"load: {ohm!r} for channel {channel} is not a resistance in ohm"
                )

    def load(self, channel: int) -> float:
        return float(self.settings["load"].get(channel, DEFAULT_LOAD))

    def channel(self, channel: int, now: float) -> Channel:
        """The state of a channel at ``now``."""
        c = self.channels[channel]
        self._advance(c, self.load(channel), now)
        return c

    def _advance(self, c: Channel, load: float, now: float) -> None:
        """Move the state of a channel to ``now``, event by event."""
        if c.t is None or now <= c.t:
            c.t = now if c.t is None else c.t
            return
        # a few events (limit, trip, end of a ramp) at most; the bound is a guard
        for _ in range(100):
            if c.t >= now:
                return
            goal, limit = c.goal(load)
            if c.on and c.v > limit:
                c.v = limit  # a lower set current pulls the output down at once
            if c.at_limit(load):
                if c.limited_since is None:
                    c.limited_since = c.t
            else:
                c.limited_since = None
            up, down = c.rates()
            reach = math.inf
            if c.v < goal and up > 0:
                reach = c.t + (goal - c.v) / up
            elif c.v > goal and down > 0:
                reach = c.t + (c.v - goal) / down
            trip = math.inf
            if c.limited_since is not None:
                trip = c.limited_since + self.settings["trip_time"]
            t_next = min(now, reach, trip)
            dt = t_next - c.t
            if c.v < goal:
                c.v = min(goal, c.v + up * dt)
            elif c.v > goal:
                c.v = max(goal, c.v - down * dt)
            c.t = t_next
            if t_next == reach:
                c.v = goal
                if c.at_limit(load) and c.limited_since is None:
                    c.limited_since = t_next
            if t_next == trip:
                c.trip()
        c.t = now

    def _status(self, channel: int, now: float) -> int:
        c = self.channel(channel, now)
        goal, _limit = c.goal(self.load(channel))
        bits = {
            "ON_OFF": c.on,
            "RAMPING_UP": c.v < goal,
            "RAMPING_DOWN": c.v > goal,
            "OVER_CURRENT": c.limited_since is not None,
            "MAX_VOLTAGE": c.v_set > c.v_max,
            "TRIPPED": c.tripped,
            "KILL": c.killed,
        }
        return sum(STATUS_BITS[name] for name, value in bits.items() if value)

    # readings; the status pattern comes last, since the first match wins

    @simulates("CH{channel}_V_OUT")
    def v_out(self, now: float, channel: int) -> float:
        return self.channel(channel, now).v

    @simulates("CH{channel}_I_OUT")
    def i_out(self, now: float, channel: int) -> float:
        c = self.channel(channel, now)
        return min(c.v / self.load(channel) * 1e6, c.i_set)

    @simulates("CH{channel}_V_SET")
    def v_set(self, now: float, channel: int) -> float:
        return self.channels[channel].v_set

    @simulates("CH{channel}_I_SET")
    def i_set(self, now: float, channel: int) -> float:
        return self.channels[channel].i_set

    @simulates("CH{channel}_RAMP_UP")
    @simulates("CH{channel}_RAMP_UPDOWN")
    def ramp_up(self, now: float, channel: int) -> float:
        return self.channels[channel].ramp_up

    @simulates("CH{channel}_RAMP_DOWN")
    def ramp_down(self, now: float, channel: int) -> float:
        return self.channels[channel].ramp_down

    @simulates("CH{channel}_V_MAX")
    def v_max(self, now: float, channel: int) -> float:
        return self.channels[channel].v_max

    @simulates("CH{channel}_POWER_DOWN")
    def power_down(self, now: float, channel: int) -> str:
        return self.channels[channel].power_down

    @simulates("CH{channel}_{name}")
    def status(self, now: float, channel: int, name: str) -> Any:
        """The bitmask, for ENABLE, STATUS and each status bit."""
        if name in ("ENABLE", "STATUS") or name in self.instrument.status:
            return self._status(channel, now)
        return NOT_SIMULATED

    # sets: the value comes after the pre hooks

    @simulates_set("CH{channel}_ENABLE")
    def set_enable(self, value: str, now: float, channel: int) -> None:
        c = self.channel(channel, now)
        c.on = value == "ON"
        if c.on:
            c.tripped = c.killed = False
            for fault_id in c.ending:
                self.end(fault_id)
            c.ending = ()

    def _set(self, channel: int, now: float, **values: Any) -> None:
        c = self.channel(channel, now)
        for name, value in values.items():
            setattr(c, name, value)

    @simulates_set("CH{channel}_V_SET")
    def set_v_set(self, value: float, now: float, channel: int) -> None:
        self._set(channel, now, v_set=float(value))

    @simulates_set("CH{channel}_I_SET")
    def set_i_set(self, value: float, now: float, channel: int) -> None:
        self._set(channel, now, i_set=float(value))

    @simulates_set("CH{channel}_RAMP_UP")
    def set_ramp_up(self, value: float, now: float, channel: int) -> None:
        self._set(channel, now, ramp_up=float(value))

    @simulates_set("CH{channel}_RAMP_DOWN")
    def set_ramp_down(self, value: float, now: float, channel: int) -> None:
        self._set(channel, now, ramp_down=float(value))

    @simulates_set("CH{channel}_V_MAX")
    def set_v_max(self, value: float, now: float, channel: int) -> None:
        self._set(channel, now, v_max=float(value))

    @simulates_set("CH{channel}_POWER_DOWN")
    def set_power_down(self, value: str, now: float, channel: int) -> None:
        self._set(channel, now, power_down=str(value))

    # faults

    def start_over_current(self, fault_id: int, now: float, channel: int) -> None:
        c = self.channel(channel, now)
        c.trip()
        c.ending += (fault_id,)

    def start_slow_ramp(self, fault_id: int, now: float, channel: int) -> None:
        self._set(channel, now, slow=True)

    def stop_slow_ramp(self, fault_id: int, now: float, channel: int) -> None:
        self._set(channel, now, slow=False)

    def start_kill(self, fault_id: int, now: float, channel: int) -> None:
        c = self.channel(channel, now)
        c.on = False
        c.killed = True
        c.limited_since = None
        c.v = 0.0
        c.ending += (fault_id,)

    def state(self) -> dict:
        """Each channel: on, the output in V and uA, and the status bits."""
        now = self.instrument._clock.now()
        state = {}
        for channel in range(len(self.channels)):
            status = self._status(channel, now)
            state[channel] = {
                "on": self.channels[channel].on,
                "v_out": self.v_out(now, channel),
                "i_out": self.i_out(now, channel),
                "status": [n for n, bit in STATUS_BITS.items() if status & bit],
            }
        return state
