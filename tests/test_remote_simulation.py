"""hc-query and hc-mcp reach the simulation only in dummy mode with full access."""

import datetime
import json

import pytest

import hardware_control as hc
from hardware_control.base.parameter import to_json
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
    assert data == {
        "settings": None,
        "settings_text": None,
        "state": {},
        "active": [],
    }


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


@pytest.mark.parametrize(
    "arguments, code, expected",
    [
        ("faults", 0, "rate: float"),
        ("faults --format json", 0, '"rate": "float"'),
        ("trigger pump leak rate=0.5", 0, "Id"),
        ("trigger pump offline --format json", 0, '"id": 1'),
        ("trigger pump lek", 1, "lek"),
        ("trigger pump leak rate", 1, "Expected KEY=VALUE"),
        ("clear", 0, "all"),
        ("clear 7", 1, "no fault with the id 7"),
        ("simulation pump", 0, "trip_time"),
        ("simulation pump", 0, "pressure"),
        ("simulation pump trip_time=2.5", 0, "2.5"),
        ("simulation pump load={0:5e6}", 0, "{0: 5000000.0}"),
        ("simulation nope", 1, "no instrument 'nope'"),
    ],
)
def test_hc_query(monkeypatch, capsys, tmp_path, arguments, code, expected):
    output = run_hc_query(monkeypatch, capsys, make_app(tmp_path), arguments, code)
    assert expected in output


def run_hc_query(monkeypatch, capsys, app, arguments, code):
    import sys

    from hardware_control.cli import hc_query
    from hardware_control.remote import HardwareControlClient

    class Client(HardwareControlClient):
        def __init__(self, **kwargs):
            pass

        def _send_request(self, request, extra_timeout=0):
            # through JSON, as over the socket
            reply = json.dumps(app._process_ipc_command(request), default=to_json)
            return json.loads(reply)

        def close(self):
            pass

    monkeypatch.setattr(hc_query, "HardwareControlClient", Client)
    info = {"ipc_address": "", "pid": 1, "app_name": "test"}
    monkeypatch.setattr(hc_query, "discover_app", lambda *a: info)
    monkeypatch.setattr(sys, "argv", ["hc-query", *arguments.split()])
    monkeypatch.setenv("COLUMNS", "200")
    assert hc_query.main() == code
    output = capsys.readouterr()
    return output.out + output.err


def test_hc_query_clear_one(monkeypatch, capsys, tmp_path):
    app = make_app(tmp_path)
    app.simulation.trigger("pump", "offline")
    app.simulation.trigger("pump", "not_responding")
    run_hc_query(monkeypatch, capsys, app, "clear 1", 0)
    assert [row["id"] for row in app.simulation.active()] == [2]


def test_hc_query_simulation_shows_active_faults(monkeypatch, capsys, tmp_path):
    app = make_app(tmp_path)
    app.simulation.trigger("pump", "leak", rate=2)
    output = run_hc_query(monkeypatch, capsys, app, "simulation pump", 0)
    assert "leak rate=2.0" in output


def test_hc_query_refused_with_read_only_access(monkeypatch, capsys, tmp_path):
    app = make_app(tmp_path, mode=AccessMode.READ_ONLY)
    output = run_hc_query(monkeypatch, capsys, app, "faults", 1)
    assert "full remote access" in output


def test_parse_assignments():
    from hardware_control.cli.hc_query import parse_assignments

    assert parse_assignments(["a=1", "b={0: 5}", "c=x=y"]) == {
        "a": "1",
        "b": "{0: 5}",
        "c": "x=y",
    }
    with pytest.raises(ValueError, match="KEY=VALUE"):
        parse_assignments(["a"])


def test_settings_also_as_python_text(tmp_path):
    app = make_app(tmp_path)
    app.simulation.settings("pump", load={0: 5e6})
    for command, fields in [
        ("get_simulation", {}),
        ("set_simulation", {"settings": {"trip_time": 2}}),
    ]:
        data = request(app, command, instrument="pump", **fields)["data"]
        assert data["settings_text"]["load"] == "{0: 5000000.0}"
        assert data["settings_text"]["name"] == "'pump'"


@pytest.mark.parametrize("fault_id", [True, 1.9, 1.0, "1.0", ""])
def test_clear_takes_only_whole_numbers(tmp_path, fault_id):
    app = make_app(tmp_path)
    app.simulation.trigger("pump", "offline")
    response = request(app, "clear_faults", id=fault_id)
    assert response["status"] == "error"
    assert "no fault with the id" in response["message"]
    assert len(app.simulation.active()) == 1


@pytest.mark.parametrize(
    ("command", "fields", "logged"),
    [
        (
            "trigger_fault",
            {"instrument": "pump", "fault": "leak", "parameters": {"rate": 1}},
            "trigger_fault pump leak {'rate': 1}: id 1",
        ),
        ("clear_faults", {}, "clear_faults all"),
        (
            "set_simulation",
            {"instrument": "pump", "settings": {"trip_time": 2}},
            "set_simulation pump {'trip_time': 2}",
        ),
        (
            "trigger_fault",
            {"instrument": "pump", "fault": "lek"},
            "trigger_fault pump lek {}: refused",
        ),
    ],
)
def test_remote_changes_of_the_simulation_are_logged(
    tmp_path, caplog, command, fields, logged
):
    caplog.set_level("INFO", logger="hardware_control.base.App")
    request(make_app(tmp_path), command, **fields)
    assert any(logged in record.getMessage() for record in caplog.records)


def test_reading_the_simulation_is_not_logged(tmp_path, caplog):
    caplog.set_level("INFO", logger="hardware_control.base.App")
    request(make_app(tmp_path), "get_simulation", instrument="pump")
    request(make_app(tmp_path), "list_faults")
    assert not [r for r in caplog.records if "Remote request" in r.getMessage()]
