"""The buttons of the status bar show the right state, and their popups work."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import datetime
import time
from types import SimpleNamespace

from fake_app import FakeApp
from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
import pytest

from hardware_control.base.alarm import Alarm
from hardware_control.gui.widgets import (
    AlarmButton,
    HealthButton,
    InstrumentsButton,
    SavingButton,
    ScanButton,
    StatusButton,
    StatusValue,
)
from hardware_control.gui.widgets.health import HealthWidget
from hardware_control.gui.widgets.status_bar import format_age


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def app(tmp_path):
    app = FakeApp(directory=tmp_path)
    app.skip_request_updates = set()
    app.last_messages = {}
    app.threads = []
    app.data_sets = {}
    app.birth_time = datetime.datetime.now(datetime.UTC)
    return app


def texts(button):
    """Return the texts in the open popup."""
    content = button.popup.content
    labels = [w.text() for w in content.findChildren(QLabel) if w.text()]
    return ([content.text()] if isinstance(content, QLabel) else []) + labels


def click(button, text):
    if not button.popup.isVisible():
        # windows of other tests can close it
        button.popup.closed_at -= 1
        button.click()
    [found] = [
        b for b in button.popup.content.findChildren(QPushButton) if b.text() == text
    ]
    found.click()
    QCoreApplication.processEvents()


class TestStatusButton:
    def test_state(self):
        button = StatusButton("Pump")
        assert (button.state, button.text()) == ("off", "Pump")
        button.set_state("ok", "Pump on", "since today")
        assert (button.state, button.text()) == ("ok", "Pump on")
        colors = set()
        for state in ("ok", "warning", "error", "off"):
            button.set_state(state, state)
            colors.add(button.icon().pixmap(10).toImage().pixelColor(5, 5).name())
        assert len(colors) == 4
        with pytest.raises(ValueError, match="unknown state 'good'"):
            button.set_state("good", "")

    def test_popup_shows_the_tooltip(self):
        button = StatusButton("Pump")
        button.click()
        assert not button.popup.isVisible()
        button.set_state("ok", "Pump on", "<b>since</b> today")
        button.click()
        assert button.popup.isVisible() and texts(button) == ["<b>since</b> today"]
        # with a real mouse, a click on the button first closes the popup
        button.popup.close()
        button.click()
        assert not button.popup.isVisible()
        button.popup.closed_at -= 1
        button.click()
        assert button.popup.isVisible()

    def test_an_error_is_logged_once(self, caplog):
        class Broken(StatusButton):
            broken = True

            def refresh(self):
                if self.broken:
                    raise KeyError("no value")

        button = Broken("Pump")
        for _ in range(3):
            button._refresh()
        assert caplog.text.count("Error in the status bar, 'Pump'") == 1
        button.broken = False
        button._refresh()
        button.broken = True
        button._refresh()
        assert caplog.text.count("Error in the status bar") == 2


class TestAlarms:
    def test_states(self, app):
        button = AlarmButton(app)
        assert (button.state, button.text()) == ("off", "No alarms")
        alarm = Alarm("PSU", "V_SET", threshold=5)
        app.alarm_manager.add_alarm(alarm)
        assert (button.state, button.text()) == ("ok", "Alarms OK")
        app._handle_value("PSU", "V_SET", 6)
        assert (button.state, button.text()) == ("error", "1 alarm")
        assert button.toolTip() == "PSU:V_SET"
        app.alarm_manager.remove_alarm(alarm)
        assert button.state == "off"

    def test_clear(self, app):
        app.set_name("PSU", "V_SET", "Heater", unit="V")
        alarms = [
            Alarm("PSU", "V_SET", threshold=5),
            Alarm("PSU", "V_READ", "Readback", threshold=1),
        ]
        for alarm in alarms:
            app.alarm_manager.add_alarm(alarm)
        button = AlarmButton(app)
        app._handle_value("PSU", "V_SET", 6)
        app._handle_value("PSU", "V_READ", 2)
        button.click()
        shown = texts(button)
        assert shown[:3] == ["Heater", "6.0 V", "PSU:V_SET > 5"]
        assert shown[3].startswith("since ")
        assert shown[4:7] == ["Readback", "2", "PSU:V_READ > 1"]
        click(button, "Clear all")
        assert button.state == "ok" and not any(a.latched for a in alarms)
        # the condition is still met: they go off again
        app._handle_value("PSU", "V_SET", 6)
        assert button.text() == "1 alarm"
        click(button, "Clear")
        assert button.state == "ok"

    def test_no_data(self, app):
        button = AlarmButton(app)
        alarm = Alarm("PSU", "V_SET", threshold=5, no_data_after=1)
        app.alarm_manager.add_alarm(alarm)
        alarm._last_data -= 10
        app.alarm_manager.check_no_data()
        button.click()
        assert "no data" in texts(button)
        assert abs(alarm.triggered_at - time.time()) < 5


def test_instruments(app):
    app._data["gauge"] = app._instrument()
    app._data["weather"] = app._instrument()
    app._data["hidden"] = app._instrument() | {"IGNORE": True}
    app.virtual_instruments.add("weather")
    app.last_messages["gauge"] = time.monotonic() - 300
    app._online_states["gauge"] = False
    button = InstrumentsButton(app)
    button.refresh()
    assert (button.state, button.text()) == ("error", "1/2 online")
    assert button.toolTip() == "Offline: gauge"
    button.click()
    assert texts(button) == ["PSU", "online", "never connected"] + [
        "gauge",
        "offline",
        "last message 5 min ago",
    ]
    app._online_states["gauge"] = True
    button.refresh()
    assert (button.state, button.text()) == ("ok", "2/2 online")
    assert "offline" not in texts(button)


def test_saving(app):
    button = SavingButton(app)
    button.refresh()
    assert button.state == "off"
    good = SimpleNamespace(
        error=None, last_write=time.monotonic(), current_file="data.sqlite", path=None
    )
    bad = SimpleNamespace(
        error="disk full", last_write=None, current_file=None, path="x.csv"
    )
    app.data_sets["a"] = SimpleNamespace(name="a", targets=[good])
    button.refresh()
    assert (button.state, button.text()) == ("ok", "Saving")
    app.data_sets["b"] = SimpleNamespace(name="b", targets=[])
    button.refresh()
    assert (button.state, button.text()) == ("warning", "Saving 1 of 2")
    app.data_sets["b"].targets.append(bad)
    button.refresh()
    assert (button.state, button.toolTip()) == ("error", "b: disk full")
    button.click()
    assert texts(button) == ["a", "data.sqlite", "written 0 s ago"] + [
        "b",
        "x.csv",
        "disk full",
    ]


def test_scan():
    scan = SimpleNamespace(
        scanning=False,
        scan_progress=40,
        scan_instrument="psu",
        scan_parameter="V",
        count=4,
        number_of_values=10,
    )
    scan.button_stop_scan = lambda: setattr(scan, "scanning", False)
    button = ScanButton(scan)
    button.refresh()
    button.click()
    assert button.state == "off" and not button.popup.isVisible()
    scan.scanning = True
    button.refresh()
    assert button.text() == "Scan 40 %"
    button.click()
    assert texts(button) == ["psu:V, 4 of 10 values"]
    click(button, "Stop scan")
    assert not scan.scanning and not button.popup.isVisible()
    assert button.text() == "No scan"


class TestHealth:
    @pytest.fixture
    def button(self, app):
        app.is_online = lambda name: True
        button = HealthButton(app)
        button.timer.stop()
        return button

    def test_slow_program(self, button):
        button.refresh()
        button._last = time.monotonic() - 1.1
        button.refresh()
        assert (button.state, button.text()) == ("ok", "Health OK")
        button._last = time.monotonic() - 4
        button.refresh()
        assert (button.state, button.text()) == ("warning", "Slow")
        assert "did not react for 3.0 s" in button.toolTip()
        button._delays = [(when - 60, delay) for when, delay in button._delays]
        button._last = time.monotonic() - 1
        button.refresh()
        assert button.state == "ok"

    @pytest.mark.parametrize("alive, state", [(True, "warning"), (False, "error")])
    def test_instrument_with_a_problem(self, app, button, alive, state):
        app.last_messages["PSU"] = time.monotonic() - 100
        app.threads.append(
            SimpleNamespace(
                name="PSU", is_alive=lambda: alive, priority_queue={}, native_id=0
            )
        )
        button.refresh()
        assert button.state == state
        assert button.text() == ("PSU not responding" if alive else "PSU stopped")

    def test_popup(self, button):
        button.click()
        assert isinstance(button.popup.content, HealthWidget)
        assert button.popup.content.timer.isActive()
        button.popup.close()
        assert not button.popup.content.timer.isActive()


def test_value(app):
    value = StatusValue(app, "PSU", "V_SET")
    assert value.text() == "V_SET: –"
    app.set_name("PSU", "V_SET", "Heater", unit="V")
    assert value.text() == "Heater: –"
    app._handle_value("PSU", "V_SET", 0.5)
    assert value.text() == "Heater: 500.0 mV"
    app.set_name("PSU", "V_SET", "Oven")
    assert value.text() == "Oven: 500.0 mV"


@pytest.mark.parametrize(
    "seconds, text",
    [(-1, "0 s ago"), (119, "119 s ago"), (150, "2 min ago"), (9000, "2 h ago")]
    + [(864000, "10 days ago")],
)
def test_format_age(seconds, text):
    assert format_age(seconds) == text
