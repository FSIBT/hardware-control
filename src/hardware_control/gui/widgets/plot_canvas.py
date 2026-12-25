"""What draws a plot: this is the same for matplotlib and pyqtgraph."""

from abc import abstractmethod
from dataclasses import dataclass
import datetime
from zoneinfo import ZoneInfo

import numpy as np
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QWidget

DAY = 86400
ALARM_COLOR = "red"
# in pixels, with less one cannot see anything
MIN_HEIGHT = 200
Range = tuple[float, float]


@dataclass
class Line:
    """A line of the plot. NaN is a gap."""

    key: str
    label: str
    axis: int
    color: str
    times: np.ndarray
    values: np.ndarray
    markers: bool = False


@dataclass(frozen=True)
class Threshold:
    """A horizontal line, e.g. the limit of an alarm."""

    axis: int
    value: float
    color: str


def format_time(time: float, time_range: float, zone: datetime.tzinfo | None) -> str:
    """Return a label for the time axis, with the date if the plot shows some days."""
    try:
        moment = datetime.datetime.fromtimestamp(time, zone)
    except (OverflowError, ValueError, OSError):
        return ""
    if time_range > 300 * DAY:
        return moment.strftime("%Y-%m-%d")
    if time_range > DAY:
        return moment.strftime("%m-%d %H:%M")
    if time_range < 5:
        return moment.strftime("%H:%M:%S.%f")[:-4]
    return moment.strftime("%H:%M:%S")


class PlotCanvas(QObject):
    """Draws the lines of a plot in ``self.widget``."""

    x_changed = pyqtSignal()
    """The user changed which times are shown."""

    y_changed = pyqtSignal()
    """The user changed which values are shown."""

    reset = pyqtSignal()
    """The user wants to see everything again."""

    widget: QWidget
    toolbar: QWidget | None = None

    def __init__(self, time_zone: str | None) -> None:
        super().__init__()
        self.zone = None if time_zone is None else ZoneInfo(time_zone)

    @abstractmethod
    def draw(
        self,
        lines: list[Line],
        thresholds: list[Threshold],
        spans: list[Range],
        labels: tuple[str, str],
        x: Range | None,
        y: tuple[Range | None, Range | None],
    ) -> None:
        """Show these lines instead of the ones from before.

        Parameters
        ----------
        spans
            Start and end of the times to highlight
        labels
            For the axis on the left and on the right
        x
            The first and the last time to show, or None to keep what is shown now
        y
            The smallest and the largest value for the axis on the left and on the right
        """

    @abstractmethod
    def x_range(self) -> Range:
        """Return the times at the left and right side."""


def data_range(columns: list[np.ndarray]) -> Range | None:
    """Return the smallest and largest value, or None if there are only gaps."""
    columns = [c[np.isfinite(c)] for c in columns]
    columns = [c for c in columns if len(c)]
    if not columns:
        return None
    return float(min(c.min() for c in columns)), float(max(c.max() for c in columns))
