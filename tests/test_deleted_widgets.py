"""The App forgets widgets that Qt deleted, for example with their window."""

from types import SimpleNamespace

from PyQt6 import sip
from PyQt6.QtWidgets import QApplication, QLabel, QWidget

from hardware_control.base.App import App


class Combined:
    """Not a widget itself, like HCDoubleSpinComboBox."""

    def __init__(self, parent):
        self.label = QLabel(parent)


def test_deleted_widgets_are_forgotten():
    qt = QApplication.instance() or QApplication([])
    window, closed = QWidget(), QWidget()
    kept = [QLabel(window), Combined(window), SimpleNamespace()]
    entry = {"widgets": [QLabel(closed), *kept, Combined(closed)]}
    assert len(App._existing_widgets(entry)) == 5

    sip.delete(closed)
    assert App._existing_widgets(entry) == kept
    assert entry["widgets"] == kept
    del qt
