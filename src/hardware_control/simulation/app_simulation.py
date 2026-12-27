"""``app.simulation``: faults and simulators of an App in dummy mode."""

from __future__ import annotations

import difflib
import inspect
import logging
import threading
from typing import TYPE_CHECKING, Any

from .clock import Clock

if TYPE_CHECKING:
    from ..base.Instrument import Instrument
    from .simulator import Fault, Simulator


logger = logging.getLogger(__name__)


class SimulationError(Exception):
    """A request to the simulation that cannot be done; nothing was changed."""


def _describe(fault: Fault) -> dict[str, Any]:
    return {
        name: allowed.__name__ if isinstance(allowed, type) else list(allowed)
        for name, allowed in fault.parameters.items()
    }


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

    def _faults(self) -> dict[str, Fault]:
        return self._simulation._instrument(self._instrument).simulation_faults()

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        faults = self._faults()
        if name not in faults:
            close = difflib.get_close_matches(name, list(faults), n=1)
            hint = f", did you mean '{close[0]}'?" if close else ""
            raise AttributeError(f"{self._instrument} has no fault '{name}'{hint}")
        fault = faults[name]

        def trigger(**params: Any) -> int:
            return self._simulation.trigger(self._instrument, name, **params)

        trigger.__name__ = name
        trigger.__doc__ = fault.description
        trigger.__signature__ = inspect.Signature(  # type: ignore[attr-defined]
            [
                inspect.Parameter(
                    key,
                    inspect.Parameter.KEYWORD_ONLY,
                    annotation=allowed
                    if isinstance(allowed, type)
                    else inspect.Parameter.empty,
                )
                for key, allowed in fault.parameters.items()
            ],
            return_annotation=int,
        )
        return trigger

    def __dir__(self) -> list[str]:
        return list(self._faults())

    def __repr__(self) -> str:
        lines = []
        for name, fault in self._faults().items():
            params = ", ".join(
                f"{key}: {allowed.__name__}" if isinstance(allowed, type) else key
                for key, allowed in fault.parameters.items()
            )
            lines.append((f"{name}({params})", fault.description))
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
        if name in getattr(self._app, "_remote_instruments", {}):
            raise SimulationError(
                f"{name} runs in another program; its simulation is not possible "
                "yet for instruments in another program"
            )
        raise SimulationError(f"no instrument {name!r}")

    def _simulator(self, name: str) -> Simulator:
        simulator = self._instrument(name)._simulator
        if simulator is None:
            raise SimulationError(f"{name} has no simulator")
        return simulator

    def __getitem__(self, instrument: str) -> InstrumentFaults:
        """The faults of an instrument as functions, e.g. ``sim["caen"].kill(...)``."""
        self._instrument(instrument)
        return InstrumentFaults(self, instrument)

    def _ipython_key_completions_(self) -> list[str]:
        return list(self._instruments) if self._app.dummy else []

    def __repr__(self) -> str:
        if not self._app.dummy:
            return "The simulation works only in dummy mode (--dummy)."
        rows = self.active()
        lines = [_describe_row(row) for row in rows] or ["no active faults"]
        lines.append('sim.faults(), sim["instrument"].<fault>(...), sim.clear()')
        return "\n".join(lines)

    def faults(self) -> list[dict[str, Any]]:
        """The faults of all instruments, with their parameters and descriptions."""
        self._check()
        return [
            {
                "instrument": name,
                "fault": fault_name,
                "parameters": _describe(fault),
                "description": fault.description,
            }
            for name, instrument in self._instruments.items()
            for fault_name, fault in instrument.simulation_faults().items()
        ]

    def trigger(self, instrument: str, fault: str, **params: Any) -> int:
        """Start a fault of an instrument and return its id."""
        target = self._instrument(instrument)
        with self._id_lock:
            fault_id = self._last_id + 1
            try:
                target.trigger_fault(fault_id, fault, params, self.clock.now())
            except ValueError as e:
                raise SimulationError(f"{instrument}: {e}") from None
            self._last_id = fault_id
        self._owners[fault_id] = instrument
        return fault_id

    def active(self) -> list[dict[str, Any]]:
        """The faults that are active now, oldest first."""
        self._check()
        rows = []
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
        return sorted(rows, key=lambda row: row["id"])

    def clear(self, fault_id: int | None = None) -> None:
        """Stop a fault, or all faults without an id."""
        self._check()
        now = self.clock.now()
        if fault_id is None:
            for row in self.active():
                self._instruments[row["instrument"]].clear_fault(row["id"], now)
            self._owners.clear()
            return
        name = self._owners.pop(fault_id, None)
        if name is None:
            raise SimulationError(f"no fault with the id {fault_id}")
        self._instruments[name].clear_fault(fault_id, now)

    def state(self, instrument: str) -> dict[str, Any]:
        """The inner state of the simulator of an instrument, empty without one."""
        simulator = self._instrument(instrument)._simulator
        if simulator is None:
            return {}
        with simulator.lock:
            return simulator.state()

    def settings(self, instrument: str, **values: Any) -> dict[str, Any]:
        """Change settings of the simulator of an instrument; return all of them."""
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
        """Simulate an instrument with another simulator; its faults end."""
        target = self._instrument(instrument)
        try:
            target.start_simulation(self.clock, simulator, **settings)
        except ValueError as e:
            raise SimulationError(f"{instrument}: {e}") from None
        for fault_id, name in list(self._owners.items()):
            if name == instrument and fault_id not in target.active_faults():
                del self._owners[fault_id]
