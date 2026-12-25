"""Number inputs: left/right selects a digit, up/down changes it."""

import doctest
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QEvent, QLocale, Qt
from PyQt6.QtGui import QDoubleValidator, QFocusEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from test_hc_widgets_user_edits import FakeApp

from hardware_control.gui.widgets import (
    HCDoubleSpinBox,
    HCDoubleSpinComboBox,
    HCLineEdit,
    HCSpinBox,
    digit_steps,
)
from hardware_control.gui.widgets.digit_steps import digit_places, step_text

KEYS = {
    "L": Qt.Key.Key_Left,
    "R": Qt.Key.Key_Right,
    "U": Qt.Key.Key_Up,
    "D": Qt.Key.Key_Down,
    "E": Qt.Key.Key_Return,
}


@pytest.fixture(scope="module", autouse=True)
def qapp():
    QLocale.setDefault(QLocale.c())
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def app():
    return FakeApp()


def press(widget, keys):
    for key in keys:
        QTest.keyClick(widget, KEYS[key])


def leave(widget):
    QApplication.sendEvent(widget, QFocusEvent(QEvent.Type.FocusOut))


def make(app, cls, value):
    widget = cls(app, "I", "P", "label")
    app.show(widget, value)
    edit = widget if cls is HCLineEdit else widget.lineEdit()
    edit.setCursorPosition(len(edit.text()))
    return widget, edit


def test_doctests():
    assert doctest.testmod(digit_steps).failed == 0


def test_digit_places():
    assert digit_places("1.5E+03") == [(0, 0), (2, -1)]
    assert digit_places("1,5") == [(0, 0), (2, -1)]
    for text in ["", "----", "1.2.3", "ON", "-", "nan", "."]:
        assert digit_places(text) == []


@pytest.mark.parametrize(
    "text, place, steps, expected",
    [
        ("9.95", -1, 1, "10.05"),
        ("100", 2, -1, "000"),
        ("000", 2, -1, "-100"),
        ("0.5", 0, -1, "-0.5"),
        ("-0.5", -1, 5, "0.0"),
        ("0,1", -1, 2, "0,3"),
        ("0.1", -1, 2, "0.3"),
        ("5", 0, 1, "6"),
    ],
)
def test_step_text(text, place, steps, expected):
    assert step_text(text, place, steps) == expected


@pytest.mark.parametrize("cls", [HCDoubleSpinBox, HCLineEdit])
@pytest.mark.parametrize(
    "keys, selected, result",
    [
        ("LU", "6", "123.46"),
        ("LLU", "5", "123.55"),
        ("LLLU", "4", "124.45"),
        ("LLLLUU", "4", "143.45"),
        ("LLLLLD", "0", "023.45"),
        ("LLLLLLLLU", "2", "223.45"),  # stops at the first digit
        ("LLLRRRRRU", "6", "123.46"),  # and at the last one
        ("RU", "6", "123.46"),
    ],
)
def test_select_and_step(app, cls, keys, selected, result):
    widget, edit = make(app, cls, "123.45")
    press(widget, keys)
    assert edit.text() == result
    assert edit.selectedText() == selected
    assert app.sent == []
    press(widget, "E")
    assert [(p, float(v)) for p, v in app.sent] == [("P", float(result))]
    # e.g. "23.45", the zero is only displayed
    assert not str(app.sent[0][1]).startswith("0")


def test_integer_spin_box_sends_every_step(app):
    spin, edit = make(app, HCSpinBox, "95")
    press(spin, "LLUUD")
    assert app.sent == [("P", 105), ("P", 115), ("P", 105)]
    assert edit.selectedText() == "0"


def test_digit_that_becomes_zero_stays_selected(app):
    spin, edit = make(app, HCDoubleSpinBox, "200")
    press(spin, "LLLLLDD")
    assert (edit.text(), edit.selectedText()) == ("000.00", "0")
    press(spin, "D")
    assert (edit.text(), edit.selectedText()) == ("-100.00", "1")
    press(spin, "UU")
    assert spin.value() == 100
    press(spin, "D")
    leave(spin)
    assert edit.text() == "0.00"
    assert app.sent == [("P", 0.0)]


def test_line_edit_sends_and_shows_no_padding_after_leaving(app):
    line, edit = make(app, HCLineEdit, "100.5")
    press(line, "LLLLD")
    assert edit.text() == "000.5"
    leave(line)
    assert edit.text() == "0.5"
    assert app.sent == [("P", "0.5")]


def test_highlight_ends_but_the_digit_stays_selected(app, monkeypatch):
    monkeypatch.setattr(HCDoubleSpinBox, "HIGHLIGHT_TIME", 50)
    spin, edit = make(app, HCDoubleSpinBox, "123")
    press(spin, "LLLL")
    assert edit.selectedText() == "2"
    QTest.qWait(200)
    assert edit.selectedText() == ""
    press(spin, "U")
    assert (spin.value(), edit.selectedText()) == (133, "3")


def test_typing_replaces_the_digit_and_ends_the_selection(app):
    spin, edit = make(app, HCDoubleSpinBox, "123.45")
    press(spin, "LLLL")
    QTest.keyClicks(spin, "9")
    assert edit.text() == "193.45"
    press(spin, "U")  # a normal step again
    assert spin.value() == 194.45


@pytest.mark.parametrize("end", ["click", "leave"])
def test_clicking_or_leaving_ends_the_selection(app, end):
    spin, edit = make(app, HCDoubleSpinBox, "123")
    press(spin, "LLLLL")
    if end == "click":
        QTest.mouseClick(edit, Qt.MouseButton.LeftButton)
    else:
        leave(spin)
    press(spin, "U")
    assert spin.value() == 124
    assert spin.singleStep() == 1


def test_looking_at_digits_sends_nothing(app):
    for cls in (HCSpinBox, HCDoubleSpinBox, HCLineEdit):
        widget, _ = make(app, cls, "123")
        press(widget, "LLRE")
        leave(widget)
    assert app.sent == []


def test_steps_stay_in_the_range(app):
    spin, _ = make(app, HCDoubleSpinBox, "95")
    spin.setRange(0, 100)
    press(spin, "LLLLU")
    assert spin.value() == 100
    line = HCLineEdit(app, "I", "P", "l", validator=QDoubleValidator(0, 100, 2))
    app.show(line, "95")
    press(line, "LLU")
    assert line.text() == "95"


def test_text_and_modifiers_work_as_before(app):
    line = HCLineEdit(app, "I", "P", "l", validator=None)
    app.show(line, "SLOW 1")
    line.setCursorPosition(6)
    press(line, "LU")
    assert (line.text(), line.selectedText()) == ("SLOW 1", "")
    assert line.cursorPosition() in (0, 5)  # where "up" goes depends on the platform
    app.show(line, "123")
    QTest.keyClick(line, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClick(line, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
    assert line.selectedText() == "23"


def test_read_only_is_not_changed(app):
    for cls in (HCSpinBox, HCLineEdit):
        widget, edit = make(app, cls, "123")
        widget.setReadOnly(True)
        press(widget, "LLU")
        assert edit.text() == "123"


def test_scientific_notation(app):
    line, _ = make(app, HCLineEdit, "9.50E+03")
    press(line, "LLLU")
    assert line.selectedText() == "0" and line.text() == "10.50E+03"


def test_unit_spin_box(app):
    widget = HCDoubleSpinComboBox(app, "I", "P", "l", {"V": 1, "mV": 1e-3})
    app.show(widget, "12")
    widget.combo.setCurrentText("mV")
    widget.spin.lineEdit().setCursorPosition(8)
    press(widget.spin, "LLLLLE" + "U" + "E")  # 12000.00: the hundreds
    assert app.sent == [("P", pytest.approx(12.1))]
