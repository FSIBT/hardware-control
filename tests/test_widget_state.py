"""Widgets use the description of a parameter and show if something is wrong."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fake_app import FakeApp
import numpy as np
from PyQt6.QtCore import QCoreApplication, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
import pytest

from hardware_control.base.alarm import Alarm
from hardware_control.base.messages import Set
from hardware_control.base.parameter import Parameter
from hardware_control.base.result import Status
from hardware_control.gui.widgets import (
    HCComboBox,
    HCDoubleSpinBox,
    HCDoubleSpinComboBox,
    HCLabel,
    HCLineEdit,
    HCOnOffButton,
    HCOnOffIndicator,
    HCPushButton,
    HCSpinBox,
)
from hardware_control.gui.widgets.widget_state import (
    ALARM_COLOR,
    ERROR_COLOR,
    format_value,
)

UNITS = {"V": 1, "mV": 1e-3}
ALL = {
    "HCLabel": lambda app: HCLabel(app, "PSU", "V_SET"),
    "HCLineEdit": lambda app: HCLineEdit(app, "PSU", "V_SET"),
    "HCDoubleSpinBox": lambda app: HCDoubleSpinBox(app, "PSU", "V_SET"),
    "HCSpinBox": lambda app: HCSpinBox(app, "PSU", "V_SET"),
    "HCComboBox": lambda app: HCComboBox(app, "PSU", "V_SET", items=["1", "2"]),
    "HCOnOffButton": lambda app: HCOnOffButton(app, "PSU", "V_SET"),
    "HCOnOffIndicator": lambda app: HCOnOffIndicator(
        app, "PSU", "V_SET", show_text=True
    ),
    "HCDoubleSpinComboBox": lambda app: HCDoubleSpinComboBox(
        app, "PSU", "V_SET", "V", units=UNITS
    ),
}
all_widgets = pytest.mark.parametrize("name", ALL)


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def app(tmp_path):
    app = FakeApp(directory=tmp_path)
    app.skip_request_updates = set()
    app.alarm_manager.alarm_triggered.connect(app._show_alarm)
    app.alarm_manager.alarm_cleared.connect(app._show_alarm)
    return app


def describe(app, parameter="V_SET", **description):
    descriptions = app._data["PSU"]["__capabilities__"].setdefault("descriptions", {})
    descriptions[parameter] = Parameter(**description)


def show(app, value, parameter="V_SET"):
    app._handle_value("PSU", parameter, value)


def sent(app):
    return [m.value for _, m in app.zmq_publisher.messages if isinstance(m, Set)]


def main_part(widget):
    """Return what has the border, the tooltip, and so on."""
    return getattr(widget, "spin", widget)


def shown(widget):
    widget = main_part(widget)
    text = widget.currentText() if isinstance(widget, HCComboBox) else widget.text()
    return text.strip()


class TestDescription:
    def test_unit_of_a_label(self, app):
        describe(app, type=float, unit="V")
        labels = [
            HCLabel(app, "PSU", "V_SET", *arguments)
            for arguments in [(), ("Voltage [V]",), ("Voltage", ""), ("Voltage", "A")]
        ]
        show(app, 0.5)
        assert [shown(w) for w in labels] == ["500.0 mV", "0.5", "0.5", "500.0 mA"]

    def test_unit_and_limits_of_spin_boxes(self, app):
        describe(app, type=float, unit="V", minimum=-1.5, maximum=30.7)
        exact = HCDoubleSpinBox(app, "PSU", "V_SET")
        whole = HCSpinBox(app, "PSU", "V_SET")
        assert (exact.minimum(), exact.maximum()) == (-1.5, 30.7)
        assert (whole.minimum(), whole.maximum()) == (-1, 30)
        show(app, 5)
        assert (exact.text(), whole.text()) == ("5.00 V", "5 V")

    @pytest.mark.parametrize("maximum", [1e300, float("inf"), 2**40])
    def test_huge_limits(self, app, maximum):
        describe(app, type=float, minimum=-maximum, maximum=maximum)
        for cls in (HCSpinBox, HCDoubleSpinBox):
            w = cls(app, "PSU", "V_SET")
            assert (w.minimum(), w.maximum()) == (-1e9, 1e9)

    def test_the_widget_wins(self, app):
        describe(app, type=float, unit="V", minimum=0, maximum=30)
        w = HCDoubleSpinBox(app, "PSU", "V_SET", unit="Volt")
        w.setMaximum(5)
        app.set_limits("PSU", "V_SET", 1, 10)
        assert (w.minimum(), w.maximum(), w.suffix()) == (1, 5, " Volt")
        w.setSuffix(" kV")
        w.setRange(2, 3)
        app.set_limits("PSU", "V_SET", None, 10)
        assert (w.minimum(), w.maximum(), w.suffix()) == (2, 3, " kV")

    def test_a_later_name_and_unit(self, app):
        edit = HCLineEdit(app, "PSU", "V_SET")
        spin = HCDoubleSpinBox(app, "PSU", "V_SET")
        app.set_name("PSU", "V_SET", "Heater", unit="V")
        assert edit.label.text() == "Heater [V]: "
        assert spin.label.text() == "Heater: " and spin.suffix() == " V"

    def test_a_hook_can_change_the_unit(self, app):
        describe(app, type=float, unit="V", minimum=0, maximum=30)
        for hooks in ("widget", "read"):
            w = HCDoubleSpinBox(app, "PSU", "V_SET")
            assert w.suffix() == " V"
            if hooks == "widget":
                w.add_widget_hook(lambda v: v * 1000)
                assert w.maximum() == 1e9
            else:
                app.add_hook("PSU", "V_SET", "post_read_hooks", lambda v: v * 1000)
            assert w.suffix() == ""

    def test_choices(self, app):
        describe(app, type=str, choices=["Sine", "Square"])
        w = HCComboBox(app, "PSU", "V_SET")
        assert [w.itemText(i) for i in range(w.count())] == ["Sine", "Square"]
        show(app, "SQUARE")
        assert w.currentText() == "Square"
        # e.g. a remote instrument that is known only now
        describe(app, type=float, choices=[1, 2.5])
        app._tell_widgets("update_description", "PSU")
        show(app, 2.5)
        assert w.currentText() == "2.5" and w.count() == 2
        QTest.keyClick(w, Qt.Key.Key_Up)
        assert sent(app) == [1.0]

    def test_choices_of_a_switch(self, app):
        describe(app, type=bool)
        w = HCComboBox(app, "PSU", "V_SET")
        show(app, True)
        assert w.currentText() == "On"

    def test_text_in_a_line_edit(self, app):
        describe(app, type=str)
        w = HCLineEdit(app, "PSU", "V_SET")
        w.selectAll()
        QTest.keyClicks(w, "abc")
        QTest.keyClick(w, Qt.Key.Key_Return)
        assert sent(app) == ["abc"]

    def test_digits_with_a_unit(self, app):
        describe(app, type=float, unit="V")
        w = HCDoubleSpinBox(app, "PSU", "V_SET")
        show(app, 9)
        w.lineEdit().setCursorPosition(1)
        QTest.keyClick(w, Qt.Key.Key_Left)
        for _ in range(3):
            QTest.keyClick(w, Qt.Key.Key_Up)
        QTest.keyClick(w, Qt.Key.Key_Left)
        QTest.keyClick(w, Qt.Key.Key_Down)
        assert w.text() == "02.00 V" and w.value() == 2
        w._leave_digit()
        assert w.text() == "2.00 V"
        w.lineEdit().selectAll()
        QTest.keyClicks(w.lineEdit(), "7")
        QTest.keyClick(w, Qt.Key.Key_Return)
        assert sent(app)[-1] == 7


class TestValues:
    @all_widgets
    @pytest.mark.parametrize("value", [1, 1.0, "1", "+1.0E+00", np.float64(1)])
    def test_obvious_values(self, app, name, value, caplog):
        w = ALL[name](app)
        show(app, value)
        expected = {"HCOnOffButton": "On", "HCOnOffIndicator": "On", "HCComboBox": "1"}
        if name in expected:
            assert shown(w) == expected[name]
        else:
            assert float(shown(w)) == 1
        assert caplog.text == ""

    @all_widgets
    @pytest.mark.parametrize("value", ["?", {"a": 1}])
    def test_values_that_make_no_sense(self, app, name, value, caplog):
        if name == "HCLabel" or (name == "HCLineEdit" and value == "?"):
            return  # they show everything
        w = ALL[name](app)
        show(app, 1)
        for _ in range(3):
            show(app, value)
        assert caplog.text.count("cannot show") == 1
        assert "PSU:V_SET" in caplog.text and type(value).__name__ in caplog.text
        if isinstance(w, HCComboBox):
            assert w.currentIndex() == -1
        else:
            assert shown(w).casefold() == "unknown"
        # all others still work
        show(app, 1)
        assert shown(w).casefold() != "unknown"

    def test_nothing_is_sent_or_stepped_from_an_unknown_value(self, app):
        w = HCDoubleSpinBox(app, "PSU", "V_SET")
        show(app, "?")
        assert w.text() == "unknown"
        w.stepBy(1)
        w.editingFinished.emit()
        assert w.text() == "unknown" and sent(app) == []

    def test_typing_into_an_unknown_value(self, app):
        w = HCDoubleSpinBox(app, "PSU", "V_SET", unit="V")
        show(app, 1)
        show(app, "?")
        w.lineEdit().setCursorPosition(3)
        QTest.keyClick(w.lineEdit(), Qt.Key.Key_Backspace)
        QTest.keyClick(w, Qt.Key.Key_Return)
        assert sent(app) == []
        show(app, "?")
        w.lineEdit().setCursorPosition(3)
        QTest.keyClicks(w.lineEdit(), "52")
        QTest.keyClick(w, Qt.Key.Key_Return)
        assert w.text() == "52.00 V" and sent(app) == [52]

    def test_value_out_of_range_is_shown(self, app):
        describe(app, type=float, unit="V", minimum=0, maximum=10)
        w = HCDoubleSpinBox(app, "PSU", "V_SET")
        show(app, 12.5)
        assert w.text() == "12.5 V"
        w.editingFinished.emit()
        assert sent(app) == []
        # still outside, the limit must not be sent instead
        w.lineEdit().setCursorPosition(4)
        QTest.keyClicks(w.lineEdit(), "1")
        QTest.keyClick(w, Qt.Key.Key_Return)
        assert sent(app) == []

    def test_arrays_in_a_label(self, app):
        w = HCLabel(app, "PSU", "V_SET", "Trace", "V")
        show(app, np.zeros((2, 1000)))
        assert shown(w) == "2 x 1000 values"

    @all_widgets
    def test_type_that_can_never_be_shown(self, app, name, caplog):
        describe(app, type=np.ndarray)
        w = ALL[name](app)
        QCoreApplication.processEvents()
        assert ("cannot show" in caplog.text) is (name != "HCLabel")
        caplog.clear()
        # a hook takes, e.g., the mean value
        w = ALL[name](app)
        w.add_widget_hook(lambda value: value.mean())
        QCoreApplication.processEvents()
        assert "cannot show" not in caplog.text

    def test_combo_box_without_items(self, app, caplog):
        HCComboBox(app, "PSU", "V_SET")
        QCoreApplication.processEvents()
        assert "needs items" in caplog.text


class TestFocus:
    @pytest.mark.parametrize(
        "name", ["HCLineEdit", "HCDoubleSpinBox", "HCSpinBox", "HCDoubleSpinComboBox"]
    )
    def test_only_the_first_value_is_shown_with_the_focus(self, app, name, monkeypatch):
        w = ALL[name](app)
        part = main_part(w)
        monkeypatch.setattr(part, "hasFocus", lambda: True, raising=False)
        show(app, 1)
        assert float(shown(w)) == 1
        show(app, 2)
        assert float(shown(w)) == 1
        # but not if the user types already
        w = ALL[name](app)
        part = main_part(w)
        monkeypatch.setattr(part, "hasFocus", lambda: True, raising=False)
        part.selectAll()
        QTest.keyClicks(getattr(part, "lineEdit", lambda: part)(), "7")
        show(app, 1)
        assert float(shown(w)) == 7


class TestState:
    @all_widgets
    def test_offline(self, app, name):
        w = ALL[name](app)
        part = main_part(w)
        w.setToolTip("help")
        assert part.isEnabled() and part.toolTip() == "help"
        show(app, False, "ONLINE")
        assert not part.isEnabled() and not w.label.isEnabled()
        assert part.toolTip() == "help\n'PSU' is offline"
        show(app, True, "ONLINE")
        assert part.isEnabled() and part.toolTip() == "help"

    def test_the_program_can_disable_a_widget(self, app):
        w = HCSpinBox(app, "PSU", "V_SET")
        w.setEnabled(False)
        show(app, False, "ONLINE")
        show(app, True, "ONLINE")
        assert not w.isEnabled()
        show(app, False, "ONLINE")
        w.setDisabled(False)
        assert not w.isEnabled()
        show(app, True, "ONLINE")
        assert w.isEnabled()

    def test_online_itself_and_virtual_instruments_are_never_offline(self, app):
        show(app, False, "ONLINE")
        assert HCOnOffIndicator(app, "PSU", "ONLINE").isEnabled()
        app.virtual_instruments.add("PSU")
        assert HCLabel(app, "PSU", "V_SET").isEnabled()

    @pytest.mark.parametrize("name", ["HCLineEdit", "HCDoubleSpinBox"])
    def test_an_edit_is_not_sent_if_the_instrument_is_lost(self, app, name):
        w = ALL[name](app)
        w.show()
        w.setFocus()
        w.selectAll()
        QTest.keyClicks(getattr(w, "lineEdit", lambda: w)(), "5")
        show(app, False, "ONLINE")
        w.editingFinished.emit()
        w.hide()
        assert sent(app) == []

    def send(self, w, text="5"):
        spin = main_part(w)
        spin.selectAll()
        QTest.keyClicks(getattr(spin, "lineEdit", lambda: spin)(), text)
        QTest.keyClick(spin, Qt.Key.Key_Return)

    @pytest.mark.parametrize(
        "name", ["HCLineEdit", "HCDoubleSpinBox", "HCSpinBox", "HCDoubleSpinComboBox"]
    )
    def test_rejected(self, app, name, caplog):
        w = ALL[name](app)
        part = main_part(w)
        self.send(w)
        assert part._border is None
        app.answer(Status.REJECTED, "too high")
        assert part._border == ERROR_COLOR
        assert "rejected, too high" in part.toolTip()
        assert caplog.text.count("too high") == 1
        self.send(w, "4")
        app.answer()
        assert part._border is None and part.toolTip() == ""

    def test_the_border_stays_until_there_is_a_new_value(self, app):
        w = HCDoubleSpinBox(app, "PSU", "V_SET")
        show(app, 1)
        self.send(w)
        app.answer(Status.FAILED)
        show(app, 1)
        assert w._border == ERROR_COLOR
        show(app, 2)
        assert w._border is None

    def test_command(self, app):
        w = HCPushButton(app, "PSU", "ON", "On")
        w.click()
        app.answer(Status.FAILED, "error 5")
        assert w._border == ERROR_COLOR and "error 5" in w.toolTip()

    @all_widgets
    def test_alarm(self, app, name):
        w = ALL[name](app)
        alarm = Alarm("PSU", "V_SET", threshold=0.5)
        app.alarm_manager.add_alarm(alarm)
        show(app, 1)
        part = main_part(w)
        assert part._border == ALARM_COLOR
        assert part.toolTip() == "Alarm: PSU:V_SET > 0.5"
        show(app, 0)
        assert part._border == ALARM_COLOR  # until it is cleared
        app.alarm_manager.clear(alarm)
        assert part._border is None

    @all_widgets
    def test_the_border_is_painted(self, app, name):
        part = main_part(ALL[name](app))
        part.resize(120, 30)
        before = part.grab().toImage().pixelColor(60, 0).name()
        part.set_border(ERROR_COLOR)
        assert part.grab().toImage().pixelColor(60, 0).name() == ERROR_COLOR != before


@pytest.mark.parametrize(
    "value, unit, prefix, text",
    [
        (0.02, "V", None, "20.0 mV"),
        (0, "V", None, "0.0 V"),
        (0.5, "°C", None, "0.5 °C"),
        (295.15, "°C", None, "295.15 °C"),
        (2500, "kV", None, "2500 kV"),
        (0.5, "°C", True, "500.0 m°C"),
        (1234, "V", False, "1.23e+03 V"),
        ("5", "V", None, "5.0 V"),
        ("?", "°C", None, "? °C"),
        (True, "", None, "True"),
    ],
)
def test_format_value(value, unit, prefix, text):
    assert format_value(value, unit, prefix) == text


@all_widgets
def test_a_value_that_is_not_known_anymore(app, name):
    widget = ALL[name](app)
    show(app, 1)
    assert shown(widget).lower() != "unknown"
    show(app, None)
    assert shown(widget).lower() in ("unknown", "")
    show(app, 1)
    assert shown(widget).lower() not in ("unknown", "")
