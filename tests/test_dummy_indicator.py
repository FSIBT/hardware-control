"""The status bar shows Dummy and the active faults in dummy mode."""

import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication

import hardware_control as hc
from hardware_control.base.HCMainWindow import HCMainWindow
from hardware_control.base.remote_access import RemoteAccess
from hardware_control.base.remote_access_gui import RemoteAccessIndicator
from hardware_control.base.status_button import StatusButton
from hardware_control.gui.widgets.simulation import SimulationWidget
from hardware_control.simulation import ManualClock
from hardware_control.simulation.app_simulation import AppSimulation
from hardware_control.simulation.dummy_indicator import DummyIndicator


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    yield QApplication.instance() or QApplication([])


def fake_app(tmp_path, dummy=True):
    app = MagicMock()
    app.settings_restore.mode = "off"
    app.remote_access = RemoteAccess("gui", tmp_path)
    app.dummy = dummy
    app.simulation = AppSimulation(SimpleNamespace(dummy=dummy))
    app.simulation.clock = ManualClock()
    supply = hc.Instrument("supply")
    supply._dummy = dummy
    supply.add_parameter("V", "V?", "V {}", dummy_return="0", type=float)
    app.simulation.add(supply)
    return app


def test_without_faults(qapp, tmp_path):
    indicator = DummyIndicator(fake_app(tmp_path))
    assert indicator.text() == "Dummy"
    assert indicator.state == "ok"
    assert "sim" in indicator.details


def test_with_faults(qapp, tmp_path):
    app = fake_app(tmp_path)
    indicator = DummyIndicator(app)
    app.simulation.trigger("supply", "offline")
    app.simulation.trigger("supply", "offset", parameter="V", value=1)
    indicator.refresh()
    assert indicator.text() == "Dummy: 2 faults"
    assert indicator.state == "warning"
    assert "supply offset parameter=V value=1.0" in indicator.details
    app.simulation.clear()
    indicator.refresh()
    assert indicator.text() == "Dummy"


def test_one_fault(qapp, tmp_path):
    app = fake_app(tmp_path)
    indicator = DummyIndicator(app)
    app.simulation.trigger("supply", "offline")
    indicator.refresh()
    assert indicator.text() == "Dummy: 1 fault"


def test_the_main_window_shows_it_in_dummy_mode(qapp, tmp_path):
    window = HCMainWindow(app=fake_app(tmp_path))
    statusbar = window.statusBar()
    assert window.dummy_indicator.parent() is statusbar
    window.resize(800, 300)
    window.show()
    QApplication.processEvents()
    assert window.remote_access_indicator.x() < window.dummy_indicator.x()
    window.close()


def test_not_outside_dummy_mode(qapp, tmp_path):
    window = HCMainWindow(app=fake_app(tmp_path, dummy=False))
    assert window.dummy_indicator is None
    assert window.findChildren(DummyIndicator) == []


def test_in_an_own_status_bar(qapp, tmp_path):
    from PyQt6.QtWidgets import QStatusBar

    window = HCMainWindow(app=fake_app(tmp_path))
    statusbar = QStatusBar()
    window.setStatusBar(statusbar)
    assert window.dummy_indicator.parent() is statusbar
    assert len(statusbar.findChildren(DummyIndicator)) == 1


def open_popup(indicator):
    # the popup of a StatusButton, which a click no longer opens
    StatusButton.open_popup(indicator)
    QApplication.processEvents()
    assert indicator.popup.isVisible()


def test_an_open_popup_shows_cleared_faults_as_gone(qapp, tmp_path):
    app = fake_app(tmp_path)
    indicator = DummyIndicator(app)
    app.simulation.trigger("supply", "offline")
    indicator.refresh()
    open_popup(indicator)
    assert "supply offline" in indicator.popup.content.text()
    app.simulation.clear()
    indicator.refresh()
    assert "supply offline" not in indicator.popup.content.text()
    indicator.popup.close()


def test_an_open_popup_is_kept_while_the_faults_stay(qapp, tmp_path):
    # so that text selected in it stays selected
    app = fake_app(tmp_path)
    indicator = DummyIndicator(app)
    app.simulation.trigger("supply", "offline")
    indicator.refresh()
    open_popup(indicator)
    content = indicator.popup.content
    indicator.refresh()
    assert indicator.popup.content is content
    indicator.popup.close()


def test_the_same_status_bar_set_again(qapp, tmp_path):
    window = HCMainWindow(app=fake_app(tmp_path))
    statusbar = window.statusBar()
    window.setStatusBar(statusbar)
    window.setStatusBar(statusbar)
    assert len(statusbar.findChildren(DummyIndicator)) == 1
    assert len(statusbar.findChildren(RemoteAccessIndicator)) == 1


def test_a_failing_simulation_does_not_stop_the_window(qapp, tmp_path):
    app = fake_app(tmp_path)
    app.simulation = MagicMock()
    app.simulation.active.side_effect = RuntimeError("broken simulator")
    window = HCMainWindow(app=app)
    assert window.dummy_indicator is not None


def test_click_opens_the_simulation_window(qapp, tmp_path):
    indicator = DummyIndicator(fake_app(tmp_path))
    indicator.click()
    window = indicator.simulation_window
    assert isinstance(window, SimulationWidget)
    assert window.isWindow()
    assert window.isVisible()
    assert not indicator.popup.isVisible()
    window.close()


def test_second_click_raises_the_same_window(qapp, tmp_path):
    indicator = DummyIndicator(fake_app(tmp_path))
    indicator.click()
    window = indicator.simulation_window
    indicator.click()
    assert indicator.simulation_window is window
    assert len(indicator.findChildren(SimulationWidget)) == 1
    window.close()


def test_closed_window_opens_again(qapp, tmp_path):
    indicator = DummyIndicator(fake_app(tmp_path))
    indicator.click()
    indicator.simulation_window.close()
    indicator.click()
    assert indicator.simulation_window.isVisible()
    indicator.simulation_window.close()
