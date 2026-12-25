"""Lakeshore drivers: commands as in the manuals."""

import pytest

from hardware_control.base.result import Status
from hardware_control.base.zmq_helper import run_request
from hardware_control.instruments import Lakeshore_224, Lakeshore_372

from fake_device import FakeSocket, online


class Monitor(FakeSocket):
    """Remembers the curve of each channel."""

    def __init__(self, curves):
        super().__init__()
        self.curves = curves

    def sendall(self, data):
        super().sendall(data)
        command = self.sent[-1].strip()
        if command.startswith("INCRV "):
            channel, curve = command[6:].split(",")
            self.curves[channel] = int(curve)

    def recv(self, size):
        command, channel = self.sent[-1].split()
        if command == "KRDG?":
            return b"+77.350\r\n"
        return f"{self.curves[channel]:02d}\r\n".encode()


@pytest.mark.parametrize("cls, channel", [(Lakeshore_224, "C1"), (Lakeshore_372, "16")])
def test_temperature_and_curve(cls, channel):
    monitor = online(cls("temp", "None"), Monitor({channel: 21}))
    assert monitor[f"CH{channel}_READ_TEMP"] == 77.35
    assert monitor[f"CH{channel}_CURVE"] == 21
    monitor[f"CH{channel}_CURVE"] = "23"
    assert monitor.device.sent[-1] == f"INCRV {channel},23\r\n"
    assert f"CH{channel}_READ_TEMP" not in monitor.set_commands


def test_on_off_keeps_the_curve():
    monitor = online(Lakeshore_224("temp", "None"), Monitor({"A": 21}))
    assert monitor["CHA_ON-OFF"] is True
    monitor["CHA_ON-OFF"] = "False"
    assert monitor.device.curves == {"A": 0}
    assert monitor["CHA_ON-OFF"] is False
    monitor["CHA_ON-OFF"] = "False"  # does not forget the curve
    monitor["CHA_ON-OFF"] = "True"
    assert monitor.device.curves == {"A": 21}
    monitor["CHA_ON-OFF"] = "True"
    assert monitor.device.curves == {"A": 21}


def test_on_without_a_known_curve_is_logged(caplog):
    monitor = online(Lakeshore_224("temp", "None"), Monitor({"A": 0}))
    status, text = run_request(monitor, monitor.set_value, "CHA_ON-OFF", True)
    assert status is Status.FAILED and "CHA_CURVE" in text
    assert monitor.device.curves == {"A": 0}
    assert "CHA_CURVE" in caplog.text
