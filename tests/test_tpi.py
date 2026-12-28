"""TPI signal generator: packages, damaged and refused replies."""

import pytest

from hardware_control.base import Instrument
from hardware_control.base.result import Status
from hardware_control.base.zmq_helper import run_request
from hardware_control.instruments import TPI


def package(body: bytes) -> bytes:
    data = len(body).to_bytes(2, "big") + body
    return b"\xaa\x55" + data + bytes([0xFF - sum(data) % 256])


class FakeTPI:
    def __init__(self, reply=b""):
        self.reply = reply
        self.sent = []

    def write_raw(self, data):
        self.sent.append(data)

    def read_bytes(self, count):
        if len(self.reply) < count:
            raise TimeoutError("no data")
        data, self.reply = self.reply[:count], self.reply[count:]
        return data


def tpi(reply=b""):
    instrument = TPI("tpi", "None")
    instrument.connection_type = Instrument.VISA
    instrument.device = FakeTPI(reply)
    instrument._online = True
    return instrument


FREQUENCY = package(b"\x07\x09" + (1_000_000).to_bytes(4, "little"))


def test_read():
    assert tpi(FREQUENCY)["FREQUENCY"] == 1_000_000


def test_text_is_read_without_the_filling():
    reply = package(b"\x07\x02" + b"TPI-1001-B".ljust(16, b"\x00"))
    assert tpi(reply)["READ_MODEL_NUMBER"] == "TPI-1001-B"


@pytest.mark.parametrize(
    "reply", [b"\x00" + FREQUENCY, FREQUENCY[:-1] + b"\x00", FREQUENCY[:-3]]
)
def test_damaged_reply_is_not_a_value(reply, caplog):
    instrument = tpi(reply)
    assert instrument.get_value("FREQUENCY") is None
    assert not instrument._online  # connects again, since the next start is unknown
    assert "tpi" in caplog.text


def test_reply_to_another_command_is_not_a_value(caplog):
    instrument = tpi(package(b"\x07\x0a\x05"))
    assert instrument.get_value("FREQUENCY") is None
    assert instrument._online
    assert "unexpected reply" in caplog.text


def test_set(caplog):
    instrument = tpi(package(b"\x08\x0b"))
    instrument["OUTPUT_ON_OFF"] = "True"
    assert instrument.device.sent == [package(b"\x08\x0b\x01")]
    assert caplog.text == ""


def test_set_without_a_reply_is_offline():
    instrument = tpi()
    instrument["FREQUENCY"] = "1000000"
    assert not instrument._online
    instrument["FREQUENCY"] = "2000000"
    assert len(instrument.device.sent) == 1


def test_dummy_mode_sends_nothing():
    instrument = tpi()
    instrument.device = None
    instrument._dummy = True
    instrument["FREQUENCY"] = "1000000"
    instrument.command("OUTPUT_ON")


def test_problems_are_the_result():
    instrument = tpi(package(b"\x07\x0a\x05"))
    result = run_request(instrument, instrument.set_value, "FREQUENCY", 1_000_000)
    assert result[0] is Status.FAILED
    result = run_request(instrument, instrument.set_value, "FREQUENCY", "high")
    assert result[0] is Status.REJECTED


def dummy_tpi():
    instrument = TPI("tpi", "None")
    instrument._dummy = instrument._online = True
    return instrument


@pytest.mark.parametrize(
    "parameter, value",
    [("OUTPUT_ON_OFF", True), ("OUTPUT_LEVEL", -3), ("FREQUENCY", 2_450_000)],
)
def test_dummy_mode_keeps_what_was_set(parameter, value):
    instrument = dummy_tpi()
    instrument[parameter] = value
    assert instrument[parameter] == value
