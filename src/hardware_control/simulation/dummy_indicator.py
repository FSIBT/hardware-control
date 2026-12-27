"""Shows "Dummy" and the active faults in the status bar, in dummy mode."""

from __future__ import annotations

from typing import Any

from ..base.status_button import StatusButton
from .app_simulation import _describe_row

HINT = 'Faults: sim in the Python tab, e.g. sim["supply"].offline(), or app.simulation'


class DummyIndicator(StatusButton):
    """ "Dummy" with the number of active faults; a click shows them."""

    def __init__(self, app: Any, parent: Any = None) -> None:
        super().__init__("Dummy", interval=1, parent=parent)
        self.app = app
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
