"""hc-query and hc-mcp reach the simulation only in dummy mode with full access."""

import datetime

import pytest

import hardware_control as hc
from hardware_control.base.remote_access import AccessMode
from hardware_control.simulation import Fault, ManualClock, Simulator
from hardware_control.simulation.app_simulation import AppSimulation
from fake_app import FakeApp


class PumpSimulator(Simulator):
    settings = {"trip_time": 1.0, "load": {}, "name": "pump"}
    faults = {
        "boom": Fault("Fails with an error of the simulator."),
        "leak": Fault("A leak.", rate=float),
    }

    def start_boom(self, fault_id, now):
        raise TypeError("broken simulator")

    def start_leak(self, fault_id, now, rate):
        pass

    def state(self):
        return {"pressure": 1e-6}


class Pump(hc.Instrument):
    simulator = PumpSimulator


def make_app(tmp_path, dummy=True, mode=AccessMode.FULL):
    app = FakeApp(dummy=dummy, directory=tmp_path)
    app.remote_access.configure(mode)
    app.birth_time = datetime.datetime.now(datetime.UTC)
    app.simulation = AppSimulation(app)
    app.simulation.clock = ManualClock()
    pump = Pump("pump")
    pump._dummy = dummy
    pump.add_parameter("P", "P?", "P {}", dummy_return="0", type=float)
    app.simulation.add(pump)
    return app


def request(app, command, **fields):
    return app._process_ipc_command({"command": command, **fields})


def test_list_faults(tmp_path):
    response = request(make_app(tmp_path), "list_faults")
    assert response["status"] == "success"
    rows = {(row["instrument"], row["fault"]): row for row in response["data"]}
    assert rows["pump", "leak"]["parameters"] == {"rate": "float"}
    assert rows["pump", "offline"]["description"]


def test_trigger_and_clear(tmp_path):
    app = make_app(tmp_path)
    response = request(
        app,
        "trigger_fault",
        instrument="pump",
        fault="leak",
        parameters={"rate": "0.5"},
    )
    assert response["status"] == "success"
    assert response["data"] == {"id": 1}
    assert app.simulation.active()[0]["parameters"] == {"rate": 0.5}
    # a text id, as hc-query sends it
    assert request(app, "clear_faults", id="1")["data"] == {"cleared": 1}
    assert app.simulation.active() == []


def test_clear_all(tmp_path):
    app = make_app(tmp_path)
    app.simulation.trigger("pump", "offline")
    app.simulation.trigger("pump", "not_responding")
    assert request(app, "clear_faults")["data"] == {"cleared": "all"}
    assert app.simulation.active() == []


@pytest.mark.parametrize("fault_id", [99, "x"])
def test_clear_a_wrong_id(tmp_path, fault_id):
    response = request(make_app(tmp_path), "clear_faults", id=fault_id)
    assert response["status"] == "error"
    assert str(fault_id) in response["message"]


def test_a_wrong_fault_is_an_error(tmp_path):
    response = request(
        make_app(tmp_path), "trigger_fault", instrument="pump", fault="lek"
    )
    assert response["status"] == "error"
    assert "lek" in response["message"]


def test_an_error_of_a_simulator_is_an_error_response(tmp_path):
    response = request(
        make_app(tmp_path), "trigger_fault", instrument="pump", fault="boom"
    )
    assert response["status"] == "error"
    assert "TypeError: broken simulator" in response["message"]


def test_get_simulation(tmp_path):
    app = make_app(tmp_path)
    app.simulation.trigger("pump", "offline")
    data = request(app, "get_simulation", instrument="pump")["data"]
    assert data["settings"] == {"trip_time": 1.0, "load": {}, "name": "pump"}
    assert data["state"] == {"pressure": 1e-6}
    assert [row["fault"] for row in data["active"]] == ["offline"]


def test_get_simulation_without_a_simulator(tmp_path):
    app = make_app(tmp_path)
    plain = hc.Instrument("plain")
    plain._dummy = True
    app.simulation.add(plain)
    data = request(app, "get_simulation", instrument="plain")["data"]
    assert data == {"settings": None, "state": {}, "active": []}


def test_set_simulation_reads_python_values_from_text(tmp_path):
    app = make_app(tmp_path)
    response = request(
        app,
        "set_simulation",
        instrument="pump",
        settings={"load": "{0: 5e6}", "trip_time": "2.5", "name": "big pump"},
    )
    assert response["status"] == "success"
    assert response["data"]["settings"] == {
        "trip_time": 2.5,
        "load": {0: 5e6},
        "name": "big pump",
    }


def test_set_simulation_takes_json_values(tmp_path):
    app = make_app(tmp_path)
    request(app, "set_simulation", instrument="pump", settings={"trip_time": 3})
    assert app.simulation.settings("pump")["trip_time"] == 3


def test_set_simulation_with_no_literal(tmp_path):
    app = make_app(tmp_path)
    response = request(
        app, "set_simulation", instrument="pump", settings={"load": "{0: lots}"}
    )
    assert response["status"] == "error"
    assert "load" in response["message"]
    assert app.simulation.settings("pump")["load"] == {}


COMMANDS = [
    ("list_faults", {}),
    ("trigger_fault", {"instrument": "pump", "fault": "offline"}),
    ("clear_faults", {}),
    ("get_simulation", {"instrument": "pump"}),
    ("set_simulation", {"instrument": "pump", "settings": {"trip_time": 2}}),
]


@pytest.mark.parametrize(("command", "fields"), COMMANDS)
def test_refused_with_read_only_access(tmp_path, command, fields):
    app = make_app(tmp_path, mode=AccessMode.READ_ONLY)
    response = request(app, command, **fields)
    assert response["status"] == "error"
    assert "full remote access" in response["message"]
    assert app.simulation.active() == []


@pytest.mark.parametrize(("command", "fields"), COMMANDS)
def test_refused_outside_dummy_mode(tmp_path, command, fields):
    app = make_app(tmp_path, dummy=False)
    response = request(app, command, **fields)
    assert response["status"] == "error"
    assert "dummy mode" in response["message"]


@pytest.mark.parametrize("dummy", [True, False])
def test_access_and_app_info_say_whether_dummy(tmp_path, dummy):
    app = make_app(tmp_path, dummy=dummy)
    assert request(app, "access_info")["data"]["dummy"] is dummy
    assert request(app, "app_info")["data"]["dummy"] is dummy


def test_set_simulation_with_an_unknown_setting(tmp_path):
    response = request(
        make_app(tmp_path), "set_simulation", instrument="pump", settings={"lod": "x"}
    )
    assert "no setting 'lod'" in response["message"]
