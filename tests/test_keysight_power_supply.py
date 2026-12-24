"""Tests for the channels of the KeysightPowerSupply control."""

import pytest
from PyQt6.QtWidgets import QApplication

from hardware_control.gui.controls.KeysightPowerSupply import KeysightPowerSupply


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


class FakeSupply:
    """Has all parameters, and records what the control uses."""

    def __init__(self):
        self.updated, self.widgets = set(), set()

    def is_parameter(self, instrument, parameter):
        return True

    def add_widget(self, instrument, parameter, widget):
        self.widgets.add(parameter)

    def add_auto_update_instrument_parameter(self, instrument, parameter):
        self.updated.add(parameter)

    def set_instrument_parameter(self, *args):
        pass

    call_instrument_command = set_instrument_parameter


@pytest.mark.parametrize("persona, buttons", [("3631A", 0), ("36313A", 2)])
def test_keysight_power_supply_uses_the_given_channels(monkeypatch, persona, buttons):
    monkeypatch.setattr(
        KeysightPowerSupply, "_validate_parameters", lambda self, required: None
    )
    app = FakeSupply()
    control = KeysightPowerSupply(
        app, "psu", [1, 3], ["red", "blue"], set_voltage_channels=[3], persona=persona
    )
    assert [w.channel for w in control.channel_widgets] == [1, 3]
    assert sum(hasattr(w, "on_off") for w in control.channel_widgets) == buttons
    assert {"CH1_V_OUT", "CH3_V_OUT", "CH3_V_SET"} <= app.updated & app.widgets
    assert not any(name.startswith("CH2") for name in app.updated | app.widgets)
