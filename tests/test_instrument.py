"""Test some instrument driver functionality"""

import logging

import pytest

import hardware_control as hc
from hardware_control.base.parameter import Parameter


class TestInstrument:
    def test_read_parameters(self):
        """make sure we can use attributes and [] to access values in an instrument"""
        # setup
        # without post hooks, so that the dummy returns are the values
        self.instrument = hc.Instrument("flow", "127.0.0.1:1111")
        self.instrument.add_parameter("RATE", "RATE?", dummy_return="0")
        self.instrument.add_parameter("PRESSURE", "PRESSURE?", dummy_return="0")
        self.instrument._dummy = True

        # overwrite dummy output
        for i, name in enumerate(self.instrument.read_commands):
            self.instrument.dummy_returns[name] = i

            # test dictionary access
            assert self.instrument[name] == i
            assert self.instrument.get_value(name) == i

        # overwrite dummy output to a fixed value
        for name in self.instrument.read_commands:
            self.instrument.dummy_returns[name] = 2.2

        # test attribute access
        assert self.instrument.RATE == 2.2
        assert self.instrument.PRESSURE == 2.2


def test_dummy_returns_what_was_set(caplog):
    supply = hc.Instrument("supply")
    supply._dummy = supply._online = True
    supply.add_parameter(
        "V",
        "V?",
        "V {}",
        pre_hooks=[lambda value: None if value > 5 else f"{value:.1f}"],
        dummy_return="1",
        type=float,
    )
    supply.add_parameter("T", "T?", "T {}", dummy_return=lambda: 7, type=float)
    assert supply["V"] == 1
    supply["V"] = 3
    assert supply["V"] == 3
    # the driver does not allow this
    supply["V"] = 6
    assert supply["V"] == 3
    # the function decides
    supply["T"] = 3
    assert supply["T"] == 7


def test_commands_with_arguments(caplog):
    calls = []
    motor = hc.Instrument("motor", "127.0.0.1:1")
    motor.write = calls.append
    motor._online = True
    motor.add_command("STOP", "STOP {now}")
    motor.add_command("HOME", lambda: calls.append("home"))
    motor.add_command(
        "MOVE", "MOVE {},{:.1f}", {"axis": int, "to": Parameter(float, "mm", 0, 10)}
    )
    motor.add_command("CALL", lambda *args: calls.append(args), {"name": str})
    motor.command("STOP")
    motor.command("HOME")
    motor.command("MOVE", "2", 5)
    motor.command("CALL", "x y")
    assert calls == ["STOP {now}", "home", "MOVE 2,5.0", ("x y",)]
    assert motor.problem is None

    for arguments, reason in [
        ((1,), "needs 2 arguments (axis, to), got 1"),
        ((1, 11), "to: 11 is above the maximum of 10"),
        (("x", 1), "axis: 'x' is not a number"),
    ]:
        motor.problem = None
        motor.command("MOVE", *arguments)
        assert reason in motor.problem[1] and reason in caplog.text
    motor.problem = None
    motor.command("HOME", 1)
    assert "needs 0 arguments (none), got 1" in motor.problem[1]
    assert len(calls) == 4


@pytest.mark.parametrize(
    "value, status", [(5, None), (11, "rejected"), (3, "rejected"), (4, "failed")]
)
def test_problem_of_a_set(value, status):
    psu = hc.Instrument("psu", "127.0.0.1:1")
    psu._online = True

    def set_voltage(value):
        if value == 4:
            psu.report_problem("the interlock is open")

    psu.add_parameter(
        "V",
        set_command=set_voltage,
        type=float,
        maximum=10,
        pre_hooks=[lambda value: None if value == 3 else value],
    )
    psu.V = value
    assert (psu.problem and psu.problem[0]) == status


def test_address_without_a_port_is_an_error_that_says_so():
    with pytest.raises(ValueError, match="'<address>:<port>'"):
        hc.Instrument("psu", "192.168.0.1")


def test_dummy_return_goes_through_the_post_hooks():
    meter = hc.Instrument("meter")
    meter._dummy = meter._online = True
    meter.add_parameter(
        "I",
        "I?",
        post_hooks=[lambda reply: reply.removeprefix("I=")],
        dummy_return="I=1.5",
        type=float,
    )
    meter.add_parameter(
        "T",
        "T?",
        post_hooks=[lambda reply: reply * 2],
        dummy_return=lambda: 3,
        type=float,
    )
    assert meter["I"] == 1.5
    assert meter["T"] == 6


def test_a_set_value_reads_back_without_the_post_hooks():
    supply = hc.Instrument("supply")
    supply._dummy = supply._online = True
    # set with ON/OFF, read from a status bitmask, as on the CAEN
    supply.add_parameter(
        "ENABLE",
        "STAT?",
        "{}",
        pre_hooks=[lambda on: "ON" if on else "OFF"],
        post_hooks=[lambda reply: int(reply) & 1 > 0],
        dummy_return="0",
        type=bool,
    )
    assert supply["ENABLE"] is False
    supply["ENABLE"] = True
    assert supply["ENABLE"] is True


def test_a_parsed_dummy_return_is_reported_once(caplog):
    meter = hc.Instrument("meter")
    meter._dummy = meter._online = True
    meter.add_parameter(
        "T",
        "T?",
        post_hooks=[lambda reply: reply.decode()],
        dummy_return=20.0,
        type=float,
    )
    with caplog.at_level(logging.ERROR):
        assert meter.get_value("T") is None
        assert meter.get_value("T") is None
    assert len(caplog.records) == 1
    assert "dummy_return must be what the instrument replies" in caplog.text
    assert "meter" in caplog.text and "'T'" in caplog.text


def test_post_hooks_are_not_called_with_none(caplog):
    calls = []
    meter = hc.Instrument("meter")
    meter._dummy = meter._online = True
    meter.add_parameter(
        "T", "T?", post_hooks=[calls.append], dummy_return=lambda: None, type=float
    )
    meter.add_parameter("U", "U?", post_hooks=[calls.append], type=float)
    with caplog.at_level(logging.ERROR):
        assert meter.get_value("T") is None
        assert meter.get_value("U") is None
    assert calls == []


def test_a_parsed_dummy_return_for_a_lookup_is_reported_once(caplog):
    timer = hc.Instrument("timer")
    timer._dummy = timer._online = True
    timer.add_parameter("MODE", "TM", "TM {}", dummy_return="Burst", type=str)
    timer.add_lookup("MODE", {"Internal": "0", "Burst": "3"})
    with caplog.at_level(logging.ERROR, logger="hardware_control.base.Instrument"):
        assert timer.get_value("MODE") is None
        assert timer.get_value("MODE") is None
    hints = [r for r in caplog.records if "must be what the instrument" in r.message]
    assert len(hints) == 1
    assert "timer" in hints[0].message and "'MODE'" in hints[0].message
