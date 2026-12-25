"""Spellman SL driver: limits, error replies and readback."""

import pytest

from hardware_control.base.result import Status
from hardware_control.base.zmq_helper import run_request
from hardware_control.instruments.spellman import Spellman_SL

from fake_device import FakeSocket, online


@pytest.fixture
def spellman():
    return online(Spellman_SL("hv", "None"), FakeSocket(default=b"\x0210,$,\x03"))


@pytest.mark.parametrize(
    "param, bad, good, expected",
    [
        ("CH0_V_SET", "121", "120", "\x0210,4095,\x03"),
        ("CH0_V_SET", "-1", "60", "\x0210,2047,\x03"),
        ("CH0_I_SET", "2.6", "2.5", "\x0211,4095,\x03"),
    ],
)
def test_spellman_limits(spellman, param, bad, good, expected):
    spellman[param] = bad
    assert spellman.device.sent == []
    spellman[param] = good
    assert spellman.device.sent == [expected]


@pytest.mark.parametrize("reply", [b"\x02,1,\x03", b"\x02,2,\x03", b"\x0210,1,\x03"])
def test_spellman_error_reply_to_a_set_is_logged(spellman, caplog, reply):
    spellman.device.default = reply
    result = run_request(spellman, spellman.set_value, "CH0_V_SET", 10)
    assert result[0] is Status.FAILED
    assert "hv" in caplog.text


def test_spellman_accepted_set_logs_nothing(spellman, caplog):
    spellman["CH0_V_SET"] = "10"
    assert caplog.text == ""


def test_spellman_error_reply_to_a_read_gives_no_value(spellman, caplog):
    spellman.device.default = b"\x02,2,\x03"
    assert spellman.get_value("CH0_V_READ") is None
    assert spellman.get_value("CH0_HV_ON") is None
    assert "invalid command" in caplog.text


def test_spellman_reads(spellman):
    spellman.device.default = b"\x0214,2048,\x03"
    assert spellman.get_value("CH0_V_READ") == 60.015
    spellman.device.default = b"\x0232,1,0,0,0,0,0,0,0,0,0,1,\x03"
    assert spellman.get_value("CH0_INTERLOCK_CLOSED") is True
    assert spellman.get_value("CH0_HV_ON") is False
