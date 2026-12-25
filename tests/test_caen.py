"""CAEN R series driver: current limit and error replies."""

import pytest

from hardware_control.base.result import Status
from hardware_control.base.zmq_helper import run_request
from hardware_control.instruments.caen import Caen_RSeries

from fake_device import FakeSocket, online


@pytest.fixture
def caen():
    replies = {"$BD:00,CMD:MON,CH:1,PAR:ISET\n": b"#BD:00,CMD:OK,VAL:0050.00\n"}
    return online(Caen_RSeries("hv", "None"), FakeSocket(replies, b"#BD:00,CMD:OK\n"))


def test_caen_current_limit_never_changes_the_setpoint(caen):
    caen["CH1_I_MAX"] = "100e-6"
    assert caen["CH1_I_MAX"] == pytest.approx(100e-6)
    assert not [s for s in caen.device.sent if "CMD:SET" in s]


def test_caen_current_above_the_limit_is_not_sent(caen):
    caen["CH1_I_MAX"] = "100e-6"
    caen.device.sent.clear()
    caen["CH1_I_SET"] = "101e-6"
    assert caen.device.sent == []
    caen["CH1_I_SET"] = "50e-6"
    [sent] = caen.device.sent
    assert sent.startswith("$BD:00,CMD:SET,CH:1,PAR:ISET,VAL:")
    assert float(sent.rsplit(":", 1)[1]) == pytest.approx(50)


def test_caen_limit_below_the_setpoint_warns(caen, caplog):
    caen["CH1_I_MAX"] = "20e-6"
    assert "CH1_I_SET" in caplog.text


@pytest.mark.parametrize("error", ["CMD", "CH", "PAR", "VAL", "LOC"])
def test_caen_error_replies_are_logged(caen, caplog, error):
    caen.device.replies = {}
    caen.device.default = f"#BD:00,{error}:ERR\r\n".encode()
    status, text = run_request(caen, caen.set_value, "CH1_V_SET", 100)
    assert status is Status.FAILED and f"{error}:ERR" in text
    assert f"{error}:ERR" in caplog.text
    caplog.clear()
    assert caen.get_value("CH1_V_OUT") is None
    assert caen.get_value("CH1_I_OUT") is None
    assert caen.get_value("CH1_ENABLE") is None
    assert f"{error}:ERR" in caplog.text
    assert caen._online


def test_caen_reads_a_value_and_flags(caen):
    caen.device.default = b"#BD:00,CMD:OK,VAL:00005\r\n"
    assert caen.get_value("CH1_V_OUT") == 5
    assert caen.get_value("CH1_ENABLE") is True
    assert caen.get_value("CH1_RAMPING_UP") is False
    assert caen.get_value("CH1_RAMPING_DOWN") is True


def test_caen_reply_without_a_value_is_not_a_number(caen, caplog):
    caen.device.default = b"garbage\n"
    assert caen.get_value("CH1_V_OUT") is None
    assert "garbage" in caplog.text


def test_caen_ramp_is_read_as_a_number(caen):
    caen.device.default = b"#BD:00,CMD:OK,VAL:050\r\n"
    for name in ("RAMP_UP", "RAMP_DOWN", "RAMP_UPDOWN"):
        assert caen[f"CH1_{name}"] == 50
