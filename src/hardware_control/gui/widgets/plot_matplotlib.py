"""Draw plots with matplotlib."""

import datetime

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
import matplotlib.dates as mdates
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator
import numpy as np
from PyQt6.QtWidgets import QSizePolicy

from .plot_canvas import ALARM_COLOR, DAY, MIN_HEIGHT, PlotCanvas, format_time


class NavigationToolbar(NavigationToolbar2QT):
    """The toolbar of matplotlib. "Home" shows all data again, also the new one."""

    def __init__(self, canvas, parent, on_home) -> None:
        self.on_home = on_home
        super().__init__(canvas, parent)

    def home(self, *args) -> None:
        super().home(*args)
        self.on_home()


class MatplotlibCanvas(PlotCanvas):
    """Draws the lines of a plot with matplotlib."""

    def __init__(self, time_zone, width, height, dpi, small: bool = False) -> None:
        super().__init__(time_zone)
        self.fmt = "-" if small else "o-"
        self.linewidth = 0.25 if small else 1
        self.small = small
        self.fig = Figure(figsize=(width / dpi, height / dpi), dpi=dpi)
        self.widget = FigureCanvas(self.fig)
        if small:
            self.axes = self.fig.add_axes((0, 0, 1, 1))
        else:
            self.axes = self.fig.add_subplot()
        self.axes_2 = self.axes.twinx()
        self.lines: dict = {}
        self._alarms: list = []
        self._labels: list[str] = []
        self._drawing = False

        # matplotlib counts in days since 1970, unless its settings were changed
        self._first_day = mdates.date2num(np.datetime64("1970-01-01"))
        if small:
            self.axes.axis("off")
            self.axes_2.axis("off")
            self.widget.setMaximumSize(width, height)
        else:
            self._create_axes()
            self.widget.setMinimumHeight(MIN_HEIGHT)
            self.widget.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
            )
            self.toolbar = NavigationToolbar(self.widget, None, self.reset.emit)
            self.toolbar.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )
        self.axes.callbacks.connect("xlim_changed", lambda _: self._moved("x"))
        for axes in (self.axes, self.axes_2):
            axes.callbacks.connect("ylim_changed", lambda _: self._moved("y"))

    def _create_axes(self) -> None:
        zone = self.zone or datetime.datetime.now().astimezone().tzinfo
        # with more minticks it finds no good distance for 4 to 5 days
        locator = mdates.AutoDateLocator(tz=zone, minticks=3, maxticks=9)
        self.axes.xaxis.set_major_locator(locator)
        self.axes.xaxis.set_major_formatter(FuncFormatter(self._format))
        self.axes.fmt_xdata = lambda x: format_time(
            self._seconds(x), DAY * 2, self.zone
        )
        self.axes.set_xlabel("Time")
        self.axes.yaxis.set_major_locator(MaxNLocator(nbins=6))
        self.axes_2.yaxis.set_major_locator(MaxNLocator(nbins=6))
        self.axes.grid(True)
        self.axes_2.yaxis.set_visible(False)
        self.fig.autofmt_xdate()
        self._margins: dict[str, float] = {}
        self._set_margins()
        self.widget.mpl_connect("resize_event", lambda _: self._set_margins())

    def _set_margins(self) -> None:
        """Leave enough space for the labels, also in a small plot."""
        old = {name: getattr(self.fig.subplotpars, name) for name in self._margins}
        if old != self._margins:  # changed by the user
            return
        width, height = self.fig.get_size_inches()
        self._margins = {
            "left": min(0.4, 0.75 / width),
            "right": max(0.6, 1 - 0.7 / width),
            "bottom": min(0.4, 0.9 / height),
            "top": max(0.6, 1 - 0.15 / height),
        }
        self.fig.subplots_adjust(**self._margins)

    def _format(self, x: float, _position=None) -> str:
        start, end = self.x_range()
        return format_time(self._seconds(x), end - start, self.zone)

    def _days(self, seconds):
        return self._first_day + np.asarray(seconds) / DAY

    def _seconds(self, days: float) -> float:
        return float((days - self._first_day) * DAY)

    def x_range(self) -> tuple[float, float]:
        left, right = self.axes.get_xlim()
        return self._seconds(left), self._seconds(right)

    def _moved(self, direction: str) -> None:
        if not self._drawing:
            (self.x_changed if direction == "x" else self.y_changed).emit()

    def draw(self, lines, thresholds, spans, labels, x, y):
        self._drawing = True
        try:
            self._update_lines(lines)
            self._update_alarms(thresholds, spans)
            self._update_limits(x, y)
            if not self.small:
                self._update_labels(lines, labels)
        finally:
            self._drawing = False
        self.widget.draw_idle()

    def _update_lines(self, lines) -> None:
        for key in set(self.lines) - {(line.key, line.axis) for line in lines}:
            self.lines.pop(key).remove()
        for line in lines:
            axes = self.axes if line.axis == 1 else self.axes_2
            artist = self.lines.get((line.key, line.axis))
            if artist is None:
                (artist,) = axes.plot([], [], self.fmt, markersize=4)
                self._marker = artist.get_marker()
                self.lines[line.key, line.axis] = artist
            artist.set_data(self._days(line.times), line.values)
            artist.set_color(line.color)
            artist.set_label(line.label)
            artist.set_linewidth(self.linewidth)
            if "-" in self.fmt:
                artist.set_marker(self._marker if line.markers else "None")

    def _update_alarms(self, thresholds, spans) -> None:
        for artist in self._alarms:
            artist.remove()
        self._alarms = []
        for threshold in thresholds:
            axes = self.axes if threshold.axis == 1 else self.axes_2
            self._alarms.append(
                axes.axhline(
                    threshold.value, color=threshold.color, linestyle="--", linewidth=1
                )
            )
        for start, end in spans:
            self._alarms.append(
                self.axes.axvspan(
                    self._days(start),
                    self._days(end),
                    color=ALARM_COLOR,
                    alpha=0.12,
                    linewidth=0,
                )
            )

    def _update_limits(self, x, y) -> None:
        """Show these ranges. Lines for alarms, or of the user, do not count."""
        for axes, values in zip((self.axes, self.axes_2), y, strict=True):
            if values is not None:
                points = np.column_stack([[0, 1], values])
                axes.dataLim.update_from_data_xy(points, ignore=True)
                axes.set_autoscaley_on(True)
                # adds a margin, also on a logarithmic scale
                axes.autoscale_view(scalex=False)
        if x is not None:
            left, right = self._days(x)
            margin = max(0.03 * (right - left), 0.5 / DAY)
            self.axes.set_xlim(left - margin, right + margin)

    def _update_labels(self, lines, labels) -> None:
        self.axes.set_ylabel(labels[0])
        self.axes_2.set_ylabel(labels[1], rotation=270, labelpad=15)
        self.axes_2.yaxis.set_visible(any(line.axis == 2 for line in lines))
        names = [(line.key, line.label, line.color) for line in lines]
        if names != self._labels:
            self._labels = names
            if legend := self.axes_2.get_legend():
                legend.remove()
            if lines:
                # the second axis is drawn last, so that no line covers the legend
                self.axes_2.legend(
                    handles=list(self.lines.values()), loc="upper left", draggable=True
                )
