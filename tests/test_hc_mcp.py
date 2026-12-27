"""Tests for the MCP server, connected to it like an MCP client would be."""

import asyncio
import json

import pytest

pytest.importorskip("mcp")

from mcp import Client

from hardware_control.base.messages import Command, Set
from hardware_control.base.parameter import Parameter
from hardware_control.cli.hc_mcp import create_server
from test_remote import FakeApp
from test_remote_simulation import make_app


class DirectClient:
    """Pass requests directly to an App instead of going through a socket."""

    def __init__(self, app, token=None):
        self.app = app
        self.token = token

    def request(self, **kwargs):
        response = self.app._process_ipc_command({**kwargs, "token": self.token})
        self.app.answer()
        return response

    def get_access_info(self):
        return self.request(command="access_info")

    def list_instruments(self):
        return self.request(command="list_instruments")

    def list_parameters(self, instrument):
        return self.request(command="list_parameters", instrument=instrument)

    def get_parameters(self, queries):
        return self.request(command="get_parameters", queries=queries)

    def set_parameters(self, updates):
        return self.request(command="set_parameters", updates=updates)

    def call_commands(self, commands):
        return self.request(command="call_commands", commands=commands)

    def list_faults(self):
        return self.request(command="list_faults")

    def trigger_fault(self, instrument, fault, parameters=None):
        return self.request(
            command="trigger_fault",
            instrument=instrument,
            fault=fault,
            parameters=parameters or {},
        )

    def clear_faults(self, fault_id=None):
        fields = {} if fault_id is None else {"id": fault_id}
        return self.request(command="clear_faults", **fields)

    def get_simulation(self, instrument):
        return self.request(command="get_simulation", instrument=instrument)

    def set_simulation(self, instrument, settings):
        return self.request(
            command="set_simulation", instrument=instrument, settings=settings
        )


@pytest.fixture
def app(tmp_path):
    return FakeApp(directory=tmp_path)


def run(app, function, token=None):
    async def main():
        async with Client(create_server(DirectClient(app, token))) as client:
            return await function(client)

    return asyncio.run(main())


def tool_names(app):
    async def function(client):
        return [tool.name for tool in (await client.list_tools()).tools]

    return run(app, function)


def call(app, name, arguments=None, token=None):
    async def function(client):
        return await client.call_tool(name, arguments or {})

    return run(app, function, token)


SET = {"updates": [{"instrument": "PSU", "parameter": "V_SET", "value": 1.5}]}
GET = {"queries": [{"instrument": "PSU", "parameter": "V_READ"}]}
CALL = {"commands": [{"instrument": "PSU", "command": "ON"}]}


def test_tools_follow_the_access_mode(app):
    assert tool_names(app) == ["get_access_status"]
    app.remote_access.configure("read-only")
    assert "get_parameters" in tool_names(app)
    assert "set_parameters" not in tool_names(app)
    app.remote_access.configure("full")
    assert {"set_parameters", "call_commands"} <= set(tool_names(app))


def test_status_works_when_off(app):
    result = call(app, "get_access_status")
    assert not result.is_error
    assert result.structured_content["data"]["access_mode"] == "off"


def test_off_is_refused_by_the_app(app):
    result = call(app, "get_parameters", GET)
    assert result.is_error
    assert "off" in result.structured_content["message"]


def test_read_only_refuses_writes(app):
    app.remote_access.configure("read-only")
    for name, arguments in [("set_parameters", SET), ("call_commands", CALL)]:
        result = call(app, name, arguments)
        assert result.is_error
        assert "read-only" in result.structured_content["message"]
    assert app.zmq_publisher.messages == []


def test_read_returns_json(app):
    app.remote_access.configure("read-only")
    app._data["PSU"]["V_READ"]["read_value"] = "3"
    result = call(app, "get_parameters", GET)
    assert not result.is_error
    assert json.loads(result.content[0].text)["data"][0]["value"] == "3"


def test_large_arrays_are_described(app):
    app.remote_access.configure("read-only")
    app._data["PSU"]["V_READ"]["read_value"] = [0.5] * 1000
    result = call(app, "get_parameters", GET)
    for data in (result.structured_content, json.loads(result.content[0].text)):
        assert data["data"][0]["value"] == "array of float, shape 1000"


def test_full_control(app):
    app.remote_access.configure("full")
    assert not call(app, "set_parameters", SET).is_error
    assert not call(app, "call_commands", CALL).is_error
    assert app.zmq_publisher.messages == [
        ("PSU", Set("V_SET", 1.5, 1, 1, True)),
        ("PSU", Command("ON", 1, [], 2)),
    ]


def test_failed_entry_is_an_error(app):
    app.remote_access.configure("full")
    bad = {"updates": [{"instrument": "PSU", "parameter": "V_READ", "value": 1}]}
    assert call(app, "set_parameters", bad).is_error


def test_token(app):
    app.remote_access.configure("full", token="secret")
    assert tool_names(app) == ["get_access_status"]
    assert call(app, "set_parameters", SET).is_error
    assert not call(app, "set_parameters", SET, token="secret").is_error


def test_unknown_tool(app):
    app.remote_access.configure("full")
    assert call(app, "nope").is_error


def test_command_with_arguments_and_units(app):
    app.remote_access.configure("full")
    app._data["PSU"]["__capabilities__"]["arguments"] = {
        "ON": {"channel": Parameter(int, minimum=1, maximum=2)}
    }
    result = call(app, "list_parameters", {"instrument": "PSU"})
    assert result.structured_content["commands"]["ON"]["channel"]["maximum"] == 2

    def on(*args):
        entry = {"instrument": "PSU", "command": "ON", "args": args}
        return call(app, "call_commands", {"commands": [entry]})

    assert not on(1).is_error
    assert on(3).is_error
    assert app.zmq_publisher.messages == [("PSU", Command("ON", 1, [1], 1))]


SIMULATION_TOOLS = {
    "list_faults",
    "trigger_fault",
    "clear_faults",
    "get_simulation",
    "set_simulation",
}


def tools(app):
    async def function(client):
        return {tool.name: tool for tool in (await client.list_tools()).tools}

    return run(app, function)


def sim_app(tmp_path, dummy=True, mode="full"):
    app = make_app(tmp_path, dummy=dummy, mode=mode)
    return app


def test_simulation_tools_only_in_dummy_mode_with_full_access(tmp_path):
    assert SIMULATION_TOOLS <= set(tools(sim_app(tmp_path)))
    assert not SIMULATION_TOOLS & set(tools(sim_app(tmp_path, mode="read-only")))
    assert not SIMULATION_TOOLS & set(tools(sim_app(tmp_path, dummy=False)))
    assert not SIMULATION_TOOLS & set(tools(sim_app(tmp_path, mode="off")))


def test_write_tools_say_whether_the_hardware_is_real(tmp_path):
    real = tools(sim_app(tmp_path, dummy=False))
    dummy = tools(sim_app(tmp_path))
    for name in ("set_parameters", "call_commands"):
        assert "real hardware" in real[name].description
        assert "real hardware" not in dummy[name].description
        assert "dummy mode" in dummy[name].description


def test_access_status_mentions_dummy_mode(tmp_path):
    tool = tools(sim_app(tmp_path))["get_access_status"]
    assert "dummy mode" in tool.description
    result = call(sim_app(tmp_path), "get_access_status")
    assert result.structured_content["data"]["dummy"] is True


def test_simulation_through_the_tools(tmp_path):
    app = sim_app(tmp_path)
    faults = call(app, "list_faults").structured_content["data"]
    assert ("pump", "leak") in {(row["instrument"], row["fault"]) for row in faults}
    leak = {"instrument": "pump", "fault": "leak", "parameters": {"rate": 0.5}}
    result = call(app, "trigger_fault", leak)
    assert not result.is_error
    assert result.structured_content["data"] == {"id": 1}
    load = {"instrument": "pump", "settings": {"load": "{0: 5e6}"}}
    assert not call(app, "set_simulation", load).is_error
    data = call(app, "get_simulation", {"instrument": "pump"}).structured_content
    assert data["data"]["active"][0]["fault"] == "leak"
    assert app.simulation.settings("pump")["load"] == {0: 5e6}
    assert not call(app, "clear_faults", {"id": 1}).is_error
    assert app.simulation.active() == []


def test_clear_all_through_the_tool(tmp_path):
    app = sim_app(tmp_path)
    app.simulation.trigger("pump", "offline")
    assert not call(app, "clear_faults").is_error
    assert app.simulation.active() == []


def test_a_failed_trigger_is_an_error(tmp_path):
    result = call(
        sim_app(tmp_path), "trigger_fault", {"instrument": "pump", "fault": "lek"}
    )
    assert result.is_error
