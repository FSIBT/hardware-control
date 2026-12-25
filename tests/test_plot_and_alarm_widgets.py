"""Tests for the plots and the table of alarms."""

import matplotlib.dates as mdates
import pandas as pd
import pytest
from PyQt6.QtWidgets import QApplication

from hardware_control.base.alarm import Alarm
from hardware_control.base.alarm_manager import AlarmManager
from hardware_control.gui.widgets import AlarmPanel, PlotTool


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


class FakeDataset:
    instruments = [("a", "empty", 1), ("a", "wrong axis", 3), ("a", "x", 1)]

    def get_name(self, key):
        return key

    def to_pandas(self, columns, cleanup):
        time = 1735000000.0  # 2024-12-24 00:26:40 UTC
        rows = [] if columns[1] == "a:empty" else [[time, 1.0], [time + 1, 2.0]]
        return pd.DataFrame(rows, columns=columns, dtype=float)


class FakeApp:
    globalRefreshRate = 1000

    def __init__(self):
        self.data_sets = {"data": FakeDataset()}
        self.alarm_manager = AlarmManager(self)


@pytest.mark.parametrize("kwargs, hour", [({}, 16), ({"time_zone": "Asia/Tokyo"}, 9)])
def test_plot_shows_other_data_in_its_time_zone(kwargs, hour):
    plot = PlotTool(FakeApp(), active_update=False, **kwargs)
    plot.set_dataset("data")
    plot.update()
    (line,) = plot.plot_obj_lst
    assert list(line.get_ydata()) == [1, 2]
    assert mdates.num2date(line.get_xdata()[0]).hour == hour


def texts(panel, row):
    return [panel.table.item(row, column).text() for column in range(2, 9)]


def test_alarm_panel():
    app = FakeApp()
    panel = AlarmPanel(app)
    alarm = Alarm("psu", "V", "HV", ">", 10, duration=3, action=lambda a: None)
    app.alarm_manager.add_alarm(alarm)
    app.alarm_manager.add_alarm(Alarm("psu", "I", "I", "<", 1, no_data_after=30))
    header = [
        panel.table.horizontalHeaderItem(i).text()
        for i in range(panel.table.columnCount())
    ]
    assert header[-2:] == ["Dur [s]", "No data [s]"]
    assert texts(panel, 0) == ["HV", "psu", "V", ">", "10", "3", "off"]
    assert texts(panel, 1)[-2:] == ["0.0", "30"]
    app.alarm_manager.remove_alarm(alarm)
    assert panel.table.rowCount() == 1
