"""HC widgets only send a value that the user changed, never one the program displays."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from hardware_control.base.result import Result, Status
from hardware_control.gui.controls.IOModule import DigitalInputChannel
from hardware_control.gui.controls.MultiPowerSupply import MultiPowerSupply
from hardware_control.gui.controls.Oscilloscope import Oscilloscope
from hardware_control.gui.widgets import (
    HCComboBox,
    HCDoubleSpinBox,
    HCDoubleSpinComboBox,
    HCFixedLabel,
    HCLabel,
    HCOnOffButton,
    HCOnOffIndicator,
    HCSpinBox,
)
from hardware_control.gui.widgets.hc_widgets import is_same
from hardware_control.instruments.keysight import Keysight_4000X
from widget_app import WidgetApp


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


class FakeApp(WidgetApp):
    """Records what is sent, and answers with the values in ``read``."""

    def __init__(self, read=None, readable=True):
        self.read = read or {}
        self.sent = []
        self.readable = readable
        self.fail = set()

    def add_widget(self, *args):
        pass

    def add_hook(self, *args, **kwargs):
        pass

    def add_auto_update_instrument_parameter(self, *args):
        pass

    def get_instrument_parameters_and_commands(self, instrument):
        return (["P"] if self.readable else [], ["P"], [])

    def get_instrument_parameter(self, instrument, parameter, return_set_value=False):
        if return_set_value:
            return self.sent[-1][1] if self.sent else None
        return self.read.get(parameter)

    def set_instrument_parameter(
        self, instrument, parameter, value, on_result=lambda _: None
    ):
        if parameter in self.fail:
            raise ValueError(parameter)
        self.sent.append((parameter, value))
        on_result(Result(instrument, parameter, value, Status.DONE))

    def show(self, widget, value):
        self.read["P"] = value
        widget.hc_update()


@pytest.fixture
def app():
    return FakeApp()


def type_text(spin, text):
    spin.selectAll()
    QTest.keyClicks(spin.lineEdit(), text)


def enter(spin):
    QTest.keyClick(spin.lineEdit(), Qt.Key.Key_Return)


@pytest.mark.parametrize("cls", [HCSpinBox, HCDoubleSpinBox])
class TestSpinBoxes:
    def test_program_never_sends(self, app, cls):
        w = cls(app, "i", "P", "label")
        w.setMinimum(1)
        w.setMaximum(5000)
        w.setValue(7)
        app.show(w, "2000")
        w.editingFinished.emit()  # as on loss of focus
        assert w.value() == 2000
        assert app.sent == []

    @pytest.mark.parametrize("value", ["-5", "100", "250000"])
    def test_values_outside_of_the_qt_default_range(self, app, cls, value):
        w = cls(app, "i", "P", "label")
        app.show(w, value)
        assert w.value() == float(value)

    def test_typed_value_is_sent_once(self, app, cls):
        w = cls(app, "i", "P", "label")
        type_text(w, "1234")
        assert app.sent == []  # not for every key: 1, 12, 123, ...
        enter(w)
        w.editingFinished.emit()
        [(_, value)] = app.sent
        assert float(value) == 1234

    def test_readback_after_an_edit_is_not_sent(self, app, cls):
        w = cls(app, "i", "P", "label")
        type_text(w, "12")
        enter(w)
        app.sent.clear()
        app.show(w, "13")
        w.editingFinished.emit()
        assert app.sent == []

    def test_configured_range_is_kept_and_reported(self, app, cls, caplog):
        w = cls(app, "i", "P", "label")
        w.setRange(0, 10)
        app.show(w, "9999999999")
        app.show(w, "9999999999")
        assert w.value() == 10
        assert caplog.text.count("cannot display") == 1
        w.editingFinished.emit()
        assert app.sent == []


def test_spin_box_step_is_sent_at_once(app):
    w = HCSpinBox(app, "i", "P", "label")
    app.show(w, "5")
    QTest.keyClick(w, Qt.Key.Key_Up)
    assert app.sent == [("P", 6)]
    w.setMaximum(6)
    QTest.keyClick(w, Qt.Key.Key_Up)  # nothing changes at the limit
    w.editingFinished.emit()
    assert app.sent == [("P", 6)]


def test_spin_box_accepts_float_text(app):
    w = HCSpinBox(app, "i", "P", "label")
    app.show(w, "1.0E+3")
    assert w.value() == 1000


def test_double_spin_box_step_is_sent_when_finished(app):
    w = HCDoubleSpinBox(app, "i", "P", "label")
    app.show(w, "-0.5")
    QTest.keyClick(w, Qt.Key.Key_Down)
    assert app.sent == []
    enter(w)
    assert app.sent == [("P", -1.5)]


class TestUnits:
    @pytest.fixture
    def w(self, app):
        w = HCDoubleSpinComboBox(
            app, "i", "P", "label", units={"s": 1, "ms": 1e-3, "us": 1e-6}
        )
        w.spin.setDecimals(3)
        return w

    def test_unit_change_only_changes_the_display(self, app, w):
        app.show(w, "0.002")
        w.combo.setCurrentText("ms")
        assert w.spin.value() == pytest.approx(2)
        w.combo.setCurrentText("us")
        assert w.spin.value() == pytest.approx(2000)
        w.combo.setCurrentText("s")
        w.spin.editingFinished.emit()
        assert app.sent == []

    def test_no_precision_is_lost_by_changing_units(self, app, w):
        app.show(w, "0.0000123")
        w.combo.setCurrentText("ms")
        w.combo.setCurrentText("us")
        assert w.spin.value() == pytest.approx(12.3)

    def test_edit_is_sent_in_the_fundamental_unit(self, app, w):
        w.combo.setCurrentText("ms")
        assert app.sent == []
        type_text(w.spin, "5")
        enter(w.spin)
        w.combo.setCurrentText("us")
        assert w.spin.value() == pytest.approx(5000)
        [(_, value)] = app.sent
        assert value == pytest.approx(5e-3)


def test_combo_box_sends_only_a_choice_by_the_user(app):
    w = HCComboBox(app, "i", "P", "label", items=["A", "B", "C"])
    app.show(w, "B")
    w.setCurrentText("C")
    assert app.sent == []
    QTest.keyClick(w, Qt.Key.Key_Up)
    assert app.sent == [("P", "B")]


class TestOnOffButton:
    @pytest.mark.parametrize(
        "state, sent",
        [
            (None, False),
            ("None", False),
            ("True", False),
            ("TRUE", False),
            ("False", True),
            (True, False),
            (False, True),
            ("ON", False),
            (0, True),
            # it is not clear what this means
            ("?", False),
            (5.0, False),
        ],
    )
    def test_click(self, state, sent):
        app = FakeApp({"P": state})
        HCOnOffButton(app, "i", "P").click()
        assert app.sent == [("P", sent)]

    def test_clicks_without_a_readback_yet_never_turn_on(self, app):
        w = HCOnOffButton(app, "i", "P")
        w.click()
        w.click()
        assert app.sent == [("P", False), ("P", False)]

    def test_set_only_parameter_toggles(self):
        app = FakeApp(readable=False)
        w = HCOnOffButton(app, "i", "P")
        for _ in range(3):
            w.click()
        assert [v for _, v in app.sent] == [False, True, False]


@pytest.mark.parametrize(
    "value, text",
    [(True, "On"), ("ON", "On"), (1, "On"), (False, "Off"), ("0", "Off")]
    + [("?", "unknown"), ({"a": 1}, "unknown")],
)
def test_on_and_off_are_displayed(value, text):
    app = FakeApp({"P": value})
    for widget in (
        HCOnOffButton(app, "i", "P"),
        HCOnOffIndicator(app, "i", "P", show_text=True),
    ):
        widget.hc_update()
        assert widget.text().strip().casefold() == text.casefold()


@pytest.mark.parametrize(
    "value, option, same",
    [
        ("SINE", "Sine", True),
        (5, "5", True),
        (5.0, "5", True),
        ("+5.0E+00", 5, True),
        (True, "ON", True),
        (True, "True", True),
        (True, "OFF", False),
        (False, "OFF", True),
        (False, "", False),
        (True, "Sine", False),
        ("a", "b", False),
        (5, "a", False),
        ({"a": 1}, "a", False),
        (np.arange(3), "a", False),
    ],
)
def test_is_same(value, option, same):
    assert is_same(value, option) is same


def test_combo_box_with_other_types():
    app = FakeApp({"P": 2.0, "Q": True, "R": 20e6, "S": "?"})
    number = HCComboBox(app, "i", "P", "P", ["1", "2"])
    switch = HCComboBox(app, "i", "Q", "Q", ["OFF", "ON"])
    table = HCComboBox(
        app,
        "i",
        "R",
        "R",
        ["Off", "20 MHz"],
        lookuptable={"Off": 0, "20 MHz": 20000000},
    )
    unknown = HCComboBox(app, "i", "S", "S", ["a", "b"])
    for w in (number, switch, table, unknown):
        w.hc_update()
    texts = [w.currentText() for w in (number, switch, table, unknown)]
    assert texts == ["2", "ON", "20 MHz", ""]


@pytest.mark.parametrize(
    "value, unit, text",
    [
        (0.5, "V", "500.0 mV"),
        (3, "", "3"),
        (True, "V", "True V"),
        ([1, 2], "V", "[1, 2] V"),
        (True, "", "True"),
    ],
)
def test_labels_accept_all_types(value, unit, text):
    app = FakeApp({"P": value})
    label = HCLabel(app, "i", "P", "P", unit)
    fixed = HCFixedLabel(app, "i", "P", unit=unit)
    for w in (label, fixed):
        w.hc_update()
        assert w.text().strip() == text


@pytest.mark.parametrize(
    "value, expected",
    [
        ("True", "high_indicator"),
        ("False", "low_indicator"),
        (True, "high_indicator"),
        (False, "low_indicator"),
        ("1", "high_indicator"),
        ("0", "low_indicator"),
        (None, "na_indicator"),
        ("None", "na_indicator"),
        ("?", "error_indicator"),
    ],
)
def test_digital_input_display(value, expected):
    app = FakeApp({"CH1/di0_DIGITAL": value})
    w = DigitalInputChannel(app, "io", "1/di0", "Interlock")
    w.hc_update()
    shown = w.measurement_label.pixmap().toImage()
    assert shown == getattr(w, expected).toImage()
    for other in {"high", "low", "error", "na"} - {expected.split("_")[0]}:
        assert shown != getattr(w, f"{other}_indicator").toImage()


@pytest.mark.parametrize(
    "method, value", [("enable_all", True), ("disable_all", False)]
)
def test_all_channels_are_switched_even_if_one_fails(app, method, value):
    w = MultiPowerSupply(app, "psu", [1, 2, 3], enable_power_buttons="both")
    app.sent.clear()
    app.fail = {"CH2_ENABLE"}
    getattr(w, method)()
    assert app.sent == [("CH1_ENABLE", value), ("CH3_ENABLE", value)]


def test_oscilloscope_accepts_the_keysight_driver_and_sends_nothing():
    driver = Keysight_4000X("scope", "None")
    app = FakeApp()
    app.instruments = ["scope"]
    app.get_instrument_parameters_and_commands = lambda _: driver.list_parameters()
    Oscilloscope(app, "scope", [1, 2, 3, 4], "Scope")
    assert app.sent == []


@pytest.mark.parametrize("cls", [HCDoubleSpinBox, HCSpinBox])
@pytest.mark.parametrize("value", ["nan", "inf", "9.91E37"])
def test_no_steps_from_a_value_that_is_not_shown(app, cls, value, caplog):
    spin = cls(app, "PSU", "P", "label")
    app.show(spin, "5")
    app.show(spin, value)
    app.show(spin, value)
    assert caplog.text.count("cannot display") == 1
    before = spin.value()
    assert spin.value() != spin.minimum()
    spin.stepBy(1)
    spin.value_change()
    assert spin.value() == before and app.sent == []
    # a typed value is sent, and a good one can be stepped again
    type_text(spin, "7")
    spin.value_change()
    assert float(app.sent.pop()[1]) == 7
    app.show(spin, "8")
    spin.stepBy(1)
    spin.value_change()
    assert float(app.sent[-1][1]) == 9


def test_a_readback_replaces_an_edit_that_was_not_sent(app):
    spin = HCDoubleSpinBox(app, "PSU", "P", "label")
    app.show(spin, "3")
    spin.stepBy(1)  # e.g. the mouse wheel, without the focus
    app.show(spin, "5.1234")
    spin.value_change()
    assert app.sent == []


def test_a_label_keeps_its_width_when_the_number_changes():
    """Widgets next to it do not move when a value gets another digit."""
    app = FakeApp({"P": 0.284})
    label = HCLabel(app, "i", "P", "P", "kV", use_prefix=False)
    widths = []
    for value in (0.284, 12.284, 1.1, 0.284):
        app.read["P"] = value
        label.hc_update()
        widths.append(label.minimumSizeHint().width())
    assert len(set(widths)) == 1, widths
    # a longer text gets the room it needs, and keeps it
    app.read["P"] = "a text much longer than ten digits"
    label.hc_update()
    wide = label.minimumSizeHint().width()
    assert wide > widths[0]
    app.read["P"] = 1.0
    label.hc_update()
    assert label.minimumSizeHint().width() == wide
