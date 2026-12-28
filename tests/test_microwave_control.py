"""The MicrowaveController: online state, set and read back values."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from hardware_control.gui.controls.MicrowaveControl import MicrowaveController
from widget_app import RecordingApp


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


LEVELS = {"200 W (2 dBm)": "2", "155 W (0 dBm)": "0"}


@pytest.fixture
def app():
    app = RecordingApp(instruments=["mw"])
    app.read.update(FREQUENCY=None, OUTPUT_LEVEL=None, OUTPUT_ON_OFF=None)
    return app


@pytest.fixture
def control(app):
    control = MicrowaveController(app, "mw", name="MW", power_levels=LEVELS)
    app.control = control  # Qt deletes the widgets with it
    return control


@pytest.mark.parametrize(
    "online, text, color", [(True, "online", "green"), (False, "offline", "red")]
)
def test_the_online_state_is_a_colored_word(app, control, online, text, color):
    app.show("ONLINE", online)
    assert control.online_ind.text() == text
    assert color in control.online_ind.styleSheet()


def test_the_online_state_is_unknown_before_the_first_value(control):
    assert control.online_ind.text() == "unknown"


def test_the_button_has_no_label_of_its_own(control):
    assert control.on_off.label.text() == ""
    assert control.layout.itemAtPosition(0, 0).widget() is control.online_ind


def test_the_labels_say_set_and_out(control):
    texts = [control.layout.itemAtPosition(row, 0).widget().text() for row in (1, 2)]
    assert texts == ["Power set: ", "Power out: "]
    texts = [control.layout.itemAtPosition(row, 0).widget().text() for row in (3, 4)]
    assert texts == ["Frequency set (kHz): ", "Frequency out (kHz): "]


def test_the_power_out_uses_the_names_of_the_levels(app, control):
    app.show("OUTPUT_LEVEL", 2)
    assert control.power_read.text().strip() == "200 W (2 dBm)"
    app.show("OUTPUT_LEVEL", -7)
    assert control.power_read.text().strip() == "-7 dBm"


def test_the_frequency_out_is_shown_in_full(app, control):
    app.show("FREQUENCY", 2_450_000)
    assert control.frequency_read.text().strip() == "2450000"


def test_the_power_out_is_0_w_while_the_output_is_off(app, control):
    app.show("OUTPUT_LEVEL", 2)
    app.show("OUTPUT_ON_OFF", False)
    assert control.power_read.text().strip() == "0 W"
    app.show("OUTPUT_ON_OFF", True)
    assert control.power_read.text().strip() == "200 W (2 dBm)"


def test_the_frequencies_are_aligned_on_the_right(control):
    for widget in (control.frequency, control.frequency_read):
        assert widget.alignment() & Qt.AlignmentFlag.AlignRight
