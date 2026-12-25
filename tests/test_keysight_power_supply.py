"""Tests for the channels of the KeysightPowerSupply control."""

import pytest
from PyQt6.QtWidgets import QApplication

from hardware_control.gui.controls.KeysightPowerSupply import KeysightPowerSupply


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def no_validation(monkeypatch):
    monkeypatch.setattr(
        KeysightPowerSupply, "_validate_parameters", lambda self, required: None
    )


class FakeSupply:
    """Has all parameters, and records what the control uses.

    It cannot set anything: the control must not do this when it is created.
    """

    def __init__(self):
        self.updated, self.widgets, self.functions = set(), set(), {}

    def is_parameter(self, instrument, parameter):
        return True

    def add_widget(self, instrument, parameter, widget):
        self.widgets.add(parameter)

    def add_auto_update_instrument_parameter(self, instrument, parameter):
        self.updated.add(parameter)

    def on_change(self, instrument, parameter, function):
        self.functions[parameter] = function


@pytest.mark.parametrize("persona, buttons", [("3631A", 0), ("36313A", 2)])
def test_keysight_power_supply_uses_the_given_channels(persona, buttons):
    app = FakeSupply()
    control = KeysightPowerSupply(
        app, "psu", [1, 3], ["red", "blue"], set_voltage_channels=[3], persona=persona
    )
    assert [w.channel for w in control.channel_widgets] == [1, 3]
    assert sum(hasattr(w, "on_off") for w in control.channel_widgets) == buttons
    assert {"CH1_V_OUT", "CH3_V_OUT", "CH3_V_SET"} <= app.updated & app.widgets
    assert not any(name.startswith("CH2") for name in app.updated | app.widgets)


@pytest.mark.parametrize("persona, errors", [("E3631A", 0), ("E36312A", 1), (None, 0)])
def test_error_if_one_button_does_not_switch_all_channels(caplog, persona, errors):
    app = FakeSupply()
    control = KeysightPowerSupply(app, "psu", [1, 2, 3], ["red", "blue", "green"])
    app.functions["PERSONA"](persona)
    assert len(caplog.records) == errors
    assert control.instrument == "psu"


def test_no_check_with_a_button_for_each_channel():
    app = FakeSupply()
    KeysightPowerSupply(app, "psu", [1], ["red"], persona="E36312A")
    assert app.functions == {}
