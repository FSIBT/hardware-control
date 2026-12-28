"""
.. image:: /images/widgets/qtconsole.png
"""

import builtins
import os
import sys

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QGuiApplication

# The debugger of ipykernel (debugpy) otherwise prints a warning about frozen modules
# when it is imported; it cannot be used in this tab anyway.
os.environ.setdefault("PYDEVD_DISABLE_FILE_VALIDATION", "1")
from qtconsole.inprocess import QtInProcessKernelManager
from qtconsole.rich_jupyter_widget import RichJupyterWidget

from ...base.App import App
from .interactive import DataAccess, InstrumentAccess, InteractiveTools, is_usable


def _waits_for_activation() -> bool:
    """Whether the program can still become the active one but is not yet.

    Without a screen (offscreen in tests) a program never becomes active.
    """
    app = QGuiApplication.instance()
    return (
        app is not None
        and app.platformName() not in ("offscreen", "minimal")
        and app.applicationState() != Qt.ApplicationState.ApplicationActive
    )


class Qtconsole(RichJupyterWidget):
    """An interactive Python tab with short names for instruments and data.

    Each instrument can be used by its name, for example ``psu.CH1_V_SET = 5``.
    ``help_hc()`` shows everything that is there.

    The code runs in the same thread as the windows: while a long calculation runs, the
    program does not react. Use ``wait(seconds)`` and not ``time.sleep``.

    Parameters
    ----------
    app
        The App, or None to only look at data
    data
        The datasets for ``data`` and ``plot``, by default the ones of the App
    """

    def __init__(self, app=None, *args, data: DataAccess | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.kernel_manager = QtInProcessKernelManager()
        self.kernel_manager.start_kernel()
        self.kernel = self.kernel_manager.kernel
        self.kernel.gui = "qt"

        self.tools = InteractiveTools(
            app if isinstance(app, App) else None, data, show=self.show_problem
        )
        self.banner = (
            f"Python {sys.version.split()[0]}. help_hc() shows this again.\n\n"
            f"{self.tools.help_text()}\n\n"
        )

        # The shell is the same one for all consoles of a program
        shell = self.kernel.shell
        shell.enable_tip = False
        shell.banner1 = shell.banner2 = ""
        for name, value in list(shell.user_ns.items()):
            if isinstance(value, InstrumentAccess):
                del shell.user_ns[name]
        # not interactive: %whos only shows the variables of the user
        self._own_names = {"np": np, "app": app, **self.tools.names()}
        shell.push(self._own_names, interactive=False)
        self.update_names()

        # Ctrl+C
        self.custom_interrupt = True
        self.custom_interrupt_requested.connect(self._interrupt)

        # On macOS a program that is being activated can lose the activation when
        # the console talks to its kernel, which runs in the same thread: the window
        # then takes no clicks and cannot be closed. So it starts once it is active.
        self.kernel_client = self.kernel_manager.client()
        if _waits_for_activation():
            QGuiApplication.instance().applicationStateChanged.connect(
                self._start_when_active
            )
        else:
            self.kernel_client.start_channels()
        self.destroyed.connect(self.tools.close)

    def _start_when_active(self, state: Qt.ApplicationState) -> None:
        """Connect to the kernel once the program has become active."""
        if state != Qt.ApplicationState.ApplicationActive:
            return
        QGuiApplication.instance().applicationStateChanged.disconnect(
            self._start_when_active
        )
        self.kernel_client.start_channels()

    def update_names(self) -> None:
        """Offer all instruments by name, also those that were added later.

        A variable of the user is never replaced.
        """
        if self.tools.instruments is None:
            return
        names = self.kernel.shell.user_ns
        new = {
            name: self.tools.instruments[name]
            for name in self.tools.instruments
            if is_usable(name) and name not in names and not hasattr(builtins, name)
        }
        if new:
            self.kernel.shell.push(new, interactive=False)

    def showEvent(self, event) -> None:
        self.update_names()
        super().showEvent(event)

    def show_problem(self, text: str) -> None:
        """Print a text in red, above the line in which the user types."""
        self.append_stream(f"\x1b[31m{text}\x1b[0m\n")

    def _interrupt(self) -> None:
        if not self.tools.interrupt():
            self.show_problem("Only wait() can be interrupted")
