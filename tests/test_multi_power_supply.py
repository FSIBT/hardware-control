"""The compact channels of MultiPowerSupply."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from hardware_control.gui.widgets import HCOnOffButton
from hardware_control.gui.controls.MultiPowerSupply import (
    RAMP_ARROWS,
    MultiPowerSupply,
)
from widget_app import RecordingApp


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def app():
    return RecordingApp()


def channel(app, **kwargs):
    arguments = {
        "show_VI_limits": True,
        "show_status_panel": True,
        "enable_power_buttons": "both",
    }
    psu = MultiPowerSupply(app, "psu", [0], **(arguments | kwargs))
    app.control = psu  # Qt deletes the channel with it
    return psu.channel_widgets[0]


def type_in(edit, text):
    edit.selectAll()
    QTest.keyClicks(edit, text)


def is_red(widget):
    return "red" in widget.styleSheet()


def test_only_named_channels_are_shown(app):
    psu = MultiPowerSupply(
        app,
        "psu",
        [0, 1, 2, 3],
        channel_names=["Suppressor", None, "", "PMT"],
        enable_power_buttons="both",
    )
    assert [w.channel for w in psu.channel_widgets] == [0, 3]
    assert [w.title() for w in psu.channel_widgets] == ["Suppressor", "PMT"]
    psu.enable_all()
    assert app.sent == [("CH0_ENABLE", True), ("CH3_ENABLE", True)]


def test_without_names_every_channel_is_shown_with_its_number(app):
    psu = MultiPowerSupply(app, "psu", [1, 2])
    assert [w.title() for w in psu.channel_widgets] == ["Channel 1", "Channel 2"]


def test_the_power_has_a_prefix(app):
    w = channel(app)
    app.show("CH0_V_OUT", 25.0)
    app.show("CH0_I_OUT", 2e-8)
    assert w.Power_out_value.text() == "500.0 nW"


def test_the_power_waits_for_both_values(app):
    w = channel(app)
    app.show("CH0_V_OUT", 25.0)
    assert w.Power_out_value.text() == "----"


def test_a_setting_above_the_max_is_red_and_not_sent(app):
    w = channel(app)
    app.show("CH0_V_MAX", 3000.0)
    w.Voltage.setFocus()
    type_in(w.Voltage, "5000")
    assert is_red(w.Voltage)  # already while typing
    QTest.keyClick(w.Voltage, Qt.Key.Key_Return)
    assert app.sent == []
    assert is_red(w.Voltage) and w.Voltage.text() == "5000"


def test_a_setting_within_the_max_is_sent(app):
    w = channel(app)
    app.show("CH0_I_MAX", 3e-4)
    type_in(w.Current, "2e-4")
    assert not is_red(w.Current)
    QTest.keyClick(w.Current, Qt.Key.Key_Return)
    assert app.sent == [("CH0_I_SET", "2e-4")]


def test_the_max_limits_the_magnitude(app):
    w = channel(app)
    app.show("CH0_V_MAX", 3000.0)
    type_in(w.Voltage, "-3500")
    assert is_red(w.Voltage)


def test_without_a_max_every_setting_is_sent(app):
    w = channel(app)
    type_in(w.Voltage, "5000")
    QTest.keyClick(w.Voltage, Qt.Key.Key_Return)
    assert app.sent == [("CH0_V_SET", "5000")]


def test_a_new_max_colors_the_setting(app):
    w = channel(app)
    type_in(w.Voltage, "5000")
    assert not is_red(w.Voltage)
    app.show("CH0_V_MAX", 3000.0)
    assert is_red(w.Voltage)


def test_escape_shows_the_setting_of_the_instrument_again(app):
    w = channel(app)
    app.show("CH0_V_MAX", 3000.0)
    app.read["CH0_V_SET"] = 1500.0
    type_in(w.Voltage, "5000")
    QTest.keyClick(w.Voltage, Qt.Key.Key_Escape)
    assert w.Voltage.text() == "1500.0"
    assert not is_red(w.Voltage) and not w.Voltage.isModified()


def test_a_reading_at_its_max_is_red(app):
    w = channel(app)
    app.show("CH0_V_MAX", 3000.0)
    app.show("CH0_V_OUT", 3000.0)
    assert is_red(w.Voltage_out)
    app.show("CH0_V_OUT", 100.0)
    assert not is_red(w.Voltage_out)


@pytest.mark.parametrize(
    "status, arrow",
    [("RAMPING_UP", RAMP_ARROWS["RAMPING_UP"]), ("RAMPING_DOWN", "\u2193")],
)
def test_ramping_shows_an_arrow(app, status, arrow):
    w = channel(app)
    app.show(f"CH0_{status}", True)
    assert w.ramp_arrow.text() == arrow
    app.show(f"CH0_{status}", False)
    assert w.ramp_arrow.text() == ""


def test_only_the_statuses_that_are_on_get_an_icon(app):
    w = channel(app)
    app.show("CH0_RAMPING_UP", True)  # shown by the arrow instead
    app.show("CH0_TRIPPED", True)
    shown = [label for label in w.status_icons.slots if label.pixmap()]
    assert len([label for label in shown if not label.pixmap().isNull()]) == 1
    assert w.status_icons.toolTip() == "Tripped"


def test_more_statuses_than_slots_end_with_a_count(app):
    w = channel(app)
    for status in ["OVER_CURRENT", "TRIPPED", "KILL", "INTERLOCKED", "DISABLED"]:
        app.show(f"CH0_{status}", True)
    assert w.status_icons.slots[-1].text() == "+3"
    assert len(w.status_icons.toolTip().splitlines()) == 5


def test_no_button_without_power_buttons(app):
    w = channel(app, enable_power_buttons="none")
    assert w.enabled_but is None


def test_no_max_row_without_limits(app):
    w = channel(app, show_VI_limits=False)
    assert not hasattr(w, "Voltage_max")


def test_no_status_icons_without_the_status_panel(app):
    w = channel(app, show_status_panel=False)
    assert w.status_icons is None and w.ramp_arrow is None


def test_parameters_that_the_driver_lacks_are_left_out(app):
    missing = {"CH0_V_MAX", "CH0_I_MAX", "CH0_RAMPING_UP", "CH0_TRIPPED"}
    app.is_parameter = lambda instrument, parameter: parameter not in missing
    channel(app)
    assert not missing & set(app.widgets)


def test_an_on_off_button_keeps_its_width(app):
    """The widest text sets the width; with "On" and "Off" one pixel differs."""
    button = HCOnOffButton(
        app, "psu", "CH0_ENABLE", text_checked="On", text_unchecked="Off for longer"
    )
    app.show("CH0_ENABLE", True)
    on = button.sizeHint().width()
    app.show("CH0_ENABLE", False)
    assert button.sizeHint().width() == on
    assert button.minimumSizeHint().width() <= on
