"""``app.simulation``: faults and simulators of an App in dummy mode."""

from __future__ import annotations

import difflib
import inspect
import logging
import threading
import time
from typing import TYPE_CHECKING, Any

from .clock import Clock

if TYPE_CHECKING:
    from ..base.Instrument import Instrument
    from .simulator import Fault, Simulator
    from .world import World

# the name of the world in the lists of faults
WORLD = "world"


logger = logging.getLogger(__name__)

# seconds to wait for the answer of a program that runs an instrument
REMOTE_TIMEOUT = 2.0
# seconds after a missing answer in which requests to that program fail at once
REMOTE_QUIET = 10.0
# seconds to wait for the answer to a list of faults, which the GUI asks every second
REMOTE_LIST_TIMEOUT = 0.5


class SimulationError(Exception):
    """A request to the simulation that cannot be done; nothing was changed."""


def _describe(fault: Fault) -> dict[str, Any]:
    return {
        name: allowed.__name__ if isinstance(allowed, type) else list(allowed)
        for name, allowed in fault.parameters.items()
    }


def _type_name(allowed: Any) -> str | None:
    """The name of the type of a parameter, None for a list of choices."""
    if isinstance(allowed, type):
        return allowed.__name__
    return allowed if isinstance(allowed, str) else None


def _describe_row(row: dict[str, Any]) -> str:
    """One active fault as a line, e.g. ``3: caen over_current channel=0``."""
    params = " ".join(f"{name}={value}" for name, value in row["parameters"].items())
    return f"{row['id']}: {row['instrument']} {row['fault']} {params}".rstrip()


class InstrumentFaults:
    """The faults of one instrument as functions, e.g. ``sim["caen"].kill(channel=0)``.

    Each function triggers its fault and returns the id for ``sim.clear``.
    """

    def __init__(self, simulation: AppSimulation, instrument: str) -> None:
        self._simulation = simulation
        self._instrument = instrument

    def _faults(self) -> dict[str, tuple[dict[str, Any], str]]:
        return self._simulation._fault_table(self._instrument)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        faults = self._faults()
        if name not in faults:
            close = difflib.get_close_matches(name, list(faults), n=1)
            hint = f", did you mean '{close[0]}'?" if close else ""
            raise AttributeError(f"{self._instrument} has no fault '{name}'{hint}")
        parameters, description = faults[name]

        def trigger(*args: Any, **params: Any) -> int:
            if args:
                keywords = ", ".join(f"{key}=..." for key in parameters)
                raise TypeError(
                    f"a fault takes keyword arguments only: {name}({keywords})"
                )
            return self._simulation.trigger(self._instrument, name, **params)

        trigger.__name__ = name
        trigger.__doc__ = description
        trigger.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
            [
                inspect.Parameter(
                    key,
                    inspect.Parameter.KEYWORD_ONLY,
                    annotation=allowed
                    if _type_name(allowed) is not None
                    else inspect.Parameter.empty,
                )
                for key, allowed in parameters.items()
            ],
            return_annotation=int,
        )
        return trigger

    def __dir__(self) -> list[str]:
        return list(self._faults())

    def __repr__(self) -> str:
        lines = []
        for name, (parameters, description) in self._faults().items():
            params = ", ".join(
                key if _type_name(allowed) is None else f"{key}: {_type_name(allowed)}"
                for key, allowed in parameters.items()
            )
            lines.append((f"{name}({params})", description))
        width = max(len(call) for call, _ in lines)
        return "\n".join(f"{call.ljust(width)}  {text}" for call, text in lines)


class AppSimulation:
    """The simulation of the instruments of an App, only in dummy mode (--dummy).

    Example::

        fault = app.simulation.trigger("caen", "over_current", channel=2)
        app.simulation.active()
        app.simulation.clear(fault)
    """

    def __init__(self, app: Any) -> None:
        self._app = app
        self._clock: Clock = Clock()
        self._instruments: dict[str, Instrument] = {}
        self._last_id = 0
        self._id_lock = threading.Lock()
        # which instrument has a fault, by id
        self._owners: dict[int, str] = {}
        # programs whose missing answer was logged, to log it once
        self._unanswered: set[str] = set()
        self._world: World | None = None
        # instruments that have values of the world
        self._world_targets: set[str] = set()
        self._world_failed = False
        # targets of the world that do not exist, logged once
        self._unknown_targets: set[tuple[str, str]] = set()

    @property
    def clock(self) -> Clock:
        """The time of the simulation, a :class:`~.clock.ManualClock` in tests."""
        return self._clock

    @clock.setter
    def clock(self, clock: Clock) -> None:
        # blocks and simulators keep times of the clock they started with
        if self._instruments:
            raise SimulationError("replace the clock before instruments are added")
        self._clock = clock

    @property
    def world(self) -> World | None:
        """The :class:`~.world.World` that couples the instruments, or None.

        Replacing it gives the instruments back their own values, and ends the
        faults of the last world.
        """
        return self._world

    @world.setter
    def world(self, world: World | None) -> None:
        self._check()
        if self._world is not None:
            now = self.clock.now()
            for fault_id in list(self._world.active):
                self._world.clear(fault_id, now)
                self._owners.pop(fault_id, None)
        self._push({}, set(self._world_targets))
        self._world = world
        self._world_failed = False

    def step(self) -> None:
        """Send what the world computes to the instruments; the App calls it."""
        if self._world is None or not self._app.dummy:
            return
        try:
            values = self._world.step(self.clock.now())
        except Exception as e:
            if not self._world_failed:
                self._world_failed = True
                logger.error(f"the world failed: {type(e).__name__}: {e}")
            # its targets read their own values until it works again
            self._push({}, set(self._world_targets))
            return
        self._world_failed = False
        values = self._known(values)
        by_instrument: dict[str, dict[str, Any]] = {}
        for (instrument, parameter), value in values.items():
            by_instrument.setdefault(instrument, {})
            if value is not None:
                by_instrument[instrument][parameter] = value
        self._push(by_instrument, set(self._world_targets) | set(by_instrument))

    def _known(self, values: dict[tuple[str, str], Any]) -> dict[tuple[str, str], Any]:
        """The values of targets that exist; the others are logged once."""
        remotes = self._remotes()
        known = {}
        for (name, parameter), value in values.items():
            if name in self._instruments:
                instrument = self._instruments[name]
                exists = (
                    parameter in instrument.read_commands
                    or parameter in instrument.dummy_returns
                    or parameter in instrument.descriptions
                )
                problem = f"{name} has no parameter {parameter!r}"
            else:
                # the parameters of another program are checked there
                exists = name in remotes
                problem = f"there is no instrument {name!r}"
            if exists:
                known[(name, parameter)] = value
            elif (name, parameter) not in self._unknown_targets:
                self._unknown_targets.add((name, parameter))
                logger.warning(f"the world sets {name} {parameter}, but {problem}")
        return known

    def _push(self, values: dict[str, dict[str, Any]], instruments: set[str]) -> None:
        """Replace the world values of ``instruments``; the others are forgotten."""
        remotes = self._remotes()
        self._world_targets = set()
        for name in instruments:
            mine = values.get(name, {})
            if name in self._instruments:
                self._instruments[name].set_world_values(mine, replace=True)
            elif name in remotes:
                remotes[name].push_world(mine, clear=True)
            else:
                continue
            if mine:
                self._world_targets.add(name)

    def add(self, instrument: Instrument) -> None:
        """Simulate an instrument of the App with the clock; dummy mode only."""
        self._instruments[instrument.name] = instrument
        if not self._app.dummy:
            return
        try:
            instrument.start_simulation(self.clock)
        except Exception as e:
            # the program runs on, as it would without --dummy
            logger.error(f"{instrument.name}: runs without its simulator: {e}")
            instrument._clock = self.clock
            instrument._simulator = None

    def _check(self) -> None:
        if not self._app.dummy:
            raise SimulationError("only in dummy mode (--dummy)")

    def _instrument(self, name: str) -> Instrument:
        self._check()
        if name in self._instruments:
            return self._instruments[name]
        if name in self._remotes():
            raise SimulationError(f"{name} runs in another program")
        raise SimulationError(f"no instrument {name!r}")

    def _remotes(self) -> dict[str, Any]:
        """The connections to instruments in other programs, by name."""
        return getattr(self._app, "_remote_instruments", {})

    def _is_world(self, name: str) -> bool:
        self._check()
        return name == WORLD and self._world is not None

    def _remote(self, name: str) -> Any | None:
        """The connection to an instrument in another program, None for one of ours."""
        self._check()
        if name in self._instruments:
            return None
        return self._remotes().get(name)

    def _connected_remotes(self) -> list[str]:
        return [
            name
            for name, remote in self._remotes().items()
            if getattr(remote, "connected", False)
        ]

    def _ask(
        self, name: str, action: str, _timeout: float | None = None, **arguments: Any
    ) -> Any:
        """Ask the program that runs an instrument; wait for its answer.

        While it waits, the App handles the other messages of the instrument, which can
        run functions of the user, e.g. hooks.
        """
        remote = self._remotes()[name]
        if not remote.connected:
            raise SimulationError(f"{name} is offline")
        slow = f"{name} did not answer in time; it is asked again in a few seconds"
        if time.monotonic() < remote.simulation_quiet_until:
            raise SimulationError(slow)
        try:
            number = remote.ask_simulation(action, arguments)
        except RuntimeError as e:
            raise SimulationError(f"{name}: {e}") from None
        deadline = time.monotonic() + (REMOTE_TIMEOUT if _timeout is None else _timeout)
        while number not in remote.simulation_replies:
            if not remote.connected or remote.subscriber is None:
                remote.forget_simulation(number)
                raise SimulationError(f"{name} is offline")
            if time.monotonic() >= deadline:
                remote.forget_simulation(number)
                remote.simulation_quiet_until = time.monotonic() + REMOTE_QUIET
                raise SimulationError(slow)
            # the other messages of the instrument are handled meanwhile
            if remote.subscriber.poll(10):
                self._app._read_messages(name, remote.subscriber)
        reply = remote.simulation_replies.pop(number)
        if reply.error:
            raise SimulationError(f"{name}: {reply.error}")
        return reply.result

    def _ask_for_list(self, name: str, action: str) -> Any | None:
        """The answer of a program for a list, None if it fails, logged once."""
        try:
            result = self._ask(name, action, _timeout=REMOTE_LIST_TIMEOUT)
        except SimulationError as e:
            if name not in self._unanswered:
                self._unanswered.add(name)
                logger.warning(f"{e}; its faults are left out")
            return None
        self._unanswered.discard(name)
        return result

    def _new_id(self) -> int:
        """A new id for a remote instrument; it is used also if the request fails."""
        with self._id_lock:
            self._last_id += 1
            return self._last_id

    def _fault_table(self, name: str) -> dict[str, tuple[dict[str, Any], str]]:
        """The faults of an instrument: (parameters, description) by name."""
        if self._is_world(name):
            return {
                fault_name: (fault.parameters, fault.description)
                for fault_name, fault in self._world.faults.items()  # type: ignore[union-attr]
            }
        if self._remote(name) is not None:
            return {
                fault: (row["parameters"], row["description"])
                for fault, row in self._ask(name, "faults").items()
            }
        return {
            fault_name: (fault.parameters, fault.description)
            for fault_name, fault in self._instrument(name).simulation_faults().items()
        }

    def _simulator(self, name: str) -> Simulator:
        simulator = self._instrument(name)._simulator
        if simulator is None:
            raise SimulationError(f"{name} has no simulator")
        return simulator

    def __getitem__(self, instrument: str) -> InstrumentFaults:
        """The faults of an instrument as functions, e.g. ``sim["caen"].kill(...)``."""
        self._fault_table(instrument)
        return InstrumentFaults(self, instrument)

    def _ipython_key_completions_(self) -> list[str]:
        if not self._app.dummy:
            return []
        world = [WORLD] if self._world is not None else []
        return [*self._instruments, *self._remotes(), *world]

    def __repr__(self) -> str:
        if not self._app.dummy:
            return "The simulation works only in dummy mode (--dummy)."
        rows = self.active()
        lines = [_describe_row(row) for row in rows] or ["no active faults"]
        lines.append('sim.faults(), sim["instrument"].<fault>(...), sim.clear()')
        return "\n".join(lines)

    def faults(self) -> list[dict[str, Any]]:
        """The faults of all instruments, with their parameters and descriptions.

        Instruments in other programs that are offline are left out.
        """
        self._check()
        rows = [
            {
                "instrument": name,
                "fault": fault_name,
                "parameters": _describe(fault),
                "description": fault.description,
            }
            for name, instrument in self._instruments.items()
            for fault_name, fault in instrument.simulation_faults().items()
        ]
        if self._world is not None:
            rows.extend(
                {
                    "instrument": WORLD,
                    "fault": fault_name,
                    "parameters": _describe(fault),
                    "description": fault.description,
                }
                for fault_name, fault in self._world.faults.items()
            )
        for name in self._connected_remotes():
            faults = self._ask_for_list(name, "faults")
            rows.extend(
                {
                    "instrument": name,
                    "fault": fault_name,
                    "parameters": row["parameters"],
                    "description": row["description"],
                }
                for fault_name, row in (faults or {}).items()
            )
        return rows

    def trigger(self, instrument: str, fault: str, **params: Any) -> int:
        """Start a fault of an instrument and return its id."""
        if self._is_world(instrument):
            remote, target = None, self._world
        else:
            remote = self._remote(instrument)
            target = None if remote is not None else self._instrument(instrument)
        if target is None:
            # the App chooses the ids, also of instruments in other programs; it
            # does not wait with the lock held, since it handles other messages
            # meanwhile, and a remote program can start a fault whose answer was
            # missing, so its id is used anyway
            fault_id = self._new_id()
            self._ask(
                instrument, "trigger", fault_id=fault_id, fault=fault, parameters=params
            )
        else:
            with self._id_lock:
                fault_id = self._last_id + 1
                try:
                    if target is self._world:
                        target.trigger(fault_id, fault, params, self.clock.now())
                    else:
                        target.trigger_fault(fault_id, fault, params, self.clock.now())
                except ValueError as e:
                    raise SimulationError(f"{instrument}: {e}") from None
                self._last_id = fault_id
        self._owners[fault_id] = instrument
        return fault_id

    def trigger_later(self, instrument: str, fault: str, **params: Any) -> int:
        """Start a fault like :meth:`trigger`, without waiting for another program.

        For an instrument in another program, the request is only sent, and an
        error is logged there, so that e.g. the events of a world never block
        the App. Raises SimulationError if it cannot be sent.
        """
        remote = None if self._is_world(instrument) else self._remote(instrument)
        if remote is None:
            return self.trigger(instrument, fault, **params)
        if not remote.connected:
            raise SimulationError(f"{instrument} is offline")
        fault_id = self._new_id()
        try:
            remote.tell_simulation(
                "trigger", {"fault_id": fault_id, "fault": fault, "parameters": params}
            )
        except RuntimeError as e:
            raise SimulationError(f"{instrument}: {e}") from None
        self._owners[fault_id] = instrument
        return fault_id

    def active(self) -> list[dict[str, Any]]:
        """The faults that are active now, oldest first.

        Instruments in other programs that are offline are left out.
        """
        self._check()
        rows = []
        for name in self._connected_remotes():
            for fault_id, fault, params in self._ask_for_list(name, "active") or []:
                rows.append(
                    {
                        "id": fault_id,
                        "instrument": name,
                        "fault": fault,
                        "parameters": params,
                    }
                )
                # also one whose answer was missing can be cleared
                self._owners.setdefault(fault_id, name)
                with self._id_lock:
                    self._last_id = max(self._last_id, fault_id)
        for name, instrument in self._instruments.items():
            for fault_id, (fault, params) in instrument.active_faults().items():
                rows.append(
                    {
                        "id": fault_id,
                        "instrument": name,
                        "fault": fault,
                        "parameters": params,
                    }
                )
        if self._world is not None:
            with self._world.lock:
                active = dict(self._world.active)
            rows.extend(
                {
                    "id": fault_id,
                    "instrument": WORLD,
                    "fault": fault,
                    "parameters": params,
                }
                for fault_id, (fault, params) in active.items()
            )
        return sorted(rows, key=lambda row: row["id"])

    def clear(self, fault_id: int | None = None) -> None:
        """Stop a fault, or all faults without an id."""
        self._check()
        now = self.clock.now()
        if fault_id is None:
            cleared = set(self._instruments)
            for instrument in self._instruments.values():
                for one in list(instrument.active_faults()):
                    instrument.clear_fault(one, now)
            if self._world is not None:
                cleared.add(WORLD)
                for one in list(self._world.active):
                    self._world.clear(one, now)
            errors = []
            for name in self._connected_remotes():
                try:
                    self._ask(name, "clear", fault_id=None)
                except SimulationError as e:
                    errors.append(str(e))
                else:
                    cleared.add(name)
            # the others can be cleared later
            self._owners = {i: n for i, n in self._owners.items() if n not in cleared}
            if errors:
                raise SimulationError("; ".join(errors))
            return
        name = self._owners.get(fault_id)
        if name is None:
            raise SimulationError(f"no fault with the id {fault_id}")
        if name in self._instruments:
            self._instruments[name].clear_fault(fault_id, now)
        elif name == WORLD:
            if self._world is not None:
                self._world.clear(fault_id, now)
        else:
            self._ask(name, "clear", fault_id=fault_id)
        del self._owners[fault_id]

    def state(self, instrument: str) -> dict[str, Any]:
        """The inner state of the simulator of an instrument, empty without one."""
        if self._is_world(instrument):
            with self._world.lock:  # type: ignore[union-attr]
                return self._world.state()  # type: ignore[union-attr]
        if self._remote(instrument) is not None:
            return self._ask(instrument, "state")
        simulator = self._instrument(instrument)._simulator
        if simulator is None:
            return {}
        with simulator.lock:
            return simulator.state()

    def settings(self, instrument: str, **values: Any) -> dict[str, Any]:
        """Change settings of the simulator of an instrument; return all of them."""
        if self._remote(instrument) is not None:
            return self._ask(instrument, "settings", values=values)
        simulator = self._simulator(instrument)
        try:
            # only reading them changes nothing, so that they can always be read
            if values:
                simulator.update_settings(self.clock.now(), **values)
        except ValueError as e:
            raise SimulationError(f"{instrument}: {e}") from None
        with simulator.lock:
            return dict(simulator.settings)

    def use(self, instrument: str, simulator: type[Simulator], **settings: Any) -> None:
        """Simulate an instrument with another simulator; its faults end.

        This is not possible for an instrument in another program.
        """
        if self._remote(instrument) is not None:
            raise SimulationError(
                f"{instrument} runs in another program: use() works only for "
                "instruments of this program, its settings and faults work"
            )
        target = self._instrument(instrument)
        try:
            target.start_simulation(self.clock, simulator, **settings)
        except ValueError as e:
            raise SimulationError(f"{instrument}: {e}") from None
        for fault_id, name in list(self._owners.items()):
            if name == instrument and fault_id not in target.active_faults():
                del self._owners[fault_id]
