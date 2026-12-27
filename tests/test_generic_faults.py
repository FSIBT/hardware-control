"""Every instrument offers generic faults in dummy mode."""

import pytest

import hardware_control as hc
from hardware_control.base.result import Status
from hardware_control.simulation import ManualClock, Ramp


@pytest.fixture
def clock():
    return ManualClock()


def supply(clock) -> hc.Instrument:
    instrument = hc.Instrument("supply")
    instrument._dummy = True
    instrument.add_parameter("V_SET", "VSET?", "VSET {}", dummy_return="0", type=float)
    instrument.add_parameter(
        "V_OUT", "VMON?", dummy_return=Ramp(follow="V_SET", rate=10), type=float
    )
    instrument.add_parameter("MODEL", "*IDN?", dummy_return="PSU-1", type=str)
    instrument.add_command("RESET", "*RST")
    instrument.start_simulation(clock)
    instrument.try_connect()
    return instrument


def test_the_faults_list_the_parameters(clock):
    faults = supply(clock).simulation_faults()
    assert set(faults) == {
        "offline",
        "not_responding",
        "frozen",
        "offset",
        "drift",
        "refuse_set",
    }
    assert set(faults["frozen"].parameters["parameter"]) == {"V_SET", "V_OUT", "MODEL"}
    assert set(faults["refuse_set"].parameters["parameter"]) == {"V_SET"}


def test_offline_keeps_the_instrument_offline_until_cleared(clock):
    psu = supply(clock)
    psu.trigger_fault(1, "offline", {}, clock.now())
    assert psu.try_connect() is False
    assert psu.try_connect() is False
    assert psu._online is False
    psu.clear_fault(1, clock.now())
    assert psu.try_connect() is True


def test_not_responding_gives_nothing_and_sets_nothing(clock):
    psu = supply(clock)
    psu.trigger_fault(1, "not_responding", {}, clock.now())
    assert psu.get_value("V_SET") is None
    psu["V_SET"] = 5
    assert psu.problem == (
        Status.FAILED,
        "V_SET was not set: the instrument does not answer (simulated fault)",
    )
    assert psu._online is True
    psu.problem = None
    psu.command("RESET")
    assert psu.problem == (
        Status.FAILED,
        "RESET was not called: the instrument does not answer (simulated fault)",
    )
    psu.problem = None
    psu.clear_fault(1, clock.now())
    assert psu["V_SET"] == 0


def test_frozen_keeps_the_first_value(clock):
    psu = supply(clock)
    psu["V_SET"] = 100
    clock.advance(1)
    psu.trigger_fault(1, "frozen", {"parameter": "V_OUT"}, clock.now())
    assert psu["V_OUT"] == 10
    clock.advance(1)
    assert psu["V_OUT"] == 10


def test_offset_adds_to_a_number(clock):
    psu = supply(clock)
    psu.trigger_fault(1, "offset", {"parameter": "V_SET", "value": 2.5}, clock.now())
    assert psu["V_SET"] == 2.5


def test_offset_leaves_text_alone(clock):
    psu = supply(clock)
    psu.trigger_fault(1, "offset", {"parameter": "MODEL", "value": 1}, clock.now())
    assert psu["MODEL"] == "PSU-1"


def test_drift_grows_with_time(clock):
    psu = supply(clock)
    psu.trigger_fault(1, "drift", {"parameter": "V_SET", "rate": 0.5}, clock.now())
    clock.advance(4)
    assert psu["V_SET"] == 2.0


def test_refuse_set_rejects_the_value(clock):
    psu = supply(clock)
    psu.trigger_fault(1, "refuse_set", {"parameter": "V_SET"}, clock.now())
    psu["V_SET"] = 5
    assert psu["V_SET"] == 0
    assert psu.problem == (
        Status.REJECTED,
        "V_SET was not set: refused (simulated fault)",
    )


def test_clearing_a_fault_restores_the_value(clock):
    psu = supply(clock)
    psu.trigger_fault(7, "offset", {"parameter": "V_SET", "value": 1}, clock.now())
    assert psu.active_faults() == {7: ("offset", {"parameter": "V_SET", "value": 1.0})}
    psu.clear_fault(7, clock.now())
    assert psu["V_SET"] == 0
    assert psu.active_faults() == {}


def test_a_wrong_parameter_is_an_error(clock):
    psu = supply(clock)
    with pytest.raises(ValueError, match="V_NOPE"):
        psu.trigger_fault(1, "frozen", {"parameter": "V_NOPE"}, clock.now())
    with pytest.raises(ValueError, match="melt"):
        psu.trigger_fault(1, "melt", {}, clock.now())


def test_faults_need_dummy_mode(clock):
    psu = hc.Instrument("real")
    with pytest.raises(RuntimeError):
        psu.trigger_fault(1, "offline", {}, clock.now())


def test_a_frozen_fault_cleared_during_a_read_keeps_no_value(clock):
    from hardware_control.simulation import Block

    class ClearsWhileRead(Block):
        def value(self, instrument, now):
            instrument.clear_fault(1, now)  # as the GUI thread could
            return 3.0

    psu = supply(clock)
    psu.dummy_returns["V_OUT"] = ClearsWhileRead()
    psu.trigger_fault(1, "frozen", {"parameter": "V_OUT"}, clock.now())
    assert psu["V_OUT"] == 3
    assert psu._frozen_values == {}
