"""Tests for the ScanWidget: which values are set, measured, and when it stops."""

import numpy as np
import pytest
from PyQt6.QtWidgets import QApplication

from hardware_control.gui.widgets import scan_widget as module
from hardware_control.gui.widgets.scan_widget import (
    ScanWidget,
    parse_values,
    range_values,
    regressor,
)


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


class FakeApp:
    def __init__(self):
        self.known = True
        self.waiting = []
        self.log = []

    def list_instruments(self):
        return ["psu", "hidden"]

    def get_instrument_parameter(self, instrument, parameter):
        return instrument == "hidden"

    def get_instrument_parameters_and_commands(self, instrument):
        return (["V_OUT"], ["V", "I"], ["RESET"]) if self.known else ([], [], [])

    def parameters_known(self, instrument):
        return self.known

    def when_parameters_known(self, instrument, function):
        self.waiting.append(function)

    def set_instrument_parameter(self, instrument, parameter, value):
        self.log.append(("set", f"{instrument}.{parameter}", float(value)))


@pytest.fixture
def app():
    return FakeApp()


def make(app, **kwargs):
    def note(name):
        return lambda: app.log.append(name)

    measured = []

    def measure():
        if widget.count == 0:
            measured.clear()
        app.log.append("measure")
        measured.append(float(widget.val_list[widget.count]) + 1)
        return measured

    arguments = {
        "get_measured_values_fxn": measure,
        "scan_cycle_fxn": note("cycle"),
        "finish_scan_fxn": note("finish"),
        **kwargs,
    }
    actions = arguments.pop("actions", {"Trigger": note("trigger")})
    widget = ScanWidget(app, "Scan", actions, **arguments)
    widget.pause_edit_before.setText("0")
    widget.pause_edit_after.setText("0")
    set_range(widget, 0, 2, 1)
    return widget


def set_range(widget, start, end, step):
    widget.range_start_edit.setText(str(start))
    widget.range_end_edit.setText(str(end))
    widget.range_step_edit.setText(str(step))


def run(widget, cycles=1000):
    """Run without waiting for the timer, for a number of values."""
    end = widget.count + cycles
    for _ in range(10 * cycles):
        if not widget.scan_timer.isActive() or widget.count >= end:
            return
        widget.pause()


def values(app):
    return [entry[2] for entry in app.log if entry[0] == "set"]


@pytest.mark.parametrize(
    "arguments, expected",
    [
        ((0, 1, 0.25), [0, 0.25, 0.5, 0.75, 1]),
        ((0, 0.3, 0.1), [0, 0.1, 0.2, 0.3]),
        ((0, 1, 0.4), [0, 0.4, 0.8]),  # never above the end
        ((2, 0, -1), [2, 1, 0]),
        ((5, 5, 1), [5]),
    ],
)
def test_range_values(arguments, expected):
    assert range_values(*arguments) == expected


@pytest.mark.parametrize(
    "arguments", [(0, 1, 0), (0, 1, -1), (1, 0, 1), (0, float("inf"), 1)]
)
def test_range_values_rejects(arguments):
    with pytest.raises(ValueError):
        range_values(*arguments)


def test_parse_values():
    assert parse_values("1, 2.5,-3") == [1, 2.5, -3]
    assert parse_values("1\n2\n3\n") == [1, 2, 3]
    for text in ("1, a", "nan"):
        with pytest.raises(ValueError):
            parse_values(text)


def test_scan_sets_every_value_before_it_is_measured(app):
    widget = make(app)
    widget.scan_button.click()
    assert not widget.scan_button.isEnabled() and widget.stop_button.isEnabled()
    assert not widget.instrument_drop.isEnabled()
    run(widget)
    assert app.log == [
        *[
            entry
            for value in (0, 1, 2)
            for entry in (("set", "psu.V", value), "trigger", "measure", "cycle")
        ],
        "finish",
    ]
    assert widget.progress_bar.value() == 100
    assert widget.continue_scan_button.isEnabled()
    assert not widget.stop_button.isEnabled()
    assert widget.instrument_drop.isEnabled()


def test_all_functions_are_optional(app):
    widget = make(
        app,
        actions={},
        get_measured_values_fxn=None,
        scan_cycle_fxn=None,
        finish_scan_fxn=None,
    )
    widget.new_scan()
    run(widget)
    assert values(app) == [0, 1, 2] and widget.scan_finished


@pytest.mark.parametrize("name", ["Trigger", "get_measured_values", "scan_cycle_fxn"])
def test_stop_during_a_function_is_not_overridden(app, name):
    widget = make(app)

    def stop():
        widget.stop_button.click()
        return [0]

    if name == "Trigger":
        widget.actions[name] = stop
    else:
        setattr(widget, name, stop)
    widget.new_scan()
    run(widget)
    assert values(app) == [0]
    assert not widget.scan_timer.isActive()
    assert widget.scan_button.isEnabled()


def test_new_scan_during_a_function_replaces_the_old_one(app):
    widget = make(app)

    def restart():
        widget.scan_cycle_fxn = None
        widget.stop_button.click()
        widget.scan_button.click()

    widget.scan_cycle_fxn = restart
    widget.new_scan()
    run(widget)
    assert values(app) == [0, 0, 1, 2]


def test_error_in_a_function_stops_the_scan(app, caplog):
    widget = make(app, scan_cycle_fxn=lambda: 1 / 0, finish_scan_fxn=lambda: 1 / 0)
    widget.new_scan()
    run(widget)
    assert "ZeroDivisionError" in caplog.text
    assert values(app) == [0] and widget.scan_button.isEnabled()


def test_continue_after_stop_uses_the_values_that_are_left(app):
    widget = make(app)
    widget.new_scan()
    run(widget, 1)
    widget.stop_button.click()
    app.log.clear()
    widget.continue_scan_button.click()
    run(widget)
    assert values(app) == [1, 2]


def test_continue_after_the_end_adds_values(app):
    widget = make(app)
    widget.new_scan()
    run(widget)
    app.log.clear()
    widget.use_list.setChecked(True)
    widget.list_edit.setText("7, 8")
    # as a function too, not only with the button, and more than once
    widget.continue_scan()
    run(widget)
    assert values(app) == [7, 8] and widget.number_of_values == 5
    widget.continue_scan()
    run(widget)
    assert widget.number_of_values == 7


def test_values_from_a_file(app, tmp_path):
    widget = make(app)
    widget.use_file.setChecked(True)
    file = tmp_path / "values.txt"
    file.write_text("3\n4\n")
    widget.values_file_edit.setText(str(file))
    widget.new_scan()
    run(widget)
    assert values(app) == [3, 4]


@pytest.mark.parametrize("which", ["empty", "text", "step", "no file", "missing file"])
def test_invalid_input_is_logged_and_keeps_the_last_scan(app, caplog, which):
    widget = make(app)
    widget.new_scan()
    run(widget)
    app.log.clear()
    if which in ("empty", "text"):
        widget.use_list.setChecked(True)
        widget.list_edit.setText("" if which == "empty" else "1, a")
    elif which == "step":
        set_range(widget, 0, 1, 0)
    else:
        widget.use_file.setChecked(True)
        widget.values_file_edit.setText("" if which == "no file" else "/no/such/file")
    widget.new_scan()
    assert "invalid values" in caplog.text
    assert app.log == [] and not widget.scan_timer.isActive()
    assert (widget.count, widget.val_list) == (3, [0, 1, 2])


def test_invalid_pause(app, caplog):
    widget = make(app)
    widget.pause_edit_after.setText("")
    widget.new_scan()
    run(widget)
    assert widget.scan_finished and "invalid pause" in caplog.text


def test_lists_only_parameters_that_can_be_set(app):
    widget = make(app)
    items = [widget.parameter_drop.itemText(i) for i in range(2)]
    assert items == ["V", "I"] and widget.parameter_drop.count() == 2
    assert widget.instrument_drop.count() == 1


def test_remote_instrument_that_connects_later(app, caplog):
    app.known = False
    widget = make(app)
    widget.update_scan_parameters()
    assert len(app.waiting) == 1 and widget.parameter_drop.count() == 0
    widget.new_scan()
    assert "select an instrument" in caplog.text and app.log == []
    app.known = True
    app.waiting[0]()
    assert widget.parameter_drop.count() == 2


class FakeRegressor:
    """Queries 100, 101, ... and records the measured values."""

    def __init__(self, x, y, step):
        self.x_measured, self.y_measured = np.array(x), np.array(y)

    def next_query_val(self):
        x = 100 + len(self.x_measured)
        self.x_measured = np.append(self.x_measured, x).reshape(-1, 1)

    def update_model(self, y):
        self.y_measured = np.append(self.y_measured, y).reshape(-1, 1)


@pytest.fixture
def gp_widget(app, monkeypatch):
    monkeypatch.setattr(module, "HAS_GP_FEATURES", True)
    monkeypatch.setattr(module, "regressor", FakeRegressor)
    widget = make(app, GP_option=True)
    set_range(widget, 0.5, 1.5, 0.1)
    widget.use_GP.setChecked(True)
    widget.GP_n_prescans_edit.setText("3")
    widget.GP_n_queries_edit.setText("2")
    return widget


def test_gp_scan(app, gp_widget):
    gp_widget.new_scan()
    run(gp_widget)
    assert values(app) == [0.5, 1, 1.5, 103, 104]
    # every measured value belongs to the value that was set
    GP = gp_widget.GP_regressor
    assert list(GP.y_measured.ravel()) == [x + 1 for x in values(app)]

    gp_widget.continue_scan()
    run(gp_widget)
    assert values(app)[5:] == [105, 106]
    gp_widget.new_scan()
    run(gp_widget)
    assert values(app)[7:] == [0.5, 1, 1.5, 103, 104]


@pytest.mark.parametrize("stop_after", [1, 3, 4])
def test_gp_scan_continues_after_stop(app, gp_widget, stop_after):
    gp_widget.new_scan()
    run(gp_widget, stop_after)
    gp_widget.stop_button.click()
    gp_widget.continue_scan()
    run(gp_widget)
    assert gp_widget.val_list == [0.5, 1, 1.5, 103, 104]
    assert len(gp_widget.GP_regressor.y_measured) == 5


@pytest.mark.parametrize(
    "edit, text",
    [("n_prescans", "1"), ("n_queries", ""), ("step", "0.001"), ("step", "0.9")],
)
def test_gp_scan_invalid_input(app, gp_widget, caplog, edit, text):
    getattr(gp_widget, f"GP_{edit}_edit").setText(text)
    gp_widget.new_scan()
    assert "invalid values" in caplog.text and app.log == []


def test_gp_scan_without_the_package(app, gp_widget, monkeypatch, caplog):
    monkeypatch.setattr(module, "HAS_GP_FEATURES", False)
    gp_widget.new_scan()
    assert "needs the package GPy" in caplog.text and app.log == []


class FakeModel:
    def __init__(self, std):
        self.std = std

    def predict(self, x):
        return np.ones_like(x), np.full_like(x, self.std)


@pytest.mark.parametrize("std", [0.0, 1.0])
def test_query_is_a_point_that_is_not_measured(std):
    GP = regressor.__new__(regressor)
    GP.model = FakeModel(std)
    GP.x_potential = np.linspace(0, 1, 5)
    GP.x_measured = np.array([0.0, 0.25, 0.5, 1.0])
    GP.delta = 0.01
    GP.next_query_val()
    assert GP.x_measured[-1] == 0.75
    GP.next_query_val()  # all are measured: any point, but no error
    assert len(GP.x_measured) == 6


def test_continue_does_not_change_to_another_parameter(app, caplog):
    widget = make(app)
    set_range(widget, 1, 4, 1)
    widget.new_scan()
    widget.button_stop_scan()
    sent = len(values(app))
    old = widget.scan_parameter
    widget.scan_parameter = "OTHER"
    widget.continue_scan()
    assert not widget.scanning and len(values(app)) == sent
    assert "can't continue" in caplog.text
    widget.scan_parameter = old
    widget.continue_scan()
    assert widget.scanning
    widget.button_stop_scan()
