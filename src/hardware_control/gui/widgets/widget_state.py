"""Show on a widget that its instrument is offline, that a value was not set, or an alarm."""

from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPainter, QPen

from ...base.parameter import to_number

ERROR_COLOR = "#d32f2f"
ALARM_COLOR = "#f57c00"

# units where, e.g., a "m" in front makes sense
PREFIX_UNITS = frozenset(
    {
        *("A", "V", "W", "Hz", "Ohm", "Ω", "s", "m", "g", "eV", "J", "N"),
        *("Pa", "Torr", "bar", "F", "H", "T", "K", "V/s"),
    }
)


def convert_prefix(value: Any, decimals: int = 3) -> list[str]:
    """Handle units prefix conversions."""
    try:
        if isinstance(value, bool):
            return [str(value), ""]
        value = float(value)
    except (TypeError, ValueError):
        return [str(value), ""]
    if value == 0:
        return ["0.0", ""]
    if abs(value) < 1e-9:
        return [f"{round(value * 1e12, decimals)}", "p"]
    if abs(value) < 1e-6:
        return [f"{round(value * 1e9, decimals)}", "n"]
    if abs(value) < 1e-3:
        return [f"{round(value * 1e6, decimals)}", "µ"]
    if abs(value) < 1:
        return [f"{round(value * 1e3, decimals)}", "m"]
    if abs(value) < 1e3:
        return [f"{round(value, decimals)}", ""]
    if abs(value) < 1e6:
        return [f"{round(value * 1e-3, decimals)}", "k"]
    if abs(value) < 1e9:
        return [f"{round(value * 1e-6, decimals)}", "M"]
    if abs(value) < 1e12:
        return [f"{round(value * 1e-9, decimals)}", "G"]
    return [f"{value}", ""]


def format_value(value: Any, unit: str = "", use_prefix: bool | None = None) -> str:
    """Return the text for a value of any type.

    Parameters
    ----------
    value
        The value
    unit
        The unit, or an empty text
    use_prefix
        Use, e.g., "mV" for small values. With None, this is only done for units where
        it makes sense, e.g. not for "°C" and "kV".

    >>> format_value(0.02, "V")
    '20.0 mV'
    >>> format_value(21.5, "°C")
    '21.5 °C'
    """
    if getattr(value, "ndim", 0) > 0:
        size = " x ".join(str(n) for n in value.shape)
        return f"{size} values"
    if not unit:
        return str(value)
    if use_prefix or (use_prefix is None and unit in PREFIX_UNITS):
        text, prefix = convert_prefix(value)
        return f"{text} {prefix}{unit}"
    try:
        digits = 6 if use_prefix is None else 3
        return f"{float(to_number(value)):.{digits}g} {unit}"
    except ValueError:
        return f"{value} {unit}"


class BorderMixin:
    """A coloured border around a widget.

    This is painted on top, since a style sheet with a border would also change how
    the rest of the widget looks.
    """

    _border = None

    def set_border(self, color: str | None) -> None:
        """Show a border with this color, or none."""
        if color != self._border:
            self._border = color
            self.update()

    def paintEvent(self, event) -> None:
        """Called by Qt."""
        super().paintEvent(event)
        if self._border is not None:
            painter = QPainter(self)
            painter.setPen(
                QPen(QColor(self._border), 2, join=Qt.PenJoinStyle.MiterJoin)
            )
            painter.drawRect(self.rect().adjusted(1, 1, -1, -1))
            painter.end()
