"""Tests for the table of alarms."""

import pytest
from PyQt6.QtWidgets import QApplication

from hardware_control.base.alarm import Alarm
from hardware_control.base.alarm_manager import AlarmManager
from hardware_control.gui.widgets import AlarmPanel


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


class FakeApp:
    def __init__(self):
        self.alarm_manager = AlarmManager(self)

    def get_name(self, instrument, parameter, default=None):
        return {"I": "Current"}.get(parameter, default)


def texts(panel, row):
    return [panel.table.item(row, column).text() for column in range(2, 9)]


def test_alarm_panel():
    app = FakeApp()
    panel = AlarmPanel(app)
    alarm = Alarm("psu", "V", "HV", ">", 10, duration=3, action=lambda a: None)
    app.alarm_manager.add_alarm(alarm)
    app.alarm_manager.add_alarm(Alarm("psu", "I", "", "<", 1, no_data_after=30))
    app.alarm_manager.add_alarm(Alarm("psu", "V", compare_to="V_SET", threshold=0.5))
    header = [
        panel.table.horizontalHeaderItem(i).text()
        for i in range(panel.table.columnCount())
    ]
    assert header[-2:] == ["Dur [s]", "No data [s]"]
    assert texts(panel, 0) == ["HV", "psu", "V", ">", "10", "3", "off"]
    assert texts(panel, 1)[-2:] == ["0.0", "30"]
    assert texts(panel, 1)[0] == "Current"
    assert texts(panel, 2)[:5] == ["psu:V", "psu", "|V - V_SET|", ">", "0.5"]
    app.alarm_manager.remove_alarm(alarm)
    assert panel.table.rowCount() == 2
