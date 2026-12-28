"""Draw plots with pyqtgraph."""

import csv
import itertools
from pathlib import Path

import matplotlib
import pyqtgraph as pg
import pyqtgraph.exporters
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QAction, QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgGenerator
from PyQt6.QtWidgets import (
    QFileDialog,
    QMessageBox,
    QSizePolicy,
    QToolBar,
    QWidget,
)

from .plot_canvas import ALARM_COLOR, MIN_HEIGHT, PlotCanvas, format_time
from .pyqtgraph_tools import keep_until_deleted


class TimeAxis(pg.DateAxisItem):
    """Shows the time in a time zone."""

    def __init__(self, zone) -> None:
        super().__init__(orientation="bottom")
        self.zone = zone

    def tickStrings(self, values, scale, spacing):
        time_range = self.range[1] - self.range[0]
        return [format_time(value, time_range, self.zone) for value in values]


def toolbar_icon(name: str, widget: QWidget) -> QIcon:
    """An icon of the toolbar of matplotlib, in the color of the text.

    It can then also be seen in dark mode.
    """
    path = Path(matplotlib.get_data_path()) / "images" / f"{name}_large.png"
    pixmap = QPixmap(str(path))
    painter = QPainter(pixmap)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), widget.palette().windowText().color())
    painter.end()
    return QIcon(pixmap)


class PyqtgraphToolbar(QToolBar):
    """Buttons like those of matplotlib: Home, Pan, Zoom, and Save.

    As in matplotlib, dragging with the mouse moves nothing until Pan or Zoom is on.
    """

    def __init__(self, canvas: "PyqtgraphCanvas") -> None:
        super().__init__()
        self.canvas = canvas
        self.home_action = self._add("home", "Home", "Show all data again")
        self.home_action.triggered.connect(canvas.reset.emit)
        self.pan_action = self._add("move", "Pan", "Move with the left mouse button")
        self.zoom_action = self._add("zoom_to_rect", "Zoom", "Zoom to a rectangle")
        for action in (self.pan_action, self.zoom_action):
            action.setCheckable(True)
            action.triggered.connect(self._set_mode)
        self.save_action = self._add("filesave", "Save", "Save the plot")
        self.save_action.triggered.connect(self._ask_where)
        self._set_mode()

    def _add(self, icon: str, text: str, tip: str) -> QAction:
        action = self.addAction(toolbar_icon(icon, self), text)
        action.setToolTip(tip)
        return action

    def _set_mode(self) -> None:
        """Pan and Zoom are never both on; the last one clicked stays."""
        sender = self.sender()
        for action in (self.pan_action, self.zoom_action):
            if action is not sender:
                action.setChecked(False)
        pan, zoom = self.pan_action.isChecked(), self.zoom_action.isChecked()
        for view in (self.canvas.view_1, self.canvas.view_2):
            view.setMouseEnabled(pan or zoom, pan or zoom)
            view.setMouseMode(pg.ViewBox.RectMode if zoom else pg.ViewBox.PanMode)

    def _ask_where(self) -> None:
        name, chosen = QFileDialog.getSaveFileName(
            self, "Save the plot", "plot.png", "PNG (*.png);;SVG (*.svg);;CSV (*.csv)"
        )
        if not name:
            return
        path = Path(name)
        if not path.suffix:
            path = path.with_suffix("." + chosen.split()[0].lower())
        try:
            self.save(path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Plot not saved", str(error))

    def save(self, path: str | Path) -> None:
        """Save the plot as a picture (png, svg) or its lines as a table (csv)."""
        path = Path(path)
        suffix = path.suffix.lower()
        if suffix == ".csv":
            self._save_table(path)
        elif suffix == ".svg":
            self._save_svg(path)
        elif suffix == ".png":
            pg.exporters.ImageExporter(self.canvas.plot_item).export(str(path))
        else:
            raise ValueError(
                f"A plot can be saved as png, svg, or csv, not {path.name}"
            )

    def _save_svg(self, path: Path) -> None:
        """The exporter of pyqtgraph fails on the paths that Qt writes into an SVG."""
        widget = self.canvas.widget
        generator = QSvgGenerator()
        generator.setFileName(str(path))
        generator.setSize(widget.size())
        generator.setViewBox(widget.rect())
        painter = QPainter(generator)
        widget.render(painter)
        painter.end()
        if not path.exists():
            raise OSError(f"Could not write {path}")

    def _save_table(self, path: Path) -> None:
        """Two columns for each line, its times (seconds since 1970) and values.

        The exporter of pyqtgraph would leave out the lines on the right axis.
        """
        lines = [(key, item) for (key, _), item in self.canvas.lines.items()]
        columns = []
        for _, item in lines:
            times, values = item.getData()
            columns += [
                [] if times is None else times,
                [] if values is None else values,
            ]
        with path.open("w", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(name for key, _ in lines for name in (f"{key} time", key))
            writer.writerows(itertools.zip_longest(*columns, fillvalue=""))


class PyqtgraphCanvas(PlotCanvas):
    """Draws the lines of a plot with pyqtgraph."""

    def __init__(self, time_zone, width, height, small: bool = False) -> None:
        super().__init__(time_zone)
        self.linewidth = 1
        self.small = small
        self.time_axis = TimeAxis(self.zone)
        self.widget = pg.PlotWidget(
            background="w", axisItems={"bottom": self.time_axis}
        )
        self.plot_item = self.widget.getPlotItem()
        self.view_1 = self.plot_item.getViewBox()
        self.view_2 = pg.ViewBox()
        self.plot_item.scene().addItem(self.view_2)
        self.plot_item.getAxis("right").linkToView(self.view_2)
        self.view_2.setXLink(self.view_1)
        self.view_1.sigResized.connect(self._resize)
        self.lines: dict = {}
        self._alarms: list = []
        self._labels: list = []
        self.legend = None
        # the ranges of the left and right axis that were set last
        self._shown: tuple | None = None
        if small:
            self.plot_item.hideAxis("bottom")
            self.plot_item.hideAxis("left")
            self.plot_item.hideButtons()
            self.widget.setMaximumSize(width, height)
        else:
            self.widget.setMinimumHeight(MIN_HEIGHT)
            self.plot_item.showGrid(x=True, y=True, alpha=0.3)
            self.legend = self.plot_item.addLegend(
                labelTextColor="k", brush="#ffffffc0"
            )
            for name in ("bottom", "left", "right"):
                axis = self.plot_item.getAxis(name)
                axis.setPen("k")
                axis.setTextPen("k")
            self.toolbar = PyqtgraphToolbar(self)
            self.toolbar.setSizePolicy(
                QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
            )
        self.view_1.sigRangeChangedManually.connect(self._moved)
        # the button "A" in the corner, instead of what it does in pyqtgraph
        self.plot_item.autoBtn.clicked.disconnect()
        self.plot_item.autoBtn.clicked.connect(self.reset.emit)
        self.view_1.disableAutoRange()
        self.view_2.disableAutoRange()
        keep_until_deleted(self.widget, self)

    def _resize(self) -> None:
        self.view_2.setGeometry(self.view_1.sceneBoundingRect())
        self.view_2.linkedViewChanged(self.view_1, self.view_2.XAxis)

    def _moved(self, *_) -> None:
        self._follow_on_the_right()
        self.x_changed.emit()
        self.y_changed.emit()

    def _follow_on_the_right(self) -> None:
        """Move the right axis as the user moved the left one, as matplotlib does.

        The mouse only moves the left axis, whose box lies below the other one.
        """
        if self._shown is None:
            return
        (old_low, old_high), (low_2, high_2) = self._shown
        low, high = self.view_1.viewRange()[1]
        if old_high > old_low:
            scale = (high_2 - low_2) / (old_high - old_low)
            self.view_2.setYRange(
                low_2 + (low - old_low) * scale,
                low_2 + (high - old_low) * scale,
                padding=0,
            )
        self._remember_shown()

    def _remember_shown(self) -> None:
        self._shown = (
            tuple(self.view_1.viewRange()[1]),
            tuple(self.view_2.viewRange()[1]),
        )

    def x_range(self) -> tuple[float, float]:
        left, right = self.view_1.viewRange()[0]
        return float(left), float(right)

    def _view(self, axis: int):
        return self.view_1 if axis == 1 else self.view_2

    def draw(self, lines, thresholds, spans, labels, x, y):
        self._update_lines(lines)
        for axis, item in self._alarms:
            self._view(axis).removeItem(item)
        self._alarms = []
        for threshold in thresholds:
            pen = pg.mkPen(threshold.color, style=Qt.PenStyle.DashLine)
            item = pg.InfiniteLine(threshold.value, angle=0, pen=pen)
            self._alarms.append((threshold.axis, item))
        for start, end in spans:
            color = pg.mkColor(ALARM_COLOR)
            color.setAlphaF(0.12)
            item = pg.LinearRegionItem(
                (start, end), movable=False, brush=color, pen=pg.mkPen(None)
            )
            item.setZValue(-10)
            self._alarms.append((1, item))
        for axis, item in self._alarms:
            self._view(axis).addItem(item, ignoreBounds=True)
        self._update_limits(x, y)
        if not self.small:
            self._update_labels(lines, labels)

    def _update_lines(self, lines) -> None:
        for key in set(self.lines) - {(line.key, line.axis) for line in lines}:
            self._view(key[1]).removeItem(self.lines.pop(key))
        for line in lines:
            item = self.lines.get((line.key, line.axis))
            if item is None:
                item = pg.PlotDataItem(connect="finite")
                self.lines[line.key, line.axis] = item
                self._view(line.axis).addItem(item)
            item.setData(
                line.times,
                line.values,
                pen=pg.mkPen(line.color, width=self.linewidth),
                symbol="o" if line.markers and not self.small else None,
                symbolSize=5,
                symbolBrush=line.color,
                symbolPen=line.color,
            )

    def _update_limits(self, x, y) -> None:
        for view, values in zip((self.view_1, self.view_2), y, strict=True):
            if values is not None:
                low, high = values
                margin = 0.05 * (high - low) or 0.05 * abs(low) or 0.05
                view.setYRange(low - margin, high + margin, padding=0)
        if x is not None:
            margin = max(0.03 * (x[1] - x[0]), 0.5)
            self.view_1.setXRange(x[0] - margin, x[1] + margin, padding=0)
        self._remember_shown()

    def _update_labels(self, lines, labels) -> None:
        self.plot_item.setLabel("left", labels[0])
        self.plot_item.setLabel("right", labels[1])  # this also shows the axis
        self.plot_item.showAxis("right", any(line.axis == 2 for line in lines))
        names = [(line.key, line.label, line.color) for line in lines]
        if names != self._labels:
            self._labels = names
            self.legend.clear()
            for line in lines:
                self.legend.addItem(self.lines[line.key, line.axis], line.label)
