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
