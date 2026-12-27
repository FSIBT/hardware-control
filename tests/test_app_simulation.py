"""app.simulation triggers and clears faults in dummy mode."""

from types import SimpleNamespace

import pytest

import hardware_control as hc
from hardware_control.simulation import (
    Fault,
    ManualClock,
    Simulator,
    simulates,
)
from hardware_control.simulation.app_simulation import AppSimulation, SimulationError


class GaugeSimulator(Simulator):
    settings = {"pressure": 1e-6}
    faults = {"leak": Fault("air leaks in", rate=float)}

    def __init__(self, instrument, **settings):
        super().__init__(instrument, **settings)
        self.rate = 0.0

    @simulates("PRESSURE")
    def pressure(self, now):
        return self.settings["pressure"] + self.rate * now

    def start_leak(self, fault_id, now, rate):
        self.rate = rate

    def stop_leak(self, fault_id, now, rate):
        self.rate = 0.0

    def state(self):
        return {"rate": self.rate}


class OtherGaugeSimulator(GaugeSimulator):
    settings = {"pressure": 1e-3}


class Gauge(hc.Instrument):
    simulator = GaugeSimulator

    def __init__(self, name="gauge"):
        super().__init__(name)
        self.add_parameter("PRESSURE", "P?", dummy_return="1e-6", type=float)
        self.add_parameter("SETPOINT", "S?", "S {}", dummy_return="0", type=float)


def simulation(dummy=True) -> tuple[AppSimulation, Gauge]:
    app = SimpleNamespace(
        dummy=dummy, _remote_instruments={"far": SimpleNamespace(connected=False)}
    )
    sim = AppSimulation(app)
    sim.clock = ManualClock()
    gauge = Gauge()
    gauge._dummy = dummy
    sim.add(gauge)
    return sim, gauge


def test_outside_dummy_mode_everything_is_refused():
    sim, gauge = simulation(dummy=False)
    assert gauge._simulator is None
    calls = [
        lambda: sim.faults(),
        lambda: sim.trigger("gauge", "offline"),
        lambda: sim.active(),
        lambda: sim.clear(),
        lambda: sim.state("gauge"),
        lambda: sim.settings("gauge", pressure=1),
        lambda: sim.use("gauge", OtherGaugeSimulator),
    ]
    for call in calls:
        with pytest.raises(SimulationError, match="only in dummy mode"):
            call()


def test_add_starts_the_simulator_with_the_clock():
    sim, gauge = simulation()
    assert isinstance(gauge._simulator, GaugeSimulator)
    assert gauge._clock is sim.clock


def test_trigger_and_clear_a_generic_fault():
    sim, gauge = simulation()
    first = sim.trigger("gauge", "offset", parameter="SETPOINT", value=2)
    second = sim.trigger("gauge", "frozen", parameter="PRESSURE")
    assert first != second
    assert sim.active() == [
        {
            "id": first,
            "instrument": "gauge",
            "fault": "offset",
            "parameters": {"parameter": "SETPOINT", "value": 2.0},
        },
        {
            "id": second,
            "instrument": "gauge",
            "fault": "frozen",
            "parameters": {"parameter": "PRESSURE"},
        },
    ]
    assert gauge["SETPOINT"] == 2
    sim.clear(first)
    assert gauge["SETPOINT"] == 0
    assert [row["id"] for row in sim.active()] == [second]
    sim.clear()
    assert sim.active() == []


def test_trigger_a_simulator_fault():
    sim, gauge = simulation()
    sim.trigger("gauge", "leak", rate=1e-7)
    sim.clock.advance(10)
    assert gauge["PRESSURE"] == pytest.approx(2e-6)
    assert sim.state("gauge") == {"rate": 1e-7}
    sim.clear()
    assert gauge["PRESSURE"] == pytest.approx(1e-6)


@pytest.mark.parametrize(
    "instrument, fault, params, reason",
    [
        ("nope", "offline", {}, "nope"),
        ("gauge", "melt", {}, "melt"),
        ("gauge", "frozen", {"parameter": "NOPE"}, "NOPE"),
        ("gauge", "frozen", {"parametr": "PRESSURE"}, "parametr"),
        ("gauge", "leak", {"rate": "fast"}, "fast"),
        ("far", "offline", {}, "far is offline"),
    ],
)
def test_a_wrong_fault_changes_nothing(instrument, fault, params, reason):
    sim, _gauge = simulation()
    with pytest.raises(SimulationError, match=reason):
        sim.trigger(instrument, fault, **params)
    assert sim.active() == []


def test_an_offline_remote_instrument_is_left_out():
    sim, _gauge = simulation()
    with pytest.raises(SimulationError, match="far is offline"):
        sim.trigger("far", "offline")
    assert {row["instrument"] for row in sim.faults()} == {"gauge"}


def test_faults_lists_generic_and_simulator_faults():
    sim, _gauge = simulation()
    rows = {row["fault"]: row for row in sim.faults()}
    assert {"offline", "offset", "leak"} <= set(rows)
    assert rows["leak"] == {
        "instrument": "gauge",
        "fault": "leak",
        "parameters": {"rate": "float"},
        "description": "air leaks in",
    }
    assert rows["refuse_set"]["parameters"] == {"parameter": ["SETPOINT"]}


def test_use_replaces_the_simulator():
    sim, gauge = simulation()
    sim.use("gauge", OtherGaugeSimulator, pressure=5e-3)
    assert isinstance(gauge._simulator, OtherGaugeSimulator)
    assert gauge["PRESSURE"] == pytest.approx(5e-3)


def test_settings_change_a_simulator():
    sim, gauge = simulation()
    assert sim.settings("gauge") == {"pressure": 1e-6}
    assert sim.settings("gauge", pressure=1e-5) == {"pressure": 1e-5}
    assert gauge["PRESSURE"] == pytest.approx(1e-5)
    with pytest.raises(SimulationError, match="presure"):
        sim.settings("gauge", presure=1)
    assert sim.settings("gauge") == {"pressure": 1e-5}


def test_settings_of_an_instrument_without_simulator():
    sim, _gauge = simulation()
    plain = hc.Instrument("plain")
    plain._dummy = True
    sim.add(plain)
    with pytest.raises(SimulationError, match="plain has no simulator"):
        sim.settings("plain", x=1)
    assert sim.state("plain") == {}


def test_a_simulator_that_cannot_start_is_logged_and_left_out(caplog):
    class Renamed(hc.Instrument):
        simulator = GaugeSimulator  # its pattern PRESSURE matches nothing here

        def __init__(self):
            super().__init__("renamed")
            self.add_parameter("P", "P?", dummy_return="1", type=float)

    sim, _gauge = simulation()
    renamed = Renamed()
    renamed._dummy = True
    sim.add(renamed)
    assert renamed._simulator is None
    assert renamed._clock is sim.clock
    assert renamed["P"] == 1
    assert any(
        "renamed" in r.message and "PRESSURE" in r.message for r in caplog.records
    )


def test_a_failed_trigger_uses_no_id():
    sim, _gauge = simulation()
    with pytest.raises(SimulationError):
        sim.trigger("gauge", "melt")
    assert sim.trigger("gauge", "offline") == 1
    assert sim.trigger("gauge", "offline") == 2


def test_the_clock_is_replaced_before_instruments_are_added():
    sim, _gauge = simulation()
    with pytest.raises(SimulationError, match="before"):
        sim.clock = ManualClock()


def test_sim_item_triggers_a_fault():
    sim, gauge = simulation()
    fault_id = sim["gauge"].leak(rate=1e-7)
    assert sim.active()[0]["id"] == fault_id
    assert sim.active()[0]["fault"] == "leak"
    sim["gauge"].offset(parameter="SETPOINT", value=1)
    assert gauge["SETPOINT"] == 1


def test_sim_item_lists_and_completes_faults():
    import inspect

    sim, _gauge = simulation()
    assert sim._ipython_key_completions_() == ["gauge", "far"]
    faults = sim["gauge"]
    assert {"leak", "offline", "frozen"} <= set(dir(faults))
    assert faults.leak.__doc__ == "air leaks in"
    assert list(inspect.signature(faults.leak).parameters) == ["rate"]
    assert "leak(rate: float)" in repr(faults)
    with pytest.raises(AttributeError, match="leak"):
        faults.leek  # noqa: B018


def test_sim_item_with_a_wrong_parameter():
    sim, _gauge = simulation()
    with pytest.raises(SimulationError, match="rate"):
        sim["gauge"].leak(rat=1)
    with pytest.raises(SimulationError, match="nope"):
        sim["nope"]
    assert sim.active() == []


def test_sim_repr_shows_the_active_faults():
    sim, _gauge = simulation()
    assert "no active faults" in repr(sim)
    sim["gauge"].leak(rate=1e-7)
    assert "gauge leak rate=1e-07" in repr(sim)


def test_sim_outside_dummy_mode():
    sim, _gauge = simulation(dummy=False)
    with pytest.raises(SimulationError, match="only in dummy mode"):
        sim["gauge"]
    assert "only in dummy mode" in repr(sim)
    assert sim._ipython_key_completions_() == []


def test_reading_the_settings_does_not_update_them():
    sim, gauge = simulation()
    calls = []
    gauge._simulator.update_settings = lambda now, **values: calls.append(values)
    assert sim.settings("gauge") == {"pressure": 1e-6}
    assert calls == []


def test_sim_item_with_positional_arguments_names_the_keywords():
    sim, _gauge = simulation()
    with pytest.raises(TypeError, match=r"leak\(rate=\.\.\.\)"):
        sim["gauge"].leak(1e-7)
    assert sim.active() == []
