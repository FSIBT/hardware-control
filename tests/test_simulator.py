"""A Simulator makes an instrument behave in dummy mode."""

import logging

import pytest

import hardware_control as hc
from hardware_control.base.hooks import scaling_converter
from hardware_control.simulation import (
    Fault,
    NOT_SIMULATED,
    ManualClock,
    Simulator,
    simulates,
    simulates_call,
    simulates_set,
    World,
)


class Meter(hc.Instrument):
    def __init__(self, name="meter"):
        super().__init__(name)
        for channel in range(2):
            self.add_parameter(
                f"CH{channel}_V",
                f"V{channel}?",
                post_hooks=[lambda reply: reply.removeprefix("V=")],
                dummy_return="V=7",
                dummy_reply="V={}",
                type=float,
            )
        self.add_parameter(
            "CH0_SET",
            "S0?",
            "S0 {}",
            pre_hooks=[scaling_converter(10)],
            dummy_return="0",
            type=float,
        )
        self.add_command("RESET", "RST")


class MeterSimulator(Simulator):
    settings = {"gain": 2.0}

    def __init__(self, instrument, **settings):
        super().__init__(instrument, **settings)
        self.sent = {}
        self.resets = 0

    @simulates("CH{channel}_V")
    def voltage(self, now, channel):
        if channel == 1:
            return NOT_SIMULATED
        return self.settings["gain"] * self.sent.get(channel, 0) + channel

    @simulates_set("CH{channel}_SET")
    def set_voltage(self, value, now, channel):
        self.sent[channel] = value

    @simulates_call("RESET")
    def reset(self, arguments, now):
        self.resets += 1


@pytest.fixture
def clock():
    return ManualClock()


def meter(clock, simulator=MeterSimulator, **settings) -> Meter:
    instrument = Meter()
    instrument._dummy = instrument._online = True
    instrument.start_simulation(clock, simulator, **settings)
    return instrument


def test_a_simulator_answers_through_the_post_hooks(clock):
    m = meter(clock)
    assert m["CH0_V"] == 0.0


def test_a_simulator_gets_the_value_after_the_pre_hooks(clock):
    m = meter(clock)
    m["CH0_SET"] = 3
    assert m._simulator.sent == {0: 30.0}
    assert m["CH0_V"] == 60.0


def test_a_simulator_sees_commands(clock):
    m = meter(clock)
    m.command("RESET")
    assert m._simulator.resets == 1


def test_not_simulated_falls_back_to_dummy_return(clock):
    m = meter(clock)
    assert m["CH1_V"] == 7.0


def test_a_pattern_that_matches_nothing_is_an_error(clock):
    class Wrong(Simulator):
        @simulates("CH{channel}_CURRENT")
        def current(self, now, channel):
            return 0

    with pytest.raises(ValueError, match="CH{channel}_CURRENT"):
        meter(clock, Wrong)


def test_a_simulator_that_raises_gives_none_and_one_error(clock, caplog):
    class Broken(Simulator):
        @simulates("CH{channel}_V")
        def voltage(self, now, channel):
            raise ZeroDivisionError("oops")

    m = meter(clock, Broken)
    with caplog.at_level(logging.ERROR):
        assert m.get_value("CH0_V") is None
        assert m.get_value("CH0_V") is None
    failed = [r for r in caplog.records if "simulator failed on 'CH0_V'" in r.message]
    assert len(failed) == 1


def test_settings_are_per_instance_and_checked(clock):
    one = meter(clock, gain=3.0)
    two = meter(clock)
    assert one._simulator.settings["gain"] == 3.0
    assert two._simulator.settings["gain"] == 2.0
    assert MeterSimulator.settings["gain"] == 2.0
    with pytest.raises(ValueError, match="gian"):
        meter(clock, gian=3.0)


def test_start_simulation_needs_dummy_mode(clock):
    m = Meter()
    with pytest.raises(RuntimeError):
        m.start_simulation(clock, MeterSimulator)


def test_the_class_attribute_names_the_simulator(clock):
    class SimulatedMeter(Meter):
        simulator = MeterSimulator

    m = SimulatedMeter()
    m._dummy = True
    m.start_simulation(clock)
    assert isinstance(m._simulator, MeterSimulator)


def test_a_fault_is_checked_started_and_stopped(clock):
    from hardware_control.simulation import Fault

    class Faulty(MeterSimulator):
        faults = {"stuck": Fault("the reading is stuck", channel=range(2))}

        def start_stuck(self, fault_id, now, channel):
            self.stuck = channel

        def stop_stuck(self, fault_id, now, channel):
            self.stuck = None

    m = meter(clock, Faulty)
    with pytest.raises(ValueError, match="channel"):
        m._simulator.trigger(1, "stuck", {"channel": 5}, 0)
    with pytest.raises(ValueError, match="channel"):
        m._simulator.trigger(1, "stuck", {}, 0)
    with pytest.raises(ValueError, match="melt"):
        m._simulator.trigger(1, "melt", {}, 0)
    m._simulator.trigger(1, "stuck", {"channel": 1}, 0)
    assert m._simulator.stuck == 1
    assert m._simulator.active == {1: ("stuck", {"channel": 1})}
    m._simulator.clear(1, 0)
    assert m._simulator.stuck is None
    assert m._simulator.active == {}


def test_a_method_can_answer_several_patterns(clock):
    class Both(Simulator):
        @simulates("CH0_V")
        @simulates("CH0_SET")
        def both(self, now):
            return 5

    m = meter(clock, Both)
    assert m["CH0_V"] == 5
    assert m["CH0_SET"] == 5


def test_an_unknown_fault_lists_every_fault(clock):
    class Faulty(MeterSimulator):
        faults = {"stuck": Fault("stuck", channel=range(2))}

        def start_stuck(self, fault_id, now, channel):
            pass

    m = meter(clock, Faulty)
    with pytest.raises(ValueError) as error:
        m.trigger_fault(1, "melt", {}, clock.now())
    assert "stuck" in str(error.value)
    assert "offline" in str(error.value)


@pytest.mark.parametrize(
    "params, expected",
    [
        ({"channel": "1", "value": "2.5"}, {"channel": 1, "value": 2.5}),
        ({"channel": 1, "value": 3}, {"channel": 1, "value": 3.0}),
        ({"channel": 1.0, "value": 3}, {"channel": 1, "value": 3.0}),
    ],
)
def test_fault_parameters_are_converted(params, expected):
    fault = Fault("x", channel=range(2), value=float)
    assert fault.check(params) == expected
    assert type(fault.check(params)["channel"]) is int


@pytest.mark.parametrize(
    "params",
    [
        {"channel": True, "value": 1},
        {"channel": 1, "value": True},
        {"channel": 1, "value": "nan"},
        {"channel": 1, "value": float("inf")},
        {"channel": "x", "value": 1},
        {"channel": 1.5, "value": 1},
    ],
)
def test_wrong_fault_parameters_are_refused(params):
    fault = Fault("x", channel=range(2), value=float)
    with pytest.raises(ValueError):
        fault.check(params)


def test_an_int_parameter_stays_int_with_an_offset(clock):
    m = Meter()
    m.add_parameter("COUNT", "C?", dummy_return="3", type=int)
    m._dummy = True
    m.start_simulation(clock)
    m.trigger_fault(1, "offset", {"parameter": "COUNT", "value": 2}, clock.now())
    assert m["COUNT"] == 5
    assert type(m["COUNT"]) is int


def started_meter(**settings):
    meter = Meter()
    meter._dummy = True
    meter.start_simulation(ManualClock(), MeterSimulator, **settings)
    return meter


def test_a_setting_of_the_wrong_kind_is_refused():
    simulator = started_meter()._simulator
    with pytest.raises(ValueError, match="gain"):
        simulator.update_settings(0, gain={0: 1})
    with pytest.raises(ValueError, match="gain"):
        simulator.update_settings(0, gain="2")
    with pytest.raises(ValueError, match="gain"):
        simulator.update_settings(0, gain=True)
    assert simulator.settings["gain"] == 2.0
    # an int for a float is a number too
    simulator.update_settings(0, gain=3)
    assert simulator.settings["gain"] == 3


def test_a_setting_of_the_wrong_kind_is_refused_at_the_start():
    with pytest.raises(ValueError, match="gain"):
        started_meter(gain=[1])


def test_check_settings_can_be_extended():
    class Strict(MeterSimulator):
        def check_settings(self, values):
            super().check_settings(values)
            if values.get("gain", 1) <= 0:
                raise ValueError("gain must be positive")

    meter = Meter()
    meter._dummy = True
    meter.start_simulation(ManualClock(), Strict)
    with pytest.raises(ValueError, match="positive"):
        meter._simulator.update_settings(0, gain=-1)


def test_a_world_value_comes_first_through_reply_and_post_hooks(clock):
    m = meter(clock)
    m["CH0_SET"] = 3
    before = m["CH0_SET"]
    m.set_world_values({"CH0_V": 4.5, "CH1_V": 1})
    assert m["CH0_V"] == 4.5 and m["CH1_V"] == 1.0
    # also a parameter that was set reads the world
    m.set_world_values({"CH0_SET": 2})
    assert m["CH0_SET"] == 2.0
    m.clear_world_values()
    assert m["CH0_V"] == 60.0 and m["CH0_SET"] == before


def test_faults_apply_to_a_world_value(clock):
    m = meter(clock)
    m.set_world_values({"CH1_V": 1})
    m.trigger_fault(1, "offset", {"parameter": "CH1_V", "value": 2.0}, 0.0)
    assert m["CH1_V"] == 3.0


def test_a_world_value_of_the_wrong_kind_is_logged_once(clock, caplog):
    m = meter(clock)
    m.set_world_values({"CH0_V": "high"})
    assert m.get_value("CH0_V") is None and m.get_value("CH0_V") is None
    assert caplog.text.count("CH0_V") == 1


def test_a_fault_without_start_method_is_refused_at_once():
    with pytest.raises(TypeError, match="start_jam"):

        class Jammed(Simulator):
            faults = {"jam": Fault("the shutter jams")}

    with pytest.raises(TypeError, match="start_leak"):

        class Leaky(World):
            faults = {"leak": Fault("air leaks in")}
