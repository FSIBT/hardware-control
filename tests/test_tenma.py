"""Tenma power supply: status."""

import pytest

from hardware_control.instruments import TENMA_72_2710

from fake_device import FakeVisa, online


@pytest.mark.parametrize(
    "reply, voltage_mode, output",
    [("A", True, True), ("@", False, True), ("\x01", True, False), ("65", True, True)],
)
def test_status(reply, voltage_mode, output):
    psu = online(TENMA_72_2710("psu", "None"), FakeVisa({"STATUS?": reply}))
    psu.delay = 0
    status = psu["CH1_STATUS"]
    assert bool(status["CONTROL_MODE"]) == voltage_mode
    assert bool(status["ON_OFF"]) == output
