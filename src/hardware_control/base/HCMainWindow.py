"""The main window of a program, with menus for data, settings, and remote access."""

import sys
import logging
import signal
from sys import platform
from typing import Any

from PyQt6.QtWidgets import (
    QMainWindow,
    QFileDialog,
)
from PyQt6.QtGui import QAction, QCursor

from .App import App
from .remote_access_gui import RemoteAccessIndicator, RemoteAccessPopup
from .restore_gui import RestoreMenu
from .save_dialog import save_datasets

logger = logging.getLogger(__name__)


class HCMainWindow(QMainWindow):
    """The main window of a program. It also creates the :class:`~.App.App`.

    A program is usually a class based on this one, which adds instruments and
    widgets::

        import hardware_control as hc
        from hardware_control.gui.widgets import AlarmButton


        class MyExperiment(hc.HCMainWindow):
            def __init__(self):
                super().__init__(dummy=True)
                self.setWindowTitle("My experiment")
                self.app.add_instrument(
                    hc.instruments.Keysight_36300("supply", "192.168.0.3:5025")
                )
                self.setCentralWidget(
                    hc.gui.KeysightPowerSupply(
                        self.app, "supply", [1, 2], ["red", "blue"]
                    )
                )
                self.add_to_status_bar(AlarmButton(self.app))
                self.show()


        window = MyExperiment()
        window.app.exec()

    .. image:: /images/widgets/main_window.png
       :width: 700
       :alt: This program, with its menus and the status bar

    It is a normal `QMainWindow <https://doc.qt.io/qt-6/qmainwindow.html>`_ with these
    additions:

    .. list-table::
       :widths: 30 70

       * - Menu *File*
         - Save the settings of all instruments (Ctrl+Shift+S), save the data
           (Ctrl+S), and close the program (Ctrl+W)
       * - Menu *Settings*
         - Restore settings after a crash, see :doc:`/after_a_crash`
       * - Menu *Remote Access*
         - What ``hc-query`` and AI assistants are allowed to do, see
           :doc:`/remote_access`
       * - Status bar
         - Shows the remote access mode at the left, in dummy mode "Dummy" with the
           active faults of the simulation, and small widgets of your own, see
           :meth:`add_to_status_bar`
       * - Ctrl+C in the terminal
         - Closes the program

    To add a menu of your own, use ``self.bar.addMenu("Name")``.

    Parameters
    ----------
    app
       An existing App. By default, the window creates one
    dummy
       Simulate all instruments, only used without ``app``
    remote_access_indicator
       Show the remote access mode at the left of the status bar. See also
       :meth:`remove_remote_access_indicator`
    """

    def __init__(
        self,
        app: App | None = None,
        dummy: bool = False,
        remote_access_indicator: bool = True,
    ):
        if app is None:
            app = App(dummy=dummy)
        self.app = app

        super().__init__()

        self.remote_access_indicator = None
        self._show_remote_access = remote_access_indicator
        # "Dummy" and the active faults, only in dummy mode
        self.dummy_indicator = None
        self.remote_access_popup = RemoteAccessPopup(self.app, self)

        # Make the main window object into an app class variable
        # This allows access to the main window through the app object
        self.app.main_window = self

        self.add_menu()
        # always, so that the remote access mode can be seen
        self.statusBar()

        self.app.aboutToQuit.connect(self.close)
        signal.signal(signal.SIGINT, self.ctrl_c)

    def ctrl_c(self, signum: int, frame: Any) -> None:
        """Close the app via Ctrl-C."""
        self.close()
        sys.exit(0)

    def close(self) -> None:
        """Close the app."""
        self.app.close()

    def setStatusBar(self, statusbar) -> None:
        """Set the status bar and show the remote access mode in it."""
        # those on another status bar are deleted with it; check before it is
        for name in ("remote_access_indicator", "dummy_indicator"):
            indicator = getattr(self, name)
            if indicator is not None and indicator.parent() is not statusbar:
                setattr(self, name, None)
        super().setStatusBar(statusbar)
        if statusbar is not None:
            self._add_remote_access_indicator(statusbar)
            self._add_dummy_indicator(statusbar)

    def statusBar(self):
        """Return the status bar, which shows the remote access mode."""
        statusbar = super().statusBar()
        self._add_remote_access_indicator(statusbar)
        self._add_dummy_indicator(statusbar)
        return statusbar

    def add_to_status_bar(self, widget) -> None:
        """Add a small widget to the right side of the status bar.

        See :mod:`~hardware_control.gui.widgets.status_bar` for the ones that exist, and
        :class:`~hardware_control.base.status_button.StatusButton` for your own.
        """
        self.statusBar().addPermanentWidget(widget)

    def _add_remote_access_indicator(self, statusbar) -> None:
        """Add the indicator at the left of the status bar, once."""
        if not self._show_remote_access:
            return
        indicator = self.remote_access_indicator
        if indicator is not None and indicator.parent() is statusbar:
            return
        self.remote_access_indicator = RemoteAccessIndicator(self.app, statusbar)
        # a message of statusBar().showMessage() covers it while it is shown
        statusbar.insertWidget(0, self.remote_access_indicator)

    def _add_dummy_indicator(self, statusbar) -> None:
        """In dummy mode, add "Dummy" right of the remote access mode, once."""
        if self.app.dummy is not True:
            return
        indicator = self.dummy_indicator
        if indicator is not None and indicator.parent() is statusbar:
            return
        from ..simulation.dummy_indicator import DummyIndicator

        self.dummy_indicator = DummyIndicator(self.app, statusbar)
        statusbar.insertWidget(
            1 if self.remote_access_indicator is not None else 0, self.dummy_indicator
        )

    def remove_remote_access_indicator(self) -> None:
        """Do not show the remote access mode in the status bar."""
        self._show_remote_access = False
        indicator = self.remote_access_indicator
        self.remote_access_indicator = None
        if indicator is not None:
            if indicator.parent() is not None:
                indicator.parent().removeWidget(indicator)
            indicator.setParent(None)
            indicator.deleteLater()

    def show_remote_access(self) -> None:
        """Open the popup to change the remote access settings."""
        self.remote_access_popup.show_at(QCursor.pos())

    def add_menu(self) -> None:
        """Add a File menu with an option to exit and save all datasets."""

        # self.menuBar() is a function in QMainWindow
        self.bar = self.menuBar()

        # File menu
        self.file_menu = self.bar.addMenu("File")
        self.file_menu.triggered[QAction].connect(self._process_file_menu)

        self.save_state_act = QAction("Save Instrument States", self)
        self.save_state_act.setShortcut("Ctrl+Shift+S")
        self.file_menu.addAction(self.save_state_act)

        self.save_data_act = QAction("Save Data", self)
        self.save_data_act.setShortcut("Ctrl+S")
        self.file_menu.addAction(self.save_data_act)

        self.file_menu.addSeparator()

        if platform in ["linux", "linux2", "darwin"]:
            self.close_act = QAction("Close Window", self)
            self.close_act.setShortcut("Ctrl+W")
        elif platform == "win32":
            self.close_act = QAction("Exit", self)
            self.close_act.setShortcut("Ctrl+Q")
        self.file_menu.addAction(self.close_act)

        # Settings menu
        self.settings_menu = self.bar.addMenu("Settings")
        self.restore_menu = RestoreMenu(self.app, self)
        self.settings_menu.addMenu(self.restore_menu)

        # Remote access menu
        self.remote_menu = self.bar.addMenu("Remote Access")
        self.remote_access_act = QAction("Settings...", self)
        self.remote_access_act.triggered.connect(self.show_remote_access)
        self.remote_menu.addAction(self.remote_access_act)

    def _process_file_menu(self, q: QAction) -> None:
        if q.text() == "Save Instrument States":
            filename = ""

            # Use file dialog to get save location
            dlg = QFileDialog()
            name_tuple = dlg.getSaveFileName()
            filename = name_tuple[0]
            if not filename:  # If cancel button was hit, name will be null
                return

            self.app.save_settings(filename)

        elif q.text() == "Save Data":
            self.save_all()

        elif q.text() == "Exit" or q.text() == "Close Window":
            self.close()
            sys.exit(0)
        else:
            logger.error("function not supported")

    def save_all(self) -> None:
        """Ask for a filename and save each dataset to a file."""
        save_datasets(self, list(self.app.data_sets.values()))
