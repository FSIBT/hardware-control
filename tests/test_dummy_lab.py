"""The world of examples/dummy_lab.py reacts to a vacuum leak."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

from hardware_control.simulation import ManualClock
from hardware_control.simulation.app_simulation import AppSimulation

spec = importlib.util.spec_from_file_location(
    "dummy_lab", Path(__file__).parents[1] / "examples/dummy_lab.py"
)
dummy_lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dummy_lab)


@pytest.fixture
def lab():
    app = SimpleNamespace(dummy=True, _remote_instruments={}, _data={})
    app.simulation = AppSimulation(app)
    app.simulation.clock = ManualClock()
    instruments = {}
    for instrument in dummy_lab.instruments():
        instrument._dummy = instrument._online = True
        app.simulation.add(instrument)
        instruments[instrument.name] = instrument
    app.simulation.settings("adam", noise=0.0)
    app.simulation.world = dummy_lab.LabWorld(app)
    return SimpleNamespace(app=app, sim=app.simulation, **instruments)


def read(lab, instrument, *parameters):
    """Read like the App, so that the world sees the values."""
    for parameter in parameters:
        value = getattr(lab, instrument)[parameter]
        lab.app._data.setdefault(instrument, {})[parameter] = {
            "read_value": value,
            "set_value": None,
        }


def run(lab, seconds):
    for _ in range(round(seconds / 0.1)):
        lab.sim.clock.advance(0.1)
        lab.sim.step()
        read(lab, "heater", "CH1_ENABLE", "CH1_I_SET", "CH1_I_OUT")
        read(lab, "adam", "CH1_READ_VOLTAGE")
        read(lab, "hv", "CH0_V_OUT")


def test_a_vacuum_leak_raises_the_pressure(lab):
    run(lab, 1)
    gauge = lab.adam["CH1_READ_VOLTAGE"]
    assert gauge == pytest.approx(dummy_lab.gauge_voltage(1e-8), abs=0.01)
    fault = lab.sim.trigger("world", "vacuum_leak", mbar=1e-5)
    run(lab, 0.2)
    assert lab.adam["CH1_READ_VOLTAGE"] == pytest.approx(
        dummy_lab.gauge_voltage(1e-5 + 1e-8), abs=0.01
    )
    assert lab.sim.state("world") == {"leak (mbar)": 1e-5}
    lab.sim.clear(fault)
    run(lab, 0.2)
    assert lab.adam["CH1_READ_VOLTAGE"] == pytest.approx(gauge, abs=0.01)


def test_the_heater_raises_the_pressure_slowly(lab):
    lab.heater["CH1_I_SET"] = 2.0
    lab.heater["CH1_ENABLE"] = True
    run(lab, 0.2)
    assert lab.heater["CH1_I_OUT"] == 2.0
    start = lab.adam["CH1_READ_VOLTAGE"]
    run(lab, 300)
    assert start < 2.5 < lab.adam["CH1_READ_VOLTAGE"]
    assert lab.adam["CH1_READ_VOLTAGE"] == pytest.approx(
        dummy_lab.gauge_voltage(dummy_lab.pressure_from_current(2.0)), abs=0.01
    )


def test_the_detector_needs_high_voltage(lab):
    run(lab, 0.2)
    assert lab.adam["CH0_READ_VOLTAGE"] == 0.0
    lab.app._data["hv"]["CH0_V_OUT"] = {"read_value": 2000.0, "set_value": None}
    lab.sim.clock.advance(0.1)
    lab.sim.step()
    assert lab.adam["CH0_READ_VOLTAGE"] == pytest.approx(4.0 / 1.01, abs=0.01)
