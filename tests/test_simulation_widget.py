"""The fault tab: SimulationWidget triggers, lists and clears faults in dummy mode."""

import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QComboBox, QLineEdit

import hardware_control as hc
from hardware_control.gui.widgets.simulation import SimulationWidget
from hardware_control.simulation import ManualClock
from hardware_control.simulation.app_simulation import AppSimulation

DUMMY_TEXT = "The simulation works only in dummy mode (--dummy)."


@pytest.fixture(scope="module")
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    yield QApplication.instance() or QApplication([])


def fake_app(dummy=True, instruments=()):
    app = MagicMock()
    app.dummy = dummy
    app.simulation = AppSimulation(SimpleNamespace(dummy=dummy))
    app.simulation.clock = ManualClock()
    supply = hc.Instrument("supply")
    supply._dummy = dummy
    supply.add_parameter("V", "V?", "V {}", dummy_return="0", type=float)
    app.simulation.add(supply)
    for instrument in instruments:
        instrument._dummy = dummy
        app.simulation.add(instrument)
    return app


def tree_faults(widget):
    result = {}
    for i in range(widget.faults.topLevelItemCount()):
        item = widget.faults.topLevelItem(i)
        result[item.text(0)] = [item.child(j).text(0) for j in range(item.childCount())]
    return result


def test_lists_instruments_and_faults(qapp):
    widget = SimulationWidget(fake_app())
    faults = tree_faults(widget)
    assert faults["supply"] == [
        "offline",
        "not_responding",
        "frozen",
        "offset",
        "drift",
        "refuse_set",
    ]


def test_choice_parameter_is_a_combo_box(qapp):
    widget = SimulationWidget(fake_app())
    widget.select("supply", "frozen")
    field = widget.fields["parameter"]
    assert isinstance(field, QComboBox)
    assert [field.itemText(i) for i in range(field.count())] == ["V"]


def test_trigger_without_parameters(qapp):
    app = fake_app()
    widget = SimulationWidget(app)
    widget.select("supply", "offline")
    assert widget.fields == {}
    assert widget.trigger() == 1
    assert [row["fault"] for row in app.simulation.active()] == ["offline"]
    assert "Fault 1 started" in widget.message.text()


def test_typed_value_is_converted(qapp):
    app = fake_app()
    widget = SimulationWidget(app)
    widget.select("supply", "offset")
    assert isinstance(widget.fields["value"], QLineEdit)
    widget.fields["value"].setText("1.5")
    widget.trigger()
    assert app.simulation.active()[0]["parameters"] == {"parameter": "V", "value": 1.5}


def test_wrong_value_shows_the_error(qapp):
    app = fake_app()
    widget = SimulationWidget(app)
    widget.select("supply", "offset")
    widget.fields["value"].setText("abc")
    assert widget.trigger() is None
    assert "value" in widget.message.text()
    assert app.simulation.active() == []


def test_the_button_triggers_the_selected_fault(qapp):
    app = fake_app()
    widget = SimulationWidget(app)
    widget.faults.setCurrentItem(widget.faults.topLevelItem(0).child(0))
    widget.trigger_button.click()
    assert [row["fault"] for row in app.simulation.active()] == ["offline"]


def test_nothing_selected(qapp):
    widget = SimulationWidget(fake_app())
    assert not widget.trigger_button.isEnabled()
    assert widget.trigger() is None


def test_outside_dummy_mode(qapp):
    widget = SimulationWidget(fake_app(dummy=False))
    assert widget.faults is None
    assert widget.message.text() == DUMMY_TEXT


def test_exported():
    assert hc.gui.SimulationWidget is SimulationWidget
    assert hc.gui.widgets.SimulationWidget is SimulationWidget


def active_rows(widget):
    table = widget.active
    return [
        [table.item(r, c).text() for c in range(4)] for r in range(table.rowCount())
    ]


def test_active_faults_are_listed(qapp):
    app = fake_app()
    widget = SimulationWidget(app)
    app.simulation.trigger("supply", "offline")
    app.simulation.trigger("supply", "offset", parameter="V", value=1)
    widget.refresh()
    assert active_rows(widget) == [
        ["1", "supply", "offline", ""],
        ["2", "supply", "offset", "parameter=V value=1.0"],
    ]


def test_trigger_shows_the_fault_at_once(qapp):
    widget = SimulationWidget(fake_app())
    widget.select("supply", "offline")
    widget.trigger()
    assert active_rows(widget) == [["1", "supply", "offline", ""]]


def test_clear_one(qapp):
    app = fake_app()
    widget = SimulationWidget(app)
    app.simulation.trigger("supply", "offline")
    app.simulation.trigger("supply", "not_responding")
    widget.refresh()
    widget.active.cellWidget(0, 4).click()
    assert [row["fault"] for row in app.simulation.active()] == ["not_responding"]
    assert active_rows(widget) == [["2", "supply", "not_responding", ""]]


def test_clear_all(qapp):
    app = fake_app()
    widget = SimulationWidget(app)
    app.simulation.trigger("supply", "offline")
    app.simulation.trigger("supply", "not_responding")
    widget.refresh()
    widget.clear_all_button.click()
    assert app.simulation.active() == []
    assert active_rows(widget) == []


def test_a_fault_cleared_elsewhere_disappears(qapp):
    # e.g. by sim.clear() in the Python tab, or ended by its simulator
    app = fake_app()
    widget = SimulationWidget(app)
    fault = app.simulation.trigger("supply", "offline")
    widget.refresh()
    app.simulation.clear(fault)
    widget.refresh()
    assert active_rows(widget) == []


def test_table_rebuilt_only_on_change(qapp):
    # so that a selection in it stays
    app = fake_app()
    widget = SimulationWidget(app)
    app.simulation.trigger("supply", "offline")
    widget.refresh()
    item = widget.active.item(0, 0)
    widget.refresh()
    assert widget.active.item(0, 0) is item


def test_failing_refresh_is_logged_once(qapp, caplog):
    app = fake_app()
    widget = SimulationWidget(app)
    app.simulation.active = MagicMock(side_effect=RuntimeError("broken"))
    widget._refresh()
    widget._refresh()
    errors = [r for r in caplog.records if "broken" in r.getMessage() or r.exc_info]
    assert len(errors) == 1


def test_refreshed_only_while_visible(qapp):
    widget = SimulationWidget(fake_app())
    assert not widget.timer.isActive()
    widget.show()
    assert widget.timer.isActive()
    widget.hide()
    assert not widget.timer.isActive()


def test_a_failing_simulation_does_not_stop_the_widget(qapp):
    app = fake_app()
    app.simulation.active = MagicMock(side_effect=RuntimeError("broken"))
    widget = SimulationWidget(app)
    assert widget.faults is not None
