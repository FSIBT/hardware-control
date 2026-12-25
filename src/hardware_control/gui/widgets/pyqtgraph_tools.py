"""What all widgets that use pyqtgraph need."""

from typing import Any

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QWidget

_existing: dict[int, tuple] = {}


def keep_until_deleted(widget: QWidget, *parts: Any) -> None:
    """Keep a pyqtgraph widget and its parts until Qt has deleted the widget.

    Python would otherwise delete the parts in any order once nobody uses them anymore,
    and the program crashes if Qt still needs one of them.
    """
    key = id(widget)
    _existing[key] = (widget, *parts)

    def deleted() -> None:
        # Qt deletes the parts only after this signal
        QTimer.singleShot(0, lambda: _existing.pop(key, None))

    widget.destroyed.connect(deleted)
