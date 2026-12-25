"""A small button for the status bar that shows how something is doing."""

import logging
import time

from PyQt6.QtCore import QPoint, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QGridLayout,
    QLabel,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

logger = logging.getLogger(__name__)

STATE_COLORS = {
    "ok": "#2e9e44",
    "warning": "#f57c00",
    "error": "#d32f2f",
    "off": "#9e9e9e",
}


def make_dot(state: str, size: int = 10) -> QPixmap:
    """Return a picture of a dot in the color of a state."""
    scale = 4  # also sharp on a screen with a high resolution
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(STATE_COLORS[state]))
    painter.drawEllipse(pixmap.rect().adjusted(1, 1, -1, -1))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def make_table(rows: list[tuple]) -> QWidget:
    """Return a widget with one line for each row, e.g. for a popup.

    The first item of a row is a state, for the dot. The others are texts or widgets.
    """
    widget = QWidget()
    grid = QGridLayout(widget)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(12)
    for number, (state, *items) in enumerate(rows):
        dot = QLabel()
        dot.setPixmap(make_dot(state))
        grid.addWidget(dot, number, 0)
        for column, item in enumerate(items, 1):
            if not isinstance(item, QWidget):
                text, item = str(item), QLabel()
                # names and errors can contain any text
                item.setTextFormat(Qt.TextFormat.PlainText)
                item.setText(text)
            grid.addWidget(item, number, column)
    return widget


class StatusPopup(QFrame):
    """The window that opens with a click on a :class:`StatusButton`."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.closed_at = float("-inf")
        self.content: QWidget | None = None
        QVBoxLayout(self)

    def set_content(self, content: QWidget) -> None:
        """Replace what is shown."""
        if self.content is not None:
            self.layout().removeWidget(self.content)
            self.content.hide()
            # later, since a click on a button in it can be the reason for this
            self.content.deleteLater()
        self.content = content
        self.layout().addWidget(content)
        self.adjustSize()

    def show_above(self, widget: QWidget) -> None:
        """Show the popup above a widget, or below if there is no space."""
        self.adjustSize()
        corner = widget.mapToGlobal(QPoint(0, 0))
        x, y = corner.x(), corner.y() - self.height()
        screen = widget.screen()
        if screen is not None:
            area = screen.availableGeometry()
            x = max(area.left(), min(x, area.right() - self.width()))
            if y < area.top():
                y = corner.y() + widget.height()
        self.move(x, y)
        self.show()

    def hideEvent(self, event) -> None:
        """Called by Qt."""
        self.closed_at = time.monotonic()
        super().hideEvent(event)


class StatusButton(QToolButton):
    """A colored dot and a short text for the status bar. A click shows more.

    Add it with ``window.add_to_status_bar(button)``, and change it with
    :meth:`set_state`::

        pump = StatusButton("Pump")
        window.add_to_status_bar(pump)
        app.on_change(
            "pump",
            "ON",
            lambda on: pump.set_state(
                "ok" if on else "off", "Pump on" if on else "Pump off"
            ),
        )

    For a class of your own, define :meth:`refresh`, which is called regularly, and
    :meth:`make_content` for what is shown after a click.

    Parameters
    ----------
    text
        The text next to the dot
    interval
        Seconds between two calls of :meth:`refresh`, 0 to never call it
    """

    def __init__(self, text: str = "", interval: float = 0, parent=None) -> None:
        super().__init__(parent)
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setIconSize(QSize(10, 10))
        self.state = None
        self._failed = False
        self.popup = StatusPopup(self)
        self.set_state("off", text)
        self.clicked.connect(self.open_popup)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
        if interval > 0:
            self.timer.start(int(interval * 1000))
            # after the class is complete
            QTimer.singleShot(0, self._refresh)

    def set_state(self, state: str, text: str, tooltip: str = "") -> None:
        """Show a state.

        Parameters
        ----------
        state
            "ok" (green), "warning" (orange), "error" (red), or "off" (grey)
        text
            A short text
        tooltip
            More details

        Raises
        ------
        ValueError
            If the state does not exist
        """
        if state not in STATE_COLORS:
            raise ValueError(
                f"unknown state '{state}', use one of {', '.join(STATE_COLORS)}"
            )
        if state != self.state:
            self.state = state
            self.setIcon(QIcon(make_dot(state)))
        if text != self.text():
            self.setText(text)
        self.details = tooltip
        # a narrow window cuts off the text
        self.setToolTip(tooltip or text)

    def refresh(self) -> None:
        """Update the state and, if needed, the popup. For a class of your own."""

    def _refresh(self) -> None:
        try:
            self.refresh()
        except Exception:
            # only once, and not every second
            if not self._failed:
                logger.exception(f"Error in the status bar, '{self.text()}'")
            self._failed = True
        else:
            self._failed = False

    def make_content(self) -> QWidget | None:
        """Return a new widget for the popup, or None for no popup.

        By default, it shows the tooltip of :meth:`set_state`.
        """
        if not self.details:
            return None
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(self.details)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def update_popup(self) -> None:
        """Show the present state in the popup if it is open."""
        if self.popup.isVisible():
            content = self.make_content()
            if content is None:
                self.popup.close()
            else:
                self.popup.set_content(content)

    def open_popup(self) -> None:
        """Open the popup above this button."""
        # this click has just closed it
        if time.monotonic() - self.popup.closed_at < 0.2:
            return
        content = self.make_content()
        if content is not None:
            self.popup.set_content(content)
            self.popup.show_above(self)
