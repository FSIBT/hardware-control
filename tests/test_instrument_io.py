"""Tests for how the Instrument base class talks to devices."""

import socketserver
import struct
import threading

import pytest
from fake_device import FakeVisa, online
from pymodbus.client import ModbusTcpClient
from pymodbus.pdu import ExceptionResponse

from hardware_control.base.Instrument import Instrument
from hardware_control.instruments.alicat.Alicat_M_Series import Alicat_M_Series


def test_set_attribute_does_not_hide_the_instrument_value():
    visa = FakeVisa({"V?": "3"})
    instrument = online(Instrument("PSU", "ASRL1"), visa)
    instrument.add_parameter("V", read_command="V?", set_command="V {}")
    instrument.V = 10
    assert visa.sent == ["V 10"]
    assert instrument.V == "3"
    assert "V" not in vars(instrument)


class Chunks:
    """A socket that returns these chunks, and nothing once it is closed."""

    def __init__(self, *chunks):
        self.chunks = list(chunks)
        self.reads = 0

    def recv(self, size):
        self.reads += 1
        assert self.reads < 100, "reads forever from a closed connection"
        return self.chunks.pop(0) if self.chunks else b""


def test_recvall_joins_chunks():
    assert Instrument._recvall(Chunks(b"1.", b"23\r\n")) == b"1.23\r\n"


@pytest.mark.parametrize("chunks", [(), (b"1.2",)])
def test_recvall_with_a_closed_connection(chunks):
    with pytest.raises(ConnectionError):
        Instrument._recvall(Chunks(*chunks))


def test_closed_connection_takes_the_instrument_offline():
    class Closed(Chunks):
        def sendall(self, data):
            pass

    instrument = Instrument("PSU", "127.0.0.1:1")
    instrument.device = Closed()
    instrument._online = True
    assert instrument.query("V?") is None
    assert instrument._online is False


@pytest.fixture
def alicat(monkeypatch):
    """The driver with a real pymodbus client, of which only the transport is replaced."""
    client = ModbusTcpClient("127.0.0.1")
    client.requests = []
    a, b = struct.unpack(">HH", struct.pack(">f", 1.5))

    def execute(no_response_expected, request):
        client.requests.append(request)
        reply = client.reply(request)
        return reply

    from pymodbus.pdu.register_message import (
        ReadInputRegistersResponse,
        WriteMultipleRegistersResponse,
    )

    client.reply = lambda request: (
        ReadInputRegistersResponse(registers=[a, b])
        if request.function_code == 4
        else WriteMultipleRegistersResponse()
    )
    monkeypatch.setattr(client, "execute", execute)
    driver = Alicat_M_Series("alicat", "127.0.0.1")
    driver.device = client
    driver._online = True
    return driver


def test_modbus(alicat):
    assert float(alicat["RATE"]) == 1.5
    alicat["RATE"] = 2.5
    read, write = alicat.device.requests
    assert read.dev_id == write.dev_id == alicat.unit
    assert struct.unpack(">f", struct.pack(">HH", *write.registers)) == (2.5,)
    assert alicat._online


def test_modbus_error_reply_is_logged(alicat, caplog):
    alicat.device.reply = lambda request: ExceptionResponse(request.function_code, 2)
    assert alicat.get_value("RATE") is None
    alicat["RATE"] = 1
    assert caplog.text.count("rejected") == 2
    assert alicat._online


def test_command_delay_is_the_time_between_two_commands():
    import time

    from fake_device import FakeVisa, online
    from hardware_control.base.Instrument import Instrument

    instrument = online(Instrument("x", "None"), FakeVisa({"V?": "1"}))
    instrument.command_delay = 0.05
    start = time.monotonic()
    instrument.write("A")
    assert time.monotonic() - start < 0.04
    instrument.write("B")
    instrument.query("V?")
    assert time.monotonic() - start >= 0.1
    assert instrument.device.sent == ["A", "B", "V?"]


def test_visa_with_the_default_backend():
    """The backend "@py" has to be installed together with hardware-control."""

    class Device(socketserver.StreamRequestHandler):
        def handle(self):
            for line in self.rfile:
                if line == b"V?\n":
                    self.wfile.write(b"1.5\n")

    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Device) as server:
        server.daemon_threads = True
        server.block_on_close = False
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            port = server.server_address[1]
            instrument = Instrument("PSU", f"TCPIP::127.0.0.1::{port}::SOCKET")
            assert instrument.connection_type == Instrument.VISA
            assert instrument.establish_connection()
            instrument._online = True
            assert instrument.query("V?") == "1.5"
            instrument.device.close()
            instrument.rm.close()
        finally:
            server.shutdown()
