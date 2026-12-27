"""The CAEN R series is simulated in dummy mode."""

import pytest

from hardware_control.instruments.caen.caen_simulator import CaenSimulator
from hardware_control.instruments.caen.Caen_RSeries import Caen_RSeries
from hardware_control.simulation import ManualClock


@pytest.fixture
def clock():
    return ManualClock()


def caen(clock, **settings) -> Caen_RSeries:
    instrument = Caen_RSeries("caen", "None", num_channels=2)
    instrument._dummy = True
    instrument.start_simulation(clock, **settings)
    return instrument


def limited(clock, **settings) -> Caen_RSeries:
    """50 uA into 10 Mohm hold the output at 500 V."""
    hv = caen(clock, load={0: 10e6}, **settings)
    hv["CH0_I_SET"] = 50e-6
    hv["CH0_V_SET"] = 1000
    hv["CH0_ENABLE"] = True
    return hv


def test_the_driver_names_its_simulator(clock):
    assert isinstance(caen(clock)._simulator, CaenSimulator)


def test_the_output_ramps_to_the_set_voltage(clock):
    hv = caen(clock)
    hv["CH0_V_SET"] = 1000
    assert hv["CH0_V_SET"] == 1000
    hv["CH0_ENABLE"] = True
    clock.advance(10)
    assert hv["CH0_V_OUT"] == pytest.approx(130)
    assert hv["CH0_RAMPING_UP"] is True
    clock.advance(70)
    assert hv["CH0_V_OUT"] == pytest.approx(1000)
    assert hv["CH0_RAMPING_UP"] is False
    hv["CH0_ENABLE"] = False
    clock.advance(10)
    assert hv["CH0_V_OUT"] == pytest.approx(870)
    assert hv["CH0_RAMPING_DOWN"] is True
    assert hv["CH1_V_OUT"] == 0


def test_the_ramp_rates_can_be_set(clock):
    hv = caen(clock)
    hv["CH0_RAMP_UP"] = 50
    assert hv["CH0_RAMP_UP"] == 50
    hv["CH0_V_SET"] = 1000
    hv["CH0_ENABLE"] = True
    clock.advance(10)
    assert hv["CH0_V_OUT"] == pytest.approx(500)


def test_the_current_follows_the_load(clock):
    hv = caen(clock, load={0: 10e6})
    hv["CH0_I_SET"] = 200e-6
    assert hv["CH0_I_SET"] == pytest.approx(200e-6)
    hv["CH0_V_SET"] = 1000
    hv["CH0_ENABLE"] = True
    clock.advance(100)
    assert hv["CH0_I_OUT"] == pytest.approx(1e-4)


def test_the_current_limit_holds_the_voltage_and_trips(clock):
    hv = limited(clock)
    clock.advance(39)  # 500 V after 38.5 s
    assert hv["CH0_V_OUT"] == pytest.approx(500)
    assert hv["CH0_I_OUT"] == pytest.approx(50e-6)
    assert hv["CH0_OVER_CURRENT"] is True
    assert hv["CH0_TRIPPED"] is False
    clock.advance(1)  # trip_time after 38.5 s
    assert hv["CH0_TRIPPED"] is True
    assert hv["CH0_V_OUT"] == 0
    assert hv["CH0_ON_OFF"] is False
    assert hv["CH0_ENABLE"] is False
    assert hv["CH0_OVER_CURRENT"] is False


def test_power_down_ramp_ramps_down_after_a_trip(clock):
    hv = limited(clock)
    hv["CH0_POWER_DOWN"] = "RAMP"
    assert hv["CH0_POWER_DOWN"] == "RAMP"
    clock.advance(40)
    tripped_at = 500 / 13 + 1
    assert hv["CH0_TRIPPED"] is True
    assert hv["CH0_V_OUT"] == pytest.approx(500 - 13 * (40 - tripped_at))
    assert hv["CH0_RAMPING_DOWN"] is True
    clock.advance(100)
    assert hv["CH0_V_OUT"] == 0


def test_a_trip_between_two_reads_happened_at_its_time(clock):
    hv = limited(clock, trip_time=2.0)
    assert hv["CH0_V_OUT"] == 0
    clock.advance(1000)
    assert hv["CH0_V_OUT"] == 0
    status = hv["CH0_STATUS"]
    assert status["TRIPPED"] is True
    assert status["OVER_CURRENT"] is False
    assert status["RAMPING_UP"] is False
    assert status["RAMPING_DOWN"] is False
    assert status["ON_OFF"] is False


def test_switching_on_again_clears_the_trip(clock):
    hv = limited(clock)
    clock.advance(100)
    hv["CH0_I_SET"] = 1e-3
    hv["CH0_ENABLE"] = True
    assert hv["CH0_TRIPPED"] is False
    clock.advance(10)
    assert hv["CH0_V_OUT"] == pytest.approx(130)


def test_a_set_voltage_above_v_max_is_limited(clock):
    hv = caen(clock)
    hv["CH0_V_MAX"] = 500
    assert hv["CH0_V_MAX"] == 500
    hv["CH0_V_SET"] = 1000
    hv["CH0_ENABLE"] = True
    clock.advance(100)
    assert hv["CH0_V_OUT"] == pytest.approx(500)
    assert hv["CH0_MAX_VOLTAGE"] is True


def test_fault_over_current_trips_and_ends_on_switching_on(clock):
    hv = caen(clock)
    hv["CH0_V_SET"] = 100
    hv["CH0_ENABLE"] = True
    clock.advance(100)
    hv.trigger_fault(1, "over_current", {"channel": 0}, clock.now())
    assert hv["CH0_TRIPPED"] is True
    assert hv["CH0_V_OUT"] == 0
    assert hv.active_faults() == {1: ("over_current", {"channel": 0})}
    hv["CH0_ENABLE"] = True
    assert hv["CH0_TRIPPED"] is False
    assert hv.active_faults() == {}


def test_fault_slow_ramp(clock):
    hv = caen(clock)
    hv.trigger_fault(1, "slow_ramp", {"channel": 0}, clock.now())
    hv["CH0_V_SET"] = 1000
    hv["CH0_ENABLE"] = True
    clock.advance(10)
    assert hv["CH0_V_OUT"] == pytest.approx(13)
    hv.clear_fault(1, clock.now())
    clock.advance(10)
    assert hv["CH0_V_OUT"] == pytest.approx(143)


def test_fault_kill(clock):
    hv = caen(clock)
    hv["CH0_V_SET"] = 100
    hv["CH0_POWER_DOWN"] = "RAMP"
    hv["CH0_ENABLE"] = True
    clock.advance(100)
    hv.trigger_fault(1, "kill", {"channel": 0}, clock.now())
    assert hv["CH0_V_OUT"] == 0
    assert hv["CH0_KILL"] is True
    assert hv["CH0_ON_OFF"] is False
    hv["CH0_ENABLE"] = True
    assert hv["CH0_KILL"] is False
    assert hv.active_faults() == {}


def test_a_fault_on_a_channel_that_does_not_exist_is_an_error(clock):
    hv = caen(clock)
    with pytest.raises(ValueError, match="channel"):
        hv.trigger_fault(1, "kill", {"channel": 5}, clock.now())


def test_enable_and_status_bits_come_from_one_bitmask(clock):
    hv = caen(clock)
    hv["CH0_V_SET"] = 1000
    hv["CH0_ENABLE"] = True
    clock.advance(1)
    status = hv["CH0_STATUS"]
    assert hv["CH0_ENABLE"] is True
    assert hv["CH0_ON_OFF"] is True
    assert status["ON_OFF"] is True
    assert status["RAMPING_UP"] is hv["CH0_RAMPING_UP"] is True
    assert hv["CH1_ENABLE"] is False


def test_the_state_shows_every_channel(clock):
    hv = caen(clock)
    hv["CH0_V_SET"] = 1000
    hv["CH0_ENABLE"] = True
    clock.advance(10)
    state = hv._simulator.state()
    assert set(state) == {0, 1}
    assert state[0]["on"] is True
    assert state[0]["v_out"] == pytest.approx(130)
    assert "RAMPING_UP" in state[0]["status"]


def test_the_software_current_limit_still_reads_back(clock):
    hv = caen(clock)
    hv["CH0_I_MAX"] = 1e-3
    assert hv["CH0_I_MAX"] == 1e-3


def test_a_new_load_acts_from_now_on(clock):
    from types import SimpleNamespace

    from hardware_control.simulation.app_simulation import AppSimulation

    sim = AppSimulation(SimpleNamespace(dummy=True))
    sim.clock = clock
    hv = Caen_RSeries("caen", "None", num_channels=1)
    hv._dummy = True
    sim.add(hv)
    hv["CH0_I_SET"] = 200e-6
    hv["CH0_V_SET"] = 1000
    hv["CH0_ENABLE"] = True
    clock.advance(60)  # 780 V, not read
    sim.settings("caen", load={0: 1e6})  # the limit is now 200 V
    clock.advance(0.5)
    assert hv["CH0_TRIPPED"] is False
    assert hv["CH0_V_OUT"] == pytest.approx(200)
    clock.advance(1)
    assert hv["CH0_TRIPPED"] is True


def test_a_set_current_reads_back_as_it_was_set(clock):
    hv = caen(clock)
    hv["CH0_I_SET"] = 5e-6
    assert hv["CH0_I_SET"] == 5e-6


@pytest.mark.parametrize(
    "load", [5e6, {0: "much"}, {"0": 5e6}, {0: -1.0}, {0: True}, [5e6]]
)
def test_a_wrong_load_is_refused_and_changes_nothing(clock, load):
    hv = caen(clock)
    hv["CH0_V_SET"] = 100
    hv["CH0_ENABLE"] = True
    with pytest.raises(ValueError, match="load"):
        hv._simulator.update_settings(clock.now(), load=load)
    assert hv._simulator.settings["load"] == {}
    clock.advance(1000)
    assert hv["CH0_V_OUT"] == pytest.approx(100)


def test_a_load_with_numbers_is_taken(clock):
    hv = caen(clock)
    hv._simulator.update_settings(clock.now(), load={1: 5e6, 0: 10_000_000})
    assert hv._simulator.settings["load"] == {1: 5e6, 0: 10_000_000}
