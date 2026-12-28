"""Tests for the plots, with both backends."""

import datetime
import gc
import math
import threading
import time

import matplotlib.dates as mdates
import numpy as np
import pytest
from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication

from hardware_control.base import Dataset
from hardware_control.base.alarm import Alarm
from hardware_control.base.plot_source import DatasetSource, FileSource
from hardware_control.base.storage.target import History, Writer
from hardware_control.gui import MiniPlotTool, PlotTool

T0 = 1735000000.0  # 2024-12-24 00:26:40 UTC


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture(params=["matplotlib", "pyqtgraph"])
def backend(request):
    return request.param


class AlarmManager:
    def __init__(self):
        self.alarms = []


class FakeApp:
    """What datasets and plots need of an App."""

    globalRefreshRate = 1000
    virtual_instruments = ("a",)

    def __init__(self, history=None):
        self.data_sets = {}
        self.alarm_manager = AlarmManager()
        self.history = history
        self.writer = Writer()
        self.values = {}

    def get_name(self, instrument, parameter, default=None):
        return {"x": "Heater"}.get(parameter, default)

    def get_unit(self, instrument, parameter):
        return "V"

    def get_parameter_description(self, instrument, parameter):
        class Description:
            def as_dict(self):
                return {"type": None}

        return Description()

    def get_instrument_parameter(self, instrument, parameter):
        return self.values.get(parameter)


@pytest.fixture
def app():
    app = FakeApp()
    fill(app)
    return app


def fill(app, name="data", rows=3, axis=2, start=T0):
    """Add a dataset with the parameters x and y."""
    dataset = Dataset(name, app)
    dataset.instruments = [("a", "x", 1), ("a", "y", axis)]
    dataset.data["time:time"] = [start + i for i in range(rows)]
    dataset.data["a:x"] = [float(i) for i in range(rows)]
    dataset.data["a:y"] = [100.0 + i for i in range(rows)]
    dataset._start_time = start
    app.data_sets[name] = dataset
    return dataset


def wait_until(condition, timeout=10):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timeout"
        QApplication.processEvents()
        time.sleep(0.005)


def values(plot, key="a:x"):
    """The values that are drawn."""
    line = next((v for k, v in plot.canvas.lines.items() if k[0] == key), None)
    if line is None:
        return None
    if plot.backend == "matplotlib":
        return list(line.get_ydata())
    return list(line.yData)


def test_labels_and_axes(app):
    plot = PlotTool(app, active_update=False)
    plot.update()  # shows the first dataset
    assert plot.plot_set == "data" and plot.select_set_drop.currentText() == "data"
    assert values(plot) == [0, 1, 2] and values(plot, "a:y") == [100, 101, 102]
    assert plot.axes.get_ylabel() == "Heater [V]"
    assert plot.axes_2.get_ylabel() == "a:y [V]"
    texts = [text.get_text() for text in plot.axes_2.get_legend().get_texts()]
    assert texts == ["Heater [V]", "a:y [V]"]
    assert plot.axes.get_ylim()[1] < 3 and plot.axes_2.get_ylim()[0] > 99


def test_margins_fit_the_size_unless_the_user_changed_them(app):
    plot = PlotTool(app, active_update=False)
    plot.show()
    lefts = []
    for width in (500, 1000):
        plot.resize(width, 500)
        QApplication.processEvents()
        lefts.append(plot.fig.subplotpars.left)
    assert lefts[1] < lefts[0]
    plot.fig.subplots_adjust(left=0.3)
    plot.resize(600, 500)
    QApplication.processEvents()
    assert plot.fig.subplotpars.left == 0.3


@pytest.mark.parametrize("zone, hour", [("America/Los_Angeles", 16), ("Asia/Tokyo", 9)])
def test_time_zone(app, zone, hour):
    plot = PlotTool(app, active_update=False, time_zone=zone)
    plot.update()
    (line,) = plot.axes.get_lines()
    assert mdates.num2date(line.get_xdata()[0]).timestamp() == pytest.approx(T0)
    label = plot.axes.xaxis.get_major_formatter()(line.get_xdata()[0])
    assert label.startswith(f"{hour:02}:26:40")


def test_default_time_zone_is_the_one_of_the_computer(app):
    plot = PlotTool(app, active_update=False)
    plot.update()
    (line,) = plot.axes.get_lines()
    label = plot.axes.xaxis.get_major_formatter()(line.get_xdata()[0])
    assert label.startswith(time.strftime("%H:%M:%S", time.localtime(T0)))


@pytest.mark.filterwarnings("error")
@pytest.mark.parametrize("hours", [0.01, 5, 24, 100, 109, 119, 240, 9000])
def test_number_of_ticks(app, hours):
    plot = PlotTool(app, active_update=False)
    start = mdates.date2num(datetime.datetime(2026, 12, 25))
    plot.axes.set_xlim(start, start + hours / 24)
    assert 3 <= len(plot.axes.get_xticks()) <= 10


def test_unknown_backend_and_objects_of_matplotlib(app):
    with pytest.raises(ValueError, match="matplotlib, pyqtgraph"):
        PlotTool(app, backend="other")
    plot = PlotTool(app, backend="pyqtgraph", active_update=False)
    for name in ("fig", "axes", "axes_2", "fmt"):
        with pytest.raises(RuntimeError, match="canvas.plot_item"):
            getattr(plot, name)
    assert plot.canvas.plot_item is plot.plot.getPlotItem()


def test_no_error_without_a_dataset(caplog):
    app = FakeApp()
    plot = PlotTool(app)
    plot.show()
    plot.update()
    assert caplog.text == ""
    fill(app)  # added later
    wait_until(lambda: values(plot))
    assert caplog.text == ""
    plot.set_dataset("missing")
    assert "missing dataset not in app" in caplog.text
    assert values(plot) is None


def test_new_data_is_drawn_from_a_thread(app, backend):
    plot = PlotTool(app, backend=backend, max_redraws=100)
    plot.set_dataset("data")
    drawn = []
    draw = plot.draw
    plot.draw = lambda: (drawn.append(threading.current_thread()), draw())

    # nobody sees it
    QApplication.processEvents()
    time.sleep(0.05)
    QApplication.processEvents()
    assert drawn == []

    plot.show()
    wait_until(lambda: values(plot) == [0, 1, 2])
    # nothing new
    count = len(drawn)
    for _ in range(20):
        time.sleep(0.01)
        QApplication.processEvents()
    assert len(drawn) == count
    for column, value in (("time:time", T0 + 3), ("a:x", 3.0), ("a:y", 103.0)):
        app.data_sets["data"].data[column].append(value)
    wait_until(lambda: values(plot) == [0, 1, 2, 3])
    assert set(drawn) == {threading.main_thread()}


def test_at_most_this_many_redraws(app):
    plot = PlotTool(app, max_redraws=10)
    plot.show()
    drawn = []
    draw = plot.draw
    plot.draw = lambda: (drawn.append(1), draw())
    end = time.monotonic() + 1
    while time.monotonic() < end:
        plot.refresh()
        QApplication.processEvents()
        time.sleep(0.002)
    assert 2 <= len(drawn) <= 12


def test_parameters_that_are_added_later(app, backend):
    dataset = app.data_sets["data"]
    plot = PlotTool(app, backend=backend, active_update=False)
    plot.set_dataset("data")
    dataset.instruments.append(("a", "z", 1))
    dataset.data["a:z"] = [7.0]  # shorter than the others
    plot.update()
    np.testing.assert_array_equal(values(plot, "a:z"), [7, math.nan, math.nan])


def test_select_data_and_normalize(app, backend):
    plot = PlotTool(app, backend=backend, active_update=False)
    plot.set_dataset("data")
    plot.toggle_data("a:y")
    plot.update()
    assert values(plot, "a:y") is None
    assert "orange" in plot.data_button.styleSheet()
    plot.select_all_data()
    plot.normalizebutton.click()
    plot.update()
    assert values(plot) == [0, 0.5, 1] and plot.data_button.styleSheet() == ""
    assert values(plot, "a:y") == pytest.approx([100 / 102, 101 / 102, 1])


def test_only_the_values_are_drawn_that_one_can_see(app, backend):
    fill(app, "long", rows=50_000)
    plot = PlotTool(app, backend=backend, active_update=False)
    plot.set_dataset("long")
    plot.update()
    shown = values(plot)
    assert 1000 < len(shown) <= 4100 and shown[-1] == 49_999

    # the user zooms in
    if backend == "matplotlib":
        days = mdates.date2num(np.datetime64("1970-01-01")) + np.array([T0]) / 86400
        plot.axes.set_xlim(days[0] + 100.5 / 86400, days[0] + 200.5 / 86400)
    else:
        plot.canvas.view_1.setXRange(T0 + 100.5, T0 + 200.5, padding=0)
        plot.canvas.view_1.sigRangeChangedManually.emit([True, True])
        plot.set_autoscale(y=True)
    assert not plot.autoscaleXbutton.isChecked() and plot.autoscale_Y
    plot.update()
    assert values(plot) == list(range(100, 202))
    if backend == "matplotlib":
        # the point on each side does not count
        assert plot.axes.get_ylim() == pytest.approx((101 - 4.95, 200 + 4.95))
        plot.nav.home()
    else:
        plot.canvas.plot_item.autoBtn.clicked.emit(None)
    assert plot.autoscaleXbutton.isChecked()
    plot.update()
    assert len(values(plot)) == len(shown)


def test_time_range(app, backend):
    fill(app, "long", rows=2000)
    plot = PlotTool(app, backend=backend, active_update=False)
    plot.set_dataset("long")
    index = plot.select_range_drop.findText("10 minutes")
    plot.select_range_drop.setCurrentIndex(index)
    plot.select_range_drop.activated.emit(index)
    plot.update()
    assert values(plot)[0] == 1999 - 601  # and one point before
    start, end = plot.canvas.x_range()
    assert start == pytest.approx(T0 + 1399 - 18) and end == pytest.approx(T0 + 2017)
    plot.set_time_range(30)
    assert plot.select_range_drop.currentText() == "30 s"


def test_history_from_before_the_start(tmp_path, backend):
    def run(start):
        app = FakeApp(History("test", tmp_path))
        dataset = Dataset("data", app)
        dataset.instruments = [("a", "x", 1)]
        app.data_sets["data"] = dataset
        app.get_run_info = lambda: {"started": start - 0.5}
        dataset.data["time:time"] = [start + i for i in range(5)]
        dataset.data["a:x"] = [start - T0 + i for i in range(5)]
        dataset._start_time = start
        dataset.write_history()
        app.writer.wait()
        return app, dataset

    app, _ = run(T0)
    app.writer.close()
    app.history.close()

    app, dataset = run(T0 + 1000)
    # the first rows are no longer in memory
    for column in dataset.data.values():
        del column[:2]
    dataset._first_row = 2
    plot = PlotTool(app, backend=backend, active_update=False)
    plot.set_dataset("data")
    plot.update()
    shown = np.array(values(plot))
    assert shown[np.isfinite(shown)].tolist() == [1000, 1001, 1002, 1003, 1004]
    assert plot.canvas.x_range()[0] > T0 + 999
    plot.set_time_range(math.inf)
    plot.update()
    shown = np.array(values(plot))
    assert shown[np.isfinite(shown)].tolist() == [*range(5), *range(1000, 1005)]
    # the line is not connected while the program did not run
    assert np.isnan(shown[5])
    app.writer.close()
    app.history.close()


def test_alarms(app, backend):
    alarm = Alarm("a", "y", threshold=101.5)
    other = Alarm("a", "x", compare_to="y", threshold=1)
    alarm.times.extend([[T0 - 9, T0 - 8], [T0 + 0.5, T0 + 1], [T0 + 1.5, None]])
    app.alarm_manager.alarms = [alarm, other, Alarm("b", "x", threshold=1)]
    plot = PlotTool(app, backend=backend, active_update=False)
    plot.update()
    thresholds, spans = plot._alarms(
        [line for line in _lines(plot)], {"a:x": 1.0, "a:y": 1.0}
    )
    assert [(t.axis, t.value) for t in thresholds] == [(2, 101.5)]
    assert spans == [(T0 + 0.5, T0 + 1), (T0 + 1.5, T0 + 2)]
    assert len(plot.canvas._alarms) == 3
    # a new alarm draws the plot again
    version = plot._version()
    alarm.times[-1][1] = T0 + 1.7
    assert plot._version() != version

    plot = PlotTool(app, backend=backend, active_update=False, show_alarms=False)
    plot.update()
    assert plot.canvas._alarms == []


def _lines(plot):
    """Return what was given to the canvas."""
    lines = []
    draw = plot.canvas.draw
    plot.canvas.draw = lambda found, *args: (lines.extend(found), draw(found, *args))
    plot.update()
    del plot.canvas.draw
    return lines


def test_mini_plot(app, backend):
    plot = MiniPlotTool(app, backend=backend)
    plot.set_dataset("data")
    plot.update()
    plot.grab()
    assert values(plot) == [0, 1, 2]


def test_file(tmp_path, backend):
    app = FakeApp()
    path = tmp_path / "data.sqlite"
    fill(app).save(path)
    plot = PlotTool(None, source=FileSource(path), backend=backend)
    plot.show()
    wait_until(lambda: values(plot) == [0, 1, 2])
    assert plot.select_range_drop.currentText() == "all"
    assert not plot.select_set_drop.isVisible()


def test_error_in_the_thread_is_logged_once(app, caplog):
    class Source(DatasetSource):
        calls = 0

        def request(self, *args, **kwargs):
            def fail():
                Source.calls += 1
                raise OSError("disk")

            return fail

    plot = PlotTool(app, max_redraws=1000)
    plot.set_source(Source(app.data_sets["data"]))
    plot.show()

    def again():
        plot.refresh()
        plot._next_draw = 0
        return Source.calls > 3

    wait_until(again)
    assert caplog.text.count("cannot read the data: OSError('disk')") == 1


def test_plot_can_be_deleted_while_the_thread_works(app):
    plot = PlotTool(app)
    plot.show()
    started, go_on = threading.Event(), threading.Event()
    request = plot.source.request if plot.source else None
    plot.set_dataset("data")
    request = plot.source.request

    def slow(*args, **kwargs):
        job = request(*args, **kwargs)
        return lambda: (started.set(), go_on.wait(5), job())[-1]

    plot.source.request = slow
    wait_until(started.is_set)
    plot.deleteLater()
    del plot
    QApplication.processEvents()
    go_on.set()
    time.sleep(0.05)
    QApplication.processEvents()


def test_pyqtgraph_plots_are_deleted_by_qt():
    """If Python deletes the parts of a plot in any order, the program can crash."""
    pytest.importorskip("pyqtgraph")
    from hardware_control.gui.widgets.pyqtgraph_tools import _existing

    def flush():
        gc.collect()
        for _ in range(3):
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            QApplication.processEvents()

    flush()
    before = len(_existing)
    for delete_later in (True, False):
        app = FakeApp()
        fill(app)
        plot = PlotTool(app, backend="pyqtgraph", active_update=False)
        plot.show()
        plot.update()
        assert len(_existing) == before + 1
        if delete_later:
            plot.deleteLater()
        del app, plot
        flush()
        assert len(_existing) == before


def test_both_backends_have_a_toolbar_but_not_when_small(app, backend):
    assert PlotTool(app, backend=backend, active_update=False).nav is not None
    assert MiniPlotTool(app, backend=backend).canvas.toolbar is None


def test_pyqtgraph_toolbar_pan_and_zoom_like_matplotlib(app):
    """As in matplotlib, the mouse moves nothing until Pan or Zoom is on."""
    from pyqtgraph import ViewBox

    plot = PlotTool(app, backend="pyqtgraph", active_update=False)
    bar, views = plot.nav, (plot.canvas.view_1, plot.canvas.view_2)

    def state():
        return (
            bar.pan_action.isChecked(),
            bar.zoom_action.isChecked(),
            [view.state["mouseMode"] for view in views],
            [view.state["mouseEnabled"] for view in views],
        )

    off = [[False, False]] * 2
    on = [[True, True]] * 2
    pan, zoom = [ViewBox.PanMode] * 2, [ViewBox.RectMode] * 2
    assert state()[:2] == (False, False) and state()[3] == off
    bar.pan_action.trigger()
    assert state() == (True, False, pan, on)
    bar.zoom_action.trigger()
    assert state() == (False, True, zoom, on)
    bar.zoom_action.trigger()
    assert state()[:2] == (False, False) and state()[3] == off


def test_pyqtgraph_toolbar_home_shows_all_data(app):
    plot = PlotTool(app, backend="pyqtgraph", active_update=False)
    plot.set_autoscale(x=False, y=False)
    plot.nav.home_action.trigger()
    assert plot.autoscale_X and plot.autoscale_Y


@pytest.mark.parametrize("suffix", ["png", "svg", "csv"])
def test_pyqtgraph_toolbar_saves_the_plot(app, tmp_path, suffix):
    plot = PlotTool(app, backend="pyqtgraph", active_update=False)
    plot.update()
    path = tmp_path / f"plot.{suffix}"
    plot.nav.save(path)
    assert path.stat().st_size > 0
    if suffix == "csv":  # also the line on the right axis
        assert path.read_text().splitlines()[0] == "a:x time,a:x,a:y time,a:y"
    with pytest.raises(ValueError, match="png, svg, or csv"):
        plot.nav.save(tmp_path / "plot.doc")


def test_pyqtgraph_pan_and_zoom_move_the_right_axis_too(app):
    """As in matplotlib: the part that is shown is the same on both axes."""
    plot = PlotTool(app, backend="pyqtgraph", active_update=False)
    plot.update()
    view_1, view_2 = plot.canvas.view_1, plot.canvas.view_2
    (low_1, high_1), (low_2, high_2) = view_1.viewRange()[1], view_2.viewRange()[1]
    size_1, size_2 = high_1 - low_1, high_2 - low_2
    # what pyqtgraph does when the mouse shows the upper half
    view_1.setYRange(low_1 + size_1 / 2, high_1, padding=0)
    view_1.sigRangeChangedManually.emit([False, True])
    assert view_2.viewRange()[1] == pytest.approx([low_2 + size_2 / 2, high_2])
    assert not plot.autoscale_Y
