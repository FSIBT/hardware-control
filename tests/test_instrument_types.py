"""Drivers convert and check values according to the description of a parameter."""

import logging

import numpy as np
import pytest

from hardware_control.base import messages, zmq_helper
from hardware_control.base.hooks import (
    call_hooks,
    create_converter,
    expected_input_validator,
    format_bool,
    format_int,
)

from fake_device import FakeVisa, online
from hardware_control.base.Instrument import Instrument


class Supply(Instrument):
    def __init__(self):
        super().__init__("psu", "GPIB::1")
        self.add_parameter(
            "V", "V?", "V {}", type=float, unit="V", minimum=0, maximum=10
        )
        self.add_parameter(
            "ENABLE",
            "OUT?",
            "OUT {}",
            pre_hooks=[lambda on: "ON" if on else "OFF"],
            type=bool,
            dummy_return="True",
        )
        self.add_parameter("MODE", "MODE?", "MODE {}", type=str)
        self.add_lookup("MODE", {"Voltage": "CV", "Current": "CC"})
        self.add_parameter("ANY", "ANY?", "ANY {}")


@pytest.fixture
def psu():
    return online(Supply(), FakeVisa())


def test_values_get_the_type_of_the_parameter(psu):
    psu.device.replies = {"V?": "+5.0E+00", "OUT?": "0", "MODE?": "CC", "ANY?": "5"}
    assert (psu["V"], type(psu["V"])) == (5.0, float)
    assert psu["ENABLE"] is False
    assert psu["MODE"] == "Current"
    assert psu["ANY"] == "5"


def test_a_wrong_value_is_unknown_and_logged_once(psu, caplog):
    psu.device.replies = {"V?": "ERR"}
    assert [psu.get_value("V") for _ in range(3)] == [None] * 3
    psu.device.replies = {"V?": "1"}
    assert psu.get_value("V") == 1
    psu.device.replies = {"V?": "ERR"}
    psu.get_value("V")
    assert [r.message for r in caplog.records] == [
        "psu: wrong value for V: 'ERR' is not a number"
    ] * 2


@pytest.mark.parametrize("on", [True, "True", "ON", 1, "1"])
@pytest.mark.parametrize("volts", [5, "5"])
def test_text_and_values_do_the_same(psu, on, volts):
    psu["ENABLE"] = on
    psu["V"] = volts
    assert psu.device.sent == ["OUT ON", "V 5"]


@pytest.mark.parametrize(
    "parameter, value",
    [("V", 11), ("V", -1), ("V", "abc"), ("V", float("nan"))]
    + [("ENABLE", "maybe"), ("MODE", "Power")],
)
def test_a_value_that_is_not_allowed_is_not_sent(psu, caplog, parameter, value):
    psu[parameter] = value
    assert psu.device.sent == []
    assert f"psu: {parameter} was not set" in caplog.text


def test_a_lookup_table_gives_the_choices(psu):
    assert psu.descriptions["MODE"].choices == ("Voltage", "Current")


def test_dummy_values_have_the_type_too():
    psu = Supply()
    psu._dummy = True
    assert psu["ENABLE"] is True


def test_a_wrong_description_does_not_stop_the_program(caplog):
    psu = Supply()
    with caplog.at_level(logging.ERROR):
        psu.add_parameter("X", "X?", type=list)
    assert "unknown type" in caplog.text
    assert "X" in psu.read_commands


def test_lookup_tables_accept_text_and_values():
    convert = create_converter({"True": "ON", "False": "OFF", "50": "low"})
    assert [convert(v) for v in (True, "False", 50, 50.0, "50")] == [
        "ON",
        "OFF",
        "low",
        "low",
        "low",
    ]
    assert convert("5") is None
    assert create_converter({True: "ON"})("True") == "ON"


def test_hooks_accept_text_and_values():
    assert [format_bool(v) for v in (True, "True", "ON", False, "False")] == list(
        "11100"
    )
    with pytest.raises(ValueError):
        format_bool("maybe")
    assert [format_int(v) for v in ("5", 5.7, "5.7", True)] == [5, 5, 5, 1]
    assert expected_input_validator(["1", "2"])(1) == 1
    assert call_hooks([lambda x: x + 1], np.zeros(2)).tolist() == [1, 1]


def test_unknown_values_are_reported_to_the_app(psu):
    class Adapter:
        name = "psu"
        instrument = psu
        zmq_publisher = None
        priority_queue = {0: [], 1: [], 2: []}

        def send_multipart(self, parts, copy):
            sent.append(messages.decode(parts[1:]).value)

    sent, adapter = [], Adapter()
    adapter.zmq_publisher = adapter
    for reply in ("1", "ERR", "2"):
        psu.device.replies = {"V?": reply}
        zmq_helper.add_ZMQ_message_to_queue(adapter, messages.Get("V"))
        zmq_helper.handle_ZMQ_message_from_app(adapter)
    assert sent == [1, None, 2]
