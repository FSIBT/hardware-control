"""
.. image:: /images/widgets/plot.png
   :width: 800
   :class: hc-shot
"""

from collections.abc import Hashable
import logging
import math
import threading
import time

import numpy as np
from PyQt6.QtCore import QTimer, pyqtSignal
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...base.plot_source import Channel, DatasetSource, PlotSource
from ...base.reduce import MAX_POINTS, Series
from .plot_canvas import Line, PlotCanvas, Range, Threshold, data_range

logger = logging.getLogger(__name__)

# more points than this would only be a thick line
MAX_MARKERS = 500
# show at most this many times in alarm
MAX_SPANS = 200
COLORS = (
    "#0000ff",  # blue
    "#008000",  # green
    "#ff0000",  # red
    "#00bfbf",  # cyan
    "#bf00bf",  # magenta
    "#bfbf00",  # yellow
    "#000000",  # black
    "#800080",  # purple
    "#ffa500",  # orange
    "#00ff7f",  # spring green
    "#708090",  # slate gray
    "#800000",  # maroon
)
BACKENDS = ("matplotlib", "pyqtgraph")
TIME_RANGES: dict[str, float | None] = {
    "since start": None,
    "10 minutes": 600,
    "1 hour": 3600,
    "8 hours": 8 * 3600,
    "1 day": 86400,
    "7 days": 7 * 86400,
    "all": math.inf,
}


class PlotBase(QWidget):
    """Base class for plotting widgets to display measured data.

    A plot only shows as many points as there are pixels, but always the smallest and
    the largest value of each short time. After zooming in, the data is read again, up to
    every single value. It is read in a thread, so that the program can go on.

    Parameters
    ----------
    app
        The App, or None if there is a ``source``
    name
        The name of the plot
    active_update
        Show new data. If False, this only happens with :meth:`update`.
    time_zone
        A name such as "Europe/Berlin". By default the one of the computer.
    backend
        "matplotlib", or "pyqtgraph", which is faster. With pyqtgraph there is no
        ``fig`` and ``axes``, use ``plot.canvas.plot_item`` instead.
    max_redraws
        Draw at most this many times per second. Plots that take longer to draw are
        drawn less often, so that the program does not get slow.
    show_alarms
        Show the limits of alarms as lines, and the times in which one was active
    source
        Where the data is from. By default a dataset of the App, see
        :meth:`set_dataset`.
    """

    _data_ready = pyqtSignal(object, object, float)

    small = False

    def __init__(
        self,
        app,
        name: str = "",
        width: int = 500,
        height: int = 500,
        active_update: bool = True,
        time_zone: str | None = None,
        dpi: int = 100,
        backend: str = "matplotlib",
        max_redraws: float = 10,
        show_alarms: bool = True,
        source: PlotSource | None = None,
    ):
        super().__init__()

        self.app = app
        self.name = name
        self.active_update = active_update
        self.time_zone = time_zone
        self.dpi = dpi
        self.show_alarms = show_alarms
        self.max_points = MAX_POINTS

        # Plotting parameters
        self.normalize = False
        self.autoscale_X = True
        self.autoscale_Y = True
        # in seconds, None is since the start, and infinity is everything
        self.time_range: float | None = None
        # name of the dataset
        self.plot_set = None
        self.source = source
        self.unused_colors = list(COLORS)
        self.used_colors = []
        self.param_colors = {}

        # show data source yes/no within a dataset
        self.data_enabled = {}

        # Set up plotting
        self.backend = backend
        self.canvas = self._create_canvas(width, height)
        self.canvas.x_changed.connect(self._x_changed)
        # methods and not lambdas, which would keep a plot that nobody uses anymore
        self.canvas.y_changed.connect(self._y_changed)
        self.canvas.reset.connect(self._reset)
        self.plot = self.canvas.widget

        # the thread that gets the data
        self._data_ready.connect(self._show_data)
        self._busy = False
        self._refresh_needed = True
        self._shown_version: Hashable = None
        self._next_draw = 0.0
        self._last_error = ""
        self._data: dict[str, Series] = {}

        # looks for new data
        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self._check_for_data)
        self.set_max_redraws(max_redraws)
        if self.active_update:
            self.update_timer.start()

    def _create_canvas(self, width: int, height: int) -> PlotCanvas:
        # these packages take a while to import, so only the one that is needed
        if self.backend == "matplotlib":
            from .plot_matplotlib import MatplotlibCanvas

            return MatplotlibCanvas(
                self.time_zone, width, height, self.dpi, small=self.small
            )
        if self.backend == "pyqtgraph":
            from .plot_pyqtgraph import PyqtgraphCanvas

            return PyqtgraphCanvas(self.time_zone, width, height, small=self.small)
        raise ValueError(
            f"Unknown backend '{self.backend}', use one of {', '.join(BACKENDS)}"
        )

    def _of_matplotlib(self, name: str):
        if self.backend != "matplotlib":
            raise RuntimeError(
                f"'{name}' only exists with backend='matplotlib'. With pyqtgraph, use"
                " 'canvas.plot_item', which is a pyqtgraph.PlotItem."
            )
        return getattr(self.canvas, name)

    @property
    def fig(self):
        """The figure of matplotlib."""
        return self._of_matplotlib("fig")

    @property
    def axes(self):
        """The axes of matplotlib on the left. What you add there stays."""
        return self._of_matplotlib("axes")

    @property
    def axes_2(self):
        """The axes of matplotlib on the right."""
        return self._of_matplotlib("axes_2")

    @property
    def fmt(self) -> str:
        """The format of the lines for matplotlib, e.g. "o-"."""
        return self._of_matplotlib("fmt")

    @fmt.setter
    def fmt(self, value: str) -> None:
        self._of_matplotlib("fmt")
        self.canvas.fmt = value

    @property
    def linewidth(self) -> float:
        """The width of the lines."""
        return self.canvas.linewidth

    @linewidth.setter
    def linewidth(self, value: float) -> None:
        self.canvas.linewidth = value

    def set_max_redraws(self, max_redraws: float) -> None:
        """Draw at most this many times per second."""
        self.max_redraws = max_redraws
        self.update_timer.setInterval(max(1, round(1000 / max_redraws)))

    def set_dataset(self, dataset_name: str):
        """Specify which dataset the widget should display.

        Parameters
        ----------
        dataset_name : str
            Name of dataset to display
        """
        self.plot_set = dataset_name
        self.data_enabled = {}
        self._data = {}
        if self.app is None or dataset_name not in self.app.data_sets:
            logger.error(f"{dataset_name} dataset not in app.")
            self.source = None
            self.canvas.draw([], [], [], ("", ""), None, (None, None))
            return
        self.set_source(DatasetSource(self.app.data_sets[dataset_name]))

    def set_source(self, source: PlotSource) -> None:
        """Show other data, e.g. a :class:`~.plot_source.FileSource`."""
        self.source = source
        self.data_enabled = {channel.key: True for channel in source.channels()}
        self.set_autoscale(x=True, y=True)

    def set_time_range(self, seconds: float | None) -> None:
        """Show the last seconds, everything since the start (None), or ``math.inf``.

        This includes older data from the history, also from before the program was
        started.
        """
        self.time_range = seconds
        self.set_autoscale(x=True)

    def set_autoscale(self, x: bool | None = None, y: bool | None = None) -> None:
        """Show all data (True), or keep the part that is shown now (False)."""
        if x is not None:
            self.autoscale_X = x
        if y is not None:
            self.autoscale_Y = y
        self.refresh()

    def toggle_autoscale_X(self):
        """Toggle the autoscale function.

        The autoscale function will automatically adjust the x axes to fit the
        data. This function toggles the autoscale function on and off.
        """
        self.set_autoscale(x=not self.autoscale_X)

    def toggle_autoscale_Y(self):
        """Toggle the autoscale function.

        The autoscale function will automatically adjust the y axes to fit the
        data. This function toggles the autoscale function on and off.
        """
        self.set_autoscale(y=not self.autoscale_Y)

    def _y_changed(self) -> None:
        self.set_autoscale(y=False)

    def _reset(self) -> None:
        self.set_autoscale(x=True, y=True)

    def _x_changed(self) -> None:
        self.set_autoscale(x=False)

    def toggle_normalize(self):
        """Toggle the normalize function.

        The normalize function will automatically normalize the displayed data to
        have a maximum value of 1. This allows parameters of greatly different
        magnitudes to be viewed easily on the same chart. This function toggles
        the normalize function on and off.
        """
        self.normalize = not self.normalize
        self.refresh()

    def toggle_data(self, key):
        """Toggle the visibility of a data source."""
        if key not in self.data_enabled:
            logger.error(f"{key} not present in current dataset {self.plot_set}")
            return
        self.data_enabled[key] = not self.data_enabled[key]
        self.refresh()

    def select_all_data(self):
        """Select all data sources."""
        for key in self.data_enabled:
            self.data_enabled[key] = True
        self.refresh()

    # --- get the data ------------------------------------------------------------

    def refresh(self) -> None:
        """Draw the plot again soon, also if there is no new data."""
        self._refresh_needed = True

    def showEvent(self, event) -> None:
        """Draw what happened while the plot was not visible."""
        super().showEvent(event)
        if self.active_update:
            QTimer.singleShot(0, self._check_for_data)

    def _find_source(self) -> None:
        """Called if there is no source, or the dataset could be another one."""
        if self.app is None or self.plot_set not in self.app.data_sets:
            return
        dataset = self.app.data_sets[self.plot_set]
        if not isinstance(self.source, DatasetSource):
            if self.source is None:
                self.set_source(DatasetSource(dataset))
        elif self.source.dataset is not dataset:
            self.set_source(DatasetSource(dataset))

    def _version(self) -> Hashable:
        """Return something that changes if the plot has to be drawn again."""
        alarms = ()
        if self.show_alarms and self.app is not None:
            alarms = tuple(
                (a.alarm_id, a.threshold, len(a.times), a.is_met)
                for a in self.app.alarm_manager.alarms
            )
        return self.source.version(), tuple(self.source.channels()), alarms

    def _check_for_data(self) -> None:
        """Get new data in the thread, but not if nobody sees the plot."""
        now = time.monotonic()
        if self._busy or now < self._next_draw or not self.isVisible():
            return
        self._find_source()
        if self.source is None:
            return
        version = self._version()
        if version == self._shown_version and not self._refresh_needed:
            return
        self._shown_version = version
        self._refresh_needed = False
        self._busy = True
        source, job = self.source, self._request()

        def run() -> None:
            try:
                result = job()
            except Exception as e:
                result = e
            try:
                self._data_ready.emit(source, result, now)
            except RuntimeError:
                pass  # the plot was deleted

        threading.Thread(target=run, name="plot data", daemon=True).start()

    def _request(self):
        """Return the function that gets the points for what is shown."""
        for channel in self.source.channels():
            # parameters can be added to a dataset later
            self.data_enabled.setdefault(channel.key, True)
        keys = [c.key for c in self.source.channels() if self.data_enabled[c.key]]
        if self.autoscale_X:
            return self.source.request(
                keys, seconds=self.time_range, max_points=self.max_points
            )
        return self.source.request(
            keys, *self.canvas.x_range(), max_points=self.max_points
        )

    def _show_data(self, source: PlotSource, result, started: float) -> None:
        """Draw the points from the thread."""
        self._busy = False
        if source is not self.source:
            return
        if isinstance(result, Exception):
            # only once, and not several times per second
            if str(result) != self._last_error:
                logger.error(f"Plot {self.name}: cannot read the data: {result!r}")
            self._last_error = str(result)
            self._next_draw = time.monotonic() + 1
            return
        self._last_error = ""
        self._data = result
        self.draw()
        # leave most of the time for everything else
        now = time.monotonic()
        self._next_draw = max(
            started + 0.9 / self.max_redraws, now + 2 * (now - started)
        )

    def update(self):
        """Get the latest data and draw it now, also if the plot is not visible."""
        self._find_source()
        if self.source is None:
            return
        self._data = self._request()()
        self._shown_version = self._version()
        self._refresh_needed = False
        self.draw()

    # --- draw --------------------------------------------------------------------

    def draw(self) -> None:
        """Draw the points that were read last."""
        lines, factors = [], {}
        for channel in self.source.channels():
            series = self._data.get(channel.key)
            if series is None or not self.data_enabled.get(channel.key):
                continue
            if channel.axis not in (1, 2):
                self._warn(f"Plot axis {channel.axis} is invalid, it must be 1 or 2.")
                continue
            values = series.values
            if not np.any(np.isfinite(values)):
                continue
            factor = 1.0
            if self.normalize:
                factor = 1 / (np.nanmax(np.abs(values)) or 1.0)
                values = values * factor
            factors[channel.key] = factor
            markers = series.complete and len(series) <= MAX_MARKERS
            lines.append(
                Line(
                    channel.key,
                    channel.label,
                    channel.axis,
                    self._color(channel.key),
                    series.times,
                    values,
                    markers and not self.small,
                )
            )
        thresholds, spans = self._alarms(lines, factors)
        shown = {line.key for line in lines}
        channels = [c for c in self.source.channels() if c.key in shown]
        self.canvas.draw(
            lines,
            thresholds,
            spans,
            self._axis_labels(channels),
            *self._ranges(lines),
        )

    def _ranges(
        self, lines: list[Line]
    ) -> tuple[Range | None, tuple[Range | None, Range | None]]:
        """Return the times and values to show, None for no change."""
        times = None
        if self.autoscale_X:
            times = data_range([line.times for line in lines])
            if times is not None and self.time_range is not None:
                first = times[1] - self.time_range
                inside = [line.times[line.times >= first] for line in lines]
                times = data_range(inside)
        if not self.autoscale_Y:
            return times, (None, None)
        # only what one can see, and not the next point on both sides
        start, end = times or self.canvas.x_range()
        shown = [(line.times >= start) & (line.times <= end) for line in lines]
        left, right = (
            data_range(
                [
                    line.values[inside]
                    for line, inside in zip(lines, shown, strict=True)
                    if line.axis == axis
                ]
            )
            for axis in (1, 2)
        )
        return times, (left, right)

    def _warn(self, message: str) -> None:
        if message != self._last_error:
            logger.error(message)
        self._last_error = message

    def _color(self, key: str) -> str:
        """Return the color of a line, always the same one."""
        if key not in self.param_colors:
            if not self.unused_colors:
                self.unused_colors, self.used_colors = self.used_colors, []
            color = self.unused_colors.pop(0)
            self.used_colors.append(color)
            self.param_colors[key] = color
        return self.param_colors[key]

    def _axis_labels(self, channels: list[Channel]) -> tuple[str, str]:
        """Return the label of both axes: the names, or only the unit if it is clear."""
        labels = []
        both = {channel.axis for channel in channels} == {1, 2}
        for axis in (1, 2):
            found = [channel for channel in channels if channel.axis == axis]
            units = {channel.unit for channel in found}
            if self.normalize and found:
                labels.append("normalized")
            elif len(found) == 1 or (both and len(found) <= 3):
                labels.append(", ".join(channel.label for channel in found))
            elif len(units) == 1 and units != {""}:
                labels.append(f"[{units.pop()}]")
            else:
                labels.append("")
        return labels[0], labels[1]

    def _alarms(
        self, lines: list[Line], factors: dict[str, float]
    ) -> tuple[list[Threshold], list[Range]]:
        """Return the limits, and the times in which an alarm was active."""
        if not self.show_alarms or self.app is None or not lines:
            return [], []
        if not isinstance(self.source, DatasetSource):
            return [], []
        shown = {line.key: line for line in lines}
        first = min(line.times[0] for line in lines)
        last = max(line.times[-1] for line in lines)
        thresholds, spans = [], []
        for alarm in self.app.alarm_manager.alarms:
            key = f"{alarm.instrument}:{alarm.parameter}"
            if key not in shown:
                continue
            if alarm.compare_to is None:
                value = float(alarm.threshold) * factors[key]
                thresholds.append(Threshold(shown[key].axis, value, shown[key].color))
            for start, end in list(alarm.times)[-MAX_SPANS:]:
                end = last if end is None else end
                if start < last and end > first:
                    spans.append((max(start, first), min(end, last)))
        return thresholds, spans


class PlotTool(PlotBase):
    """A plot with a toolbar, and buttons to normalize, autoscale, and select data.

    Without :meth:`set_dataset` it shows the first dataset of the App.
    """

    def __init__(
        self,
        app,
        name: str = "Plot Tool",
        skip_datasets: list[str] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(app, name=name, **kwargs)

        self.skip_datasets = [] if skip_datasets is None else skip_datasets
        self.nav = self.canvas.toolbar

        # custom toolbar
        self.normalizebutton = QPushButton("normalize")
        self.normalizebutton.clicked.connect(self.toggle_normalize)
        self.normalizebutton.setCheckable(True)
        self.autoscaleXbutton = QPushButton("autoscale X")
        self.autoscaleXbutton.clicked.connect(self.toggle_autoscale_X)
        self.autoscaleXbutton.setCheckable(True)
        self.autoscaleXbutton.setChecked(True)
        self.autoscaleYbutton = QPushButton("autoscale Y")
        self.autoscaleYbutton.clicked.connect(self.toggle_autoscale_Y)
        self.autoscaleYbutton.setCheckable(True)
        self.autoscaleYbutton.setChecked(True)
        self.select_range_drop = QComboBox()
        self.select_range_drop.setToolTip("Which times to show")
        for text, seconds in TIME_RANGES.items():
            # a file only has "all"
            if seconds is not None or self.app is not None:
                self.select_range_drop.addItem(text, seconds)
        if self.app is None:
            self.time_range = math.inf
            self.select_range_drop.setCurrentText("all")
        # only if the user selects something
        self.select_range_drop.activated.connect(
            lambda index: self.set_time_range(self.select_range_drop.itemData(index))
        )
        self.select_set_label = QLabel("Dataset:")
        self.select_set_drop = QComboBox()
        self.select_set_drop.activated.connect(self.selector_changed)
        self._update_datasets()

        # Add button for selecting data sources
        self.data_button = QPushButton("Select Data")
        self.data_button.clicked.connect(self.show_data_menu)

        self.controls = QHBoxLayout()
        self.controls.addWidget(self.normalizebutton)
        self.controls.addWidget(self.autoscaleXbutton)
        self.controls.addWidget(self.autoscaleYbutton)
        self.controls.addWidget(self.select_range_drop)
        self.controls.addWidget(self.select_set_label)
        self.controls.addWidget(self.select_set_drop)
        self.controls.addWidget(self.data_button)
        self.controls.addStretch(1)

        self.vbox = QVBoxLayout()
        self.vbox.addLayout(self.controls)
        if self.nav is not None:
            self.vbox.addWidget(self.nav)
        self.vbox.addWidget(self.plot, 1)

        self.setLayout(self.vbox)
        if self.app is None:
            self.select_set_label.hide()
            self.select_set_drop.hide()

    def _update_datasets(self) -> None:
        """Show the datasets of the App, they can be added at any time."""
        if self.app is None:
            return
        names = [name for name in self.app.data_sets if name not in self.skip_datasets]
        drop = self.select_set_drop
        if names != [drop.itemText(i) for i in range(drop.count())]:
            drop.clear()
            drop.addItems(names)
        if self.plot_set in names:
            drop.setCurrentText(self.plot_set)

    def _find_source(self) -> None:
        self._update_datasets()
        if self.source is None and self.plot_set is None and self.app is not None:
            if name := self.select_set_drop.currentText():
                self.set_dataset(name)
        super()._find_source()

    def selector_changed(self):
        """Update the dataset to plot using the current dataset in the dropdown.

        This function is called automatically when the dataset dropdown is changed.
        """
        if current_text := self.select_set_drop.currentText():
            self.set_dataset(current_text)

    def set_dataset(self, dataset_name: str):
        """Specify which dataset the widget should display.

        Parameters
        ----------
        dataset_name : str
            Name of set in hc.App to plot
        """
        super().set_dataset(dataset_name)
        self._update_datasets()
        self.update_data_button_color()

    def set_time_range(self, seconds: float | None) -> None:
        super().set_time_range(seconds)
        drop = self.select_range_drop
        known = [drop.itemData(i) for i in range(drop.count())]
        if seconds not in known:
            drop.addItem(f"{seconds:g} s", seconds)
            known.append(seconds)
        drop.setCurrentIndex(known.index(seconds))

    def set_autoscale(self, x: bool | None = None, y: bool | None = None) -> None:
        super().set_autoscale(x, y)
        self.autoscaleXbutton.setChecked(self.autoscale_X)
        self.autoscaleYbutton.setChecked(self.autoscale_Y)

    def toggle_normalize(self):
        """Toggle the normalize function."""
        super().toggle_normalize()
        self.normalizebutton.setChecked(self.normalize)

    def toggle_data(self, key, checked=None):
        """Toggle the visibility of a data source."""
        super().toggle_data(key)
        self.update_data_button_color()

    def select_all_data(self):
        """Select all data sources."""
        super().select_all_data()
        self.update_data_button_color()

    def show_data_menu(self):
        """Show a menu with checkboxes to select data sources."""
        menu = QMenu(self)
        channels = [] if self.source is None else self.source.channels()
        for channel in channels:
            action = QAction(channel.label, menu)
            action.setCheckable(True)
            action.setChecked(self.data_enabled.setdefault(channel.key, True))
            action.toggled.connect(
                lambda checked, key=channel.key: self.toggle_data(key, checked)
            )
            menu.addAction(action)

        # Add a select all / deselect all button
        select_all_action = QAction("Select All", menu)
        select_all_action.triggered.connect(self.select_all_data)
        menu.addAction(select_all_action)

        menu.exec(self.data_button.mapToGlobal(self.data_button.rect().bottomLeft()))
        menu.deleteLater()

    def update_data_button_color(self):
        """Update the color of the data button based on the selected data sources."""
        if all(self.data_enabled.values()):
            self.data_button.setStyleSheet("")
        else:
            self.data_button.setStyleSheet("background-color: orange")


class MiniPlotTool(PlotBase):
    """A plot without axes and labels.

    This is a small window that can be included, for example, in a status bar.
    """

    small = True

    def __init__(
        self, app, name="Mini Plot", width=100, height=100, show_alarms=False, **kwargs
    ):
        super().__init__(
            app,
            name=name,
            width=width,
            height=height,
            show_alarms=show_alarms,
            **kwargs,
        )
        self.vbox = QVBoxLayout()
        self.vbox.addWidget(self.plot)
        self.setLayout(self.vbox)
