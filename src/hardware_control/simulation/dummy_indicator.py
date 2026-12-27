"""Shows "Dummy" and the active faults in the status bar, in dummy mode."""

from __future__ import annotations

from typing import Any

from ..base.status_button import StatusButton
from .app_simulation import _describe_row

HINT = (
    "Click for the faults; or sim in the Python tab, e.g. "
    'sim["supply"].offline(), or app.simulation'
)


class DummyIndicator(StatusButton):
    """ "Dummy" with the number of active faults; a click opens the fault tab."""

    def __init__(self, app: Any, parent: Any = None) -> None:
        super().__init__("Dummy", interval=1, parent=parent)
        self.app = app
        self.simulation_window = None
        # guarded: a broken simulator must not stop the program
        self._refresh()

    def refresh(self) -> None:
        """Show the number of active faults."""
        rows = self.app.simulation.active()
        before = self.details
        if not rows:
            self.set_state("ok", "Dummy", f"No active faults.\n{HINT}")
        else:
            count = len(rows)
            text = f"Dummy: {count} fault{'s' if count > 1 else ''}"
            lines = [_describe_row(row) for row in rows]
            self.set_state("warning", text, "\n".join([*lines, HINT]))
        # only on a change, so that text selected in the popup stays selected
        if self.details != before:
            self.update_popup()

    def open_popup(self) -> None:
        """Open the fault tab as a window, or raise it if it is open."""
        if self.simulation_window is None:
            # here, so that hardware_control.simulation needs no QtWidgets
            from PyQt6.QtCore import Qt

            from ..gui.widgets.simulation import SimulationWidget

            window = SimulationWidget(self.app, parent=self)
            window.setWindowFlag(Qt.WindowType.Window)
            window.setWindowTitle("Simulation")
            window.resize(800, 500)
            self.simulation_window = window
        self.simulation_window.show()
        self.simulation_window.raise_()
        self.simulation_window.activateWindow()
