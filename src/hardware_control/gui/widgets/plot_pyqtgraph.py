"""Draw plots with pyqtgraph."""

import pyqtgraph as pg
from PyQt6.QtCore import Qt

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
        self.x_changed.emit()
        self.y_changed.emit()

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
