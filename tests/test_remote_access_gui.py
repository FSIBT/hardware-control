"""Tests for the widgets that change the remote access settings."""

import os
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication, QLabel, QStatusBar, QWidget

from hardware_control.base.HCMainWindow import HCMainWindow
from hardware_control.base.remote_access import AccessMode, RemoteAccess
from hardware_control.base.remote_access_gui import (
    RemoteAccessIndicator,
    RemoteAccessPopup,
)


@pytest.fixture(scope="module")
def qapp():
    # no display is needed, e.g. in CI
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def app(qapp, tmp_path):
    fake = MagicMock()
    fake.settings_restore.mode = "off"
    fake.remote_access = RemoteAccess("gui", tmp_path)
    fake.dummy = False
    fake.set_remote_access = fake.remote_access.configure
    return fake


@pytest.fixture
def popup(app):
    widget = RemoteAccessPopup(app)
    widget.load()
    return widget


def test_popup_shows_current_settings(app):
    app.remote_access.configure("read-only", "2h", persist=True, token="secret")
    popup = RemoteAccessPopup(app)
    popup.load()
    assert popup.selected_mode() is AccessMode.READ_ONLY
    assert popup.keep.isChecked()
    assert popup.duration.text() == "2h"
    assert popup.token.text() == ""
    assert popup.token.placeholderText() == "set"


def test_popup_defaults(popup):
    assert popup.selected_mode() is AccessMode.OFF
    assert popup.duration.text() == "0"
    assert not popup.keep.isChecked()


def test_apply(app, popup):
    popup.mode_buttons[AccessMode.FULL].setChecked(True)
    popup.duration.setText("1h30m")
    popup.keep.setChecked(True)
    popup.apply()
    assert app.remote_access.mode is AccessMode.FULL
    assert 5300 < app.remote_access.remaining() <= 5400
    assert app.remote_access.persist


def test_apply_invalid_duration_keeps_settings(app, popup):
    popup.mode_buttons[AccessMode.FULL].setChecked(True)
    popup.duration.setText("soon")
    popup.apply()
    assert app.remote_access.mode is AccessMode.OFF
    assert "Invalid duration" in popup.message.text()


def test_generated_token_is_used(app, popup):
    popup.generate()
    token = popup.token.text()
    popup.mode_buttons[AccessMode.FULL].setChecked(True)
    popup.apply()
    assert app.remote_access.check_token(token)
    assert not app.remote_access.check_token("wrong")


def test_apply_keeps_token_unless_cleared(app):
    app.remote_access.configure("full", token="secret")
    popup = RemoteAccessPopup(app)
    popup.load()
    popup.apply()
    assert app.remote_access.token_required
    popup.load()
    popup.clear()
    popup.apply()
    assert not app.remote_access.token_required


def test_indicator(app):
    indicator = RemoteAccessIndicator(app)
    assert indicator.text() == "Remote: Off"
    app.remote_access.configure("read-only", "90")
    indicator.refresh()
    assert indicator.text() == "Remote: Read-only (1h30m)"
    assert indicator.state == "warning"


def test_indicator_opens_popup(app):
    indicator = RemoteAccessIndicator(app)
    indicator.open_popup()
    assert indicator.settings.isVisible()
    indicator.settings.close()


def main_window(app):
    return HCMainWindow(app=app)


def test_the_status_bar_always_exists(app):
    window = main_window(app)
    statusbar = window.findChild(QStatusBar)
    assert statusbar is not None
    assert window.remote_access_indicator.parent() is statusbar
    assert "Remote Access" in [a.text() for a in window.bar.actions()]


def first_widget(statusbar):
    """The widget at the left of a status bar."""
    widgets = [w for w in statusbar.findChildren(QWidget) if w.parent() is statusbar]
    return min(widgets, key=lambda w: w.x())


def test_indicator_is_at_the_left(app):
    window = main_window(app)
    window.statusBar().addPermanentWidget(QLabel("right"))
    window.statusBar().addWidget(QLabel("left"))
    window.resize(800, 300)
    window.show()
    QApplication.processEvents()
    assert first_widget(window.statusBar()) is window.remote_access_indicator
    window.close()


def test_indicator_at_the_left_of_an_own_status_bar(app):
    window = main_window(app)
    statusbar = QStatusBar()
    statusbar.addWidget(QLabel("left"))
    window.setStatusBar(statusbar)
    window.resize(800, 300)
    window.show()
    QApplication.processEvents()
    assert first_widget(statusbar) is window.remote_access_indicator
    assert len(statusbar.findChildren(RemoteAccessIndicator)) == 1
    window.close()


def test_no_indicator_if_not_wanted(app):
    window = HCMainWindow(app=app, remote_access_indicator=False)
    assert window.remote_access_indicator is None
    window.statusBar()
    window.setStatusBar(QStatusBar())
    assert window.remote_access_indicator is None
    assert window.findChildren(RemoteAccessIndicator) == []


def test_remove_remote_access_indicator(app):
    window = main_window(app)
    window.remove_remote_access_indicator()
    assert window.remote_access_indicator is None
    window.statusBar()
    window.setStatusBar(QStatusBar())
    assert window.findChildren(RemoteAccessIndicator) == []


def test_menu_opens_popup(app):
    window = main_window(app)
    window.remote_access_act.trigger()
    assert window.remote_access_popup.isVisible()
    window.remote_access_popup.close()


def test_indicator_in_own_status_bar(app):
    window = main_window(app)
    statusbar = QStatusBar()
    window.setStatusBar(None)
    window.setStatusBar(statusbar)
    assert window.remote_access_indicator.parent() is statusbar


def test_indicator_in_default_status_bar_only_once(app):
    window = main_window(app)
    statusbar = window.statusBar()
    indicator = window.remote_access_indicator
    assert window.statusBar() is statusbar
    assert window.remote_access_indicator is indicator
    assert indicator.parent() is statusbar


def test_show_at_position(popup):
    popup.show_at(QPoint(500, 500))
    assert popup.isVisible()
    popup.close()
