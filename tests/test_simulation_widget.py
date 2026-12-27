"""The fault tab: SimulationWidget triggers, lists and clears faults in dummy mode."""

import os
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from PyQt6.QtWidgets import QApplication, QComboBox, QLineEdit

import hardware_control as hc
from hardware_control.gui.widgets.simulation import SimulationWidget
from hardware_control.simulation import Fault, ManualClock, Simulator, World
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


class PumpSimulator(Simulator):
    settings = {"trip_time": 1.0, "load": {}}


class Pump(hc.Instrument):
    simulator = PumpSimulator


def pump_app():
    pump = Pump("pump")
    pump.add_parameter("P", "P?", "P {}", dummy_return="0", type=float)
    return fake_app(instruments=[pump])


def test_settings_are_shown(qapp):
    widget = SimulationWidget(pump_app())
    widget.select("pump", "offline")
    assert {name: f.text() for name, f in widget.settings.items()} == {
        "trip_time": "1.0",
        "load": "{}",
    }


def test_settings_of_the_selected_instrument(qapp):
    widget = SimulationWidget(pump_app())
    widget.faults.setCurrentItem(widget.faults.topLevelItem(1))
    assert set(widget.settings) == {"trip_time", "load"}


def test_apply_changes_a_setting(qapp):
    app = pump_app()
    widget = SimulationWidget(app)
    widget.select("pump", "offline")
    widget.settings["trip_time"].setText("2.5")
    widget.settings["load"].setText("{0: 5e6}")
    widget.apply_button.click()
    assert app.simulation.settings("pump") == {"trip_time": 2.5, "load": {0: 5e6}}
    assert "pump" in widget.message.text()


def test_not_a_literal_shows_the_error(qapp):
    app = pump_app()
    widget = SimulationWidget(app)
    widget.select("pump", "offline")
    widget.settings["trip_time"].setText("2.5")
    widget.settings["load"].setText("{0: lots}")
    widget.apply_settings()
    assert "load" in widget.message.text()
    # nothing changed
    assert app.simulation.settings("pump")["trip_time"] == 1.0


def test_without_a_simulator(qapp):
    widget = SimulationWidget(pump_app())
    widget.select("supply", "offline")
    assert widget.settings == {}
    assert not widget.apply_button.isEnabled()
    assert "no simulator" in widget.settings_note.text()


def test_only_changed_settings_are_sent(qapp):
    # a value whose repr is no literal, e.g. of numpy, does not block the others
    import numpy as np

    app = pump_app()
    app.simulation.settings("pump", trip_time=np.float64(1.0))
    widget = SimulationWidget(app)
    widget.select("pump", "offline")
    widget.settings["load"].setText("{1: 2.0}")
    widget.apply_settings()
    assert app.simulation.settings("pump")["load"] == {1: 2.0}


def test_apply_without_a_change(qapp):
    widget = SimulationWidget(pump_app())
    widget.select("pump", "offline")
    widget.apply_settings()
    assert widget.message.text() == "No setting was changed"


class BrokenSimulator(Simulator):
    settings = {"trip_time": 1.0}
    faults = {"boom": hc.simulation.Fault("Fails to start.")}

    def start_boom(self, fault_id, now):
        raise KeyError("no such channel")

    def update_settings(self, now, **values):
        raise TypeError("cannot take it")


class Broken(hc.Instrument):
    simulator = BrokenSimulator


def broken_app():
    broken = Broken("broken")
    broken.add_parameter("P", "P?", "P {}", dummy_return="0", type=float)
    return fake_app(instruments=[broken])


def test_an_error_of_a_simulator_in_trigger_is_shown(qapp, caplog):
    widget = SimulationWidget(broken_app())
    widget.select("broken", "boom")
    assert widget.trigger() is None
    assert "KeyError" in widget.message.text()
    assert "no such channel" in widget.message.text()
    assert any(r.exc_info for r in caplog.records)


def test_an_error_of_a_simulator_in_apply_is_shown(qapp):
    widget = SimulationWidget(broken_app())
    widget.select("broken", "boom")
    widget.settings["trip_time"].setText("2.0")
    widget.apply_settings()
    assert "TypeError: cannot take it" in widget.message.text()


def test_an_error_in_reading_the_settings_is_shown(qapp):
    app = broken_app()
    widget = SimulationWidget(app)
    app.simulation.settings = MagicMock(side_effect=RuntimeError("gone"))
    widget.select("broken", "boom")
    assert "RuntimeError: gone" in widget.settings_note.text()
    assert not widget.apply_button.isEnabled()


def test_an_error_in_clear_is_shown(qapp):
    app = fake_app()
    widget = SimulationWidget(app)
    app.simulation.clear = MagicMock(side_effect=RuntimeError("stuck"))
    widget.clear(None)
    assert "RuntimeError: stuck" in widget.message.text()


def test_trigger_with_a_failing_refresh_returns_the_id(qapp, caplog):
    app = fake_app()
    widget = SimulationWidget(app)
    app.simulation.active = MagicMock(side_effect=RuntimeError("broken"))
    widget.select("supply", "offline")
    assert widget.trigger() == 1
    widget.clear(1)
    assert len([r for r in caplog.records if r.exc_info]) == 1


class LeakWorld(World):
    faults = {"leak": Fault("air leaks in", mbar=float)}

    def __init__(self, app):
        super().__init__(app)
        self.leak = 0.0

    def start_leak(self, fault_id, now, mbar):
        self.leak += mbar

    def stop_leak(self, fault_id, now, mbar):
        self.leak -= mbar

    def state(self):
        return {"leak (mbar)": self.leak}


def test_the_world_shows_its_state(qapp):
    app = fake_app()
    app.simulation.world = LeakWorld(app)
    widget = SimulationWidget(app)
    widget.select("world", "leak")
    assert "leak (mbar): 0.0" in widget.settings_note.text()
    assert "no instrument" not in widget.settings_note.text()
    assert widget.settings == {}
    assert not widget.apply_button.isEnabled()
    widget.fields["mbar"].setText("2e-05")
    widget.trigger_button.click()
    assert "leak (mbar): 2e-05" in widget.settings_note.text()
