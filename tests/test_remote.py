"""Tests for the remote access interface of the App and the client."""

import datetime
import inspect
import itertools
import json
import socket
import sys
import threading
import time

import pytest
import zmq

from hardware_control.base.App import App
from hardware_control.base.hooks import call_hooks, call_hooks_traced, Ramp
from hardware_control.base.Instrument import Instrument
from hardware_control.base.messages import Command, Set, decode
from hardware_control.base.parameter import Parameter
from hardware_control.base.remote_access import RemoteAccess
from hardware_control.base.result import Result, Status
from hardware_control.base.ZMQRemoteAdapter import ZMQSingleInstrument
from hardware_control.cli import hc_query
from hardware_control.remote import formatters, HardwareControlClient


class Publisher:
    """Record the messages that the App sends to the instruments."""

    closed = False

    def __init__(self):
        self.messages = []

    def send_multipart(self, parts, copy):
        name = parts[0].removesuffix(b"\x00").decode()
        self.messages.append((name, decode(parts[1:])))


class FakeApp:
    """Use the App methods without a QApplication and ZMQ sockets."""

    app_name = "fake"
    WRITE_COMMANDS = App.WRITE_COMMANDS

    def __getattr__(self, name):
        method = inspect.getattr_static(App, name)
        return method.__get__(self, type(self))

    def __init__(self, dummy=False, directory=None):
        self.dummy = dummy
        self.remote_access = RemoteAccess(self.app_name, directory)
        self.zmq_publisher = Publisher()
        self.stop_threads_event = threading.Event()
        self.continuous_commands = set()
        self._unknown_parameters = {}
        self._numbers = itertools.count(1)
        self._requests = {}
        self._waiting_replies = []
        self._handling_value = False
        self._remote_instruments = {}
        self._online_states = {"PSU": True}
        self._data = {"PSU": self._instrument()}

    @staticmethod
    def _instrument():
        def parameter():
            return {
                "read_value": None,
                "set_value": None,
                "post_read_hooks": [],
                "pre_set_hooks": [],
                "widgets": [],
            }

        return {
            "__capabilities__": {
                "read_parameters": ["V_READ", "V_SET", "ONLINE"],
                "set_parameters": ["V_SET"],
                "commands": ["ON"],
            },
            "V_READ": parameter(),
            "V_SET": parameter(),
            "ONLINE": parameter(),
            "ON": {"pre_call_hooks": [], "widgets": []},
            "IGNORE": False,
        }

    def answer(self, status=Status.DONE, message=""):
        """Answer everything that was sent, like the instruments would."""
        for number in list(self._requests):
            self._handle_answer(number, status, message)

    def set_one(self, parameter="V_SET", value="1", instrument="PSU", **answer):
        update = {"instrument": instrument, "parameter": parameter, "value": value}
        result = self._handle_set_parameters([update])["data"][0]
        self.answer(**answer)
        return result


def test_set_success():
    app = FakeApp()
    assert app.set_one()["status"] == "success"
    assert app.zmq_publisher.messages == [("PSU", Set("V_SET", "1", 1, 1, True))]
    assert app._data["PSU"]["V_SET"]["set_value"] == "1"


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        ({"instrument": "NOPE"}, "Unknown instrument"),
        ({"parameter": "NOPE"}, "Unknown parameter"),
        ({"parameter": "__capabilities__"}, "Unknown parameter"),
        ({"parameter": "IGNORE"}, "Unknown parameter"),
        ({"parameter": "V_READ"}, "read-only"),
        ({"parameter": "ON"}, "is a command"),
        ({"value": ""}, "empty"),
        ({"value": 2**70}, "cannot send"),
    ],
)
def test_set_rejected_without_sending(kwargs, reason):
    app = FakeApp()
    result = app.set_one(**kwargs)
    assert result["status"] == "error"
    assert reason in result["error"]
    assert app.zmq_publisher.messages == []


@pytest.mark.parametrize(
    "status, expected",
    [
        (Status.REJECTED, "error"),
        (Status.FAILED, "error"),
        (Status.NO_ANSWER, "error"),
        (Status.REPLACED, "replaced"),
    ],
)
def test_result_of_the_instrument_is_the_reply(status, expected):
    app = FakeApp()
    result = app.set_one(status=status, message="the reason")
    assert (result["status"], result["result"]) == (expected, status)
    assert result["error" if expected == "error" else "message"] == "the reason"


def test_on_result():
    results = []

    def set_value(value, parameter="V_SET"):
        app.set_instrument_parameter(
            "PSU", parameter, value, skip_hooks=False, on_result=results.append
        )

    app = FakeApp()
    set_value(1)
    assert results == []
    app.answer()
    assert results == [Result("PSU", "V_SET", 1, Status.DONE)]
    assert results[0].done
    app._data["PSU"]["V_SET"]["pre_set_hooks"].append(lambda value: None)
    set_value(2)
    assert results[-1].status is Status.REJECTED and not results[-1].done
    assert app._requests == {}
    # also for a command, and an error in the function is only logged
    app.call_instrument_command("PSU", "ON", on_result=lambda result: 1 / 0)
    app.answer()
    app.stop_threads_event.set()
    set_value(3)
    assert results[-1].message == "App is stopping"


def test_a_value_that_was_not_set_is_logged(caplog):
    app = FakeApp()
    for status in Status:
        caplog.clear()
        app.set_instrument_parameter("PSU", "V_SET", 1)
        app.answer(status, "some reason")
        bad = status in (Status.REJECTED, Status.FAILED, Status.NO_ANSWER)
        assert ("some reason" in caplog.text) is bad


def test_no_answer_in_time(monkeypatch):
    app = FakeApp()
    results = []
    app.set_instrument_parameter("PSU", "V_SET", 1, on_result=results.append)
    app._check_answers()
    assert results == []
    monkeypatch.setitem(App._check_answers.__globals__, "ANSWER_TIMEOUT", 0)
    app.set_instrument_parameter("PSU", "V_SET", 2, on_result=results.append)
    number = max(app._requests)
    next(iter(app._requests.values())).deadline = 0
    app._check_answers()
    assert [r.status for r in results] == [Status.NO_ANSWER] * 2
    app._handle_answer(number, Status.DONE, "")  # too late
    assert len(results) == 2


def test_only_the_lost_instrument_fails():
    app = FakeApp()
    app._data["PSU2"] = app._instrument()
    results = []
    for name in ("PSU", "PSU2"):
        app.set_instrument_parameter(name, "V_SET", 1, on_result=results.append)
    app._forget_requests("PSU", "it is gone")
    assert results == [Result("PSU", "V_SET", 1, Status.FAILED, "it is gone")]
    assert len(app._requests) == 1


@pytest.mark.parametrize("priority, expected", [(0, True), (1, True), (2, False)])
def test_read_back_after_a_set(priority, expected):
    app = FakeApp()
    app.set_instrument_parameter("PSU", "V_SET", 1, priority)
    assert app.zmq_publisher.messages[-1][1].read_back is expected


def test_no_read_back_for_a_set_in_a_read_hook():
    """It would be read and set again and again."""
    app = FakeApp()
    app._data["PSU"]["V_READ"]["post_read_hooks"].append(
        lambda value: app.set_instrument_parameter("PSU", "V_SET", value)
    )
    app._handle_value("PSU", "V_READ", 1)
    assert not app.zmq_publisher.messages[-1][1].read_back
    app.set_instrument_parameter("PSU", "V_SET", 1)
    assert app.zmq_publisher.messages[-1][1].read_back


def test_command_with_arguments():
    app = FakeApp()
    move = {"distance": Parameter(float, "mm", 0, 10), "fast": Parameter(bool)}
    app._data["PSU"]["__capabilities__"]["arguments"] = {"ON": move}

    def call(*args):
        entry = {"instrument": "PSU", "command": "ON", "args": args}
        result = app._handle_call_commands([entry])["data"][0]
        app.answer()
        return result

    assert call("2.5", "on")["status"] == "success"
    assert app.zmq_publisher.messages[-1][1].arguments == [2.5, True]
    assert "distance: 11 is above the maximum" in call(11, True)["error"]
    assert "needs 2 arguments (distance, fast), got 1" in call(1)["error"]
    assert len(app.zmq_publisher.messages) == 1
    described = app._handle_list_parameters("PSU")
    assert described["commands"]["ON"]["distance"]["unit"] == "mm"
    assert described["parameters"]["V_READ"]["can_set"] is False
    json.dumps(described)


def test_set_offline_instrument():
    app = FakeApp()
    app._online_states["PSU"] = False
    assert "offline" in app.set_one()["error"]
    assert app.zmq_publisher.messages == []


def test_set_blocked_by_hook():
    def limit(value):
        return None

    app = FakeApp()
    app._data["PSU"]["V_SET"]["pre_set_hooks"].append(limit)
    result = app.set_one(value="5000")
    assert result["status"] == "error"
    assert "limit" in result["error"]
    assert app.zmq_publisher.messages == []
    assert app._data["PSU"]["V_SET"]["set_value"] is None


def test_set_deferred_by_ramp():
    def ramp(value):
        return None

    ramp.defers_set = True
    app = FakeApp()
    app._data["PSU"]["V_SET"]["pre_set_hooks"].append(ramp)
    assert app.set_one()["status"] == "deferred"
    assert app.zmq_publisher.messages == []


def test_ramp_hook_is_deferred():
    assert Ramp.defers_set


def test_set_in_dummy_mode():
    app = FakeApp(dummy=True)
    assert app.set_one()["status"] == "skipped"
    assert app.zmq_publisher.messages == []


def test_set_continues_after_error():
    app = FakeApp()
    updates = [
        {"instrument": "PSU", "parameter": "NOPE", "value": "1"},
        {"instrument": "PSU", "parameter": "V_SET", "value": "2"},
    ]
    data = app._handle_set_parameters(updates)["data"]
    app.answer()
    assert [d["status"] for d in data] == ["error", "success"]


def test_public_set_is_unchanged():
    """Hooks treat None as blocked, so this needs to keep returning None."""
    app = FakeApp()
    assert app.set_instrument_parameter("PSU", "V_SET", "1") is None
    # text can contain spaces
    assert app.set_instrument_parameter("PSU", "V_SET", "1 2") is None
    assert app.zmq_publisher.messages[-1] == ("PSU", Set("V_SET", "1 2", 1, 2, True))


def test_hooks_only_run_once():
    calls = []

    def count(value):
        calls.append(value)
        return value

    app = FakeApp()
    app._data["PSU"]["V_SET"]["pre_set_hooks"].append(count)
    app.set_one()
    assert calls == ["1"]


def test_call_hooks():
    assert call_hooks([], "1") == "1"
    assert call_hooks([lambda x: None], "1") is None
    assert call_hooks([], "None") is None
    assert call_hooks_traced([], None) == (None, None)


def test_get_errors():
    app = FakeApp()
    app._data["PSU"]["V_READ"]["read_value"] = "3"
    queries = [
        {"instrument": "PSU", "parameter": "V_READ"},
        {"instrument": "PSU", "parameter": "IGNORE"},
        {"instrument": "PSU", "parameter": "NOPE"},
        {"instrument": "NOPE", "parameter": "V_READ"},
        {"instrument": "PSU", "parameter": "ON"},
    ]
    data = app._handle_get_parameters(queries)["data"]
    assert data[0]["value"] == "3"
    assert data[1]["value"] is False
    assert all("error" in d for d in data[2:])


def test_list_parameters():
    app = FakeApp()
    assert "__capabilities__" not in app._handle_list_parameters("PSU")["data"]
    assert app._handle_list_parameters("NOPE")["status"] == "error"


def test_continuous_commands_skip_only_offline_instruments():
    app = FakeApp()
    app._data["PSU2"] = app._instrument()
    app._online_states = {"PSU": False, "PSU2": True}
    app.continuous_commands = {("PSU", "ON", True), ("PSU2", "ON", True)}
    app.call_continuous_commands()
    assert app.zmq_publisher.messages == [("PSU2", Command("ON", 0, [], 1))]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def rep_socket():
    context = zmq.Context()
    sock = context.socket(zmq.REP)
    sock.setsockopt(zmq.RCVTIMEO, 2000)
    sock.setsockopt(zmq.LINGER, 0)
    port = sock.bind_to_random_port("tcp://127.0.0.1")
    yield sock, f"tcp://127.0.0.1:{port}"
    sock.close()
    context.term()


def test_handle_request_always_replies(rep_socket, tmp_path):
    sock, address = rep_socket
    app = FakeApp(directory=tmp_path)
    app.remote_access.configure("read-only")
    app.zmq_info = sock

    context = zmq.Context()
    client = context.socket(zmq.REQ)
    client.setsockopt(zmq.RCVTIMEO, 2000)
    client.setsockopt(zmq.LINGER, 0)
    client.connect(address)

    for request, expected in [
        ("get_instrument_parameter(one_argument)", "ERROR"),
        ("something else", "ERROR"),
        ("get_instrument_parameter(PSU,V_READ)", "None"),
    ]:
        client.send_string(request)
        deadline = time.time() + 2
        while not sock.poll(10) and time.time() < deadline:
            pass
        app.handle_request()
        assert client.recv_string().startswith(expected)

    client.close()
    context.term()


def test_waiting_client_does_not_block_others(tmp_path):
    app = FakeApp(directory=tmp_path)
    app.remote_access.configure("full")
    with zmq.Context() as context:
        context.linger = 0
        app.zmq_ipc = context.socket(zmq.ROUTER)
        address = (
            f"tcp://127.0.0.1:{app.zmq_ipc.bind_to_random_port('tcp://127.0.0.1')}"
        )
        clients = [HardwareControlClient(address, pid=1) for _ in range(3)]
        replies = [None] * 3
        update = {"instrument": "PSU", "parameter": "V_SET", "value": 1}
        requests = [
            lambda: clients[0].set_parameters([update]),
            lambda: clients[1].list_instruments(),
            lambda: clients[2].call_commands([{"instrument": "PSU", "command": "ON"}]),
        ]

        def request(i):
            clients[i].is_alive = lambda: True
            replies[i] = requests[i]()

        def handle_until(condition):
            end = time.monotonic() + 5
            while time.monotonic() < end and not condition():
                app.handle_ipc_request()
                time.sleep(0.01)
            assert condition()

        threads = [threading.Thread(target=request, args=(i,)) for i in range(3)]
        for thread in threads:
            thread.start()
        handle_until(lambda: replies[1] and len(app._requests) == 2)
        assert replies[0] is None and replies[2] is None
        app._handle_answer(
            next(n for n, r in app._requests.items() if r.result.name == "V_SET"),
            Status.REJECTED,
            "too high",
        )
        handle_until(lambda: replies[0])
        assert replies[0]["data"][0]["error"] == "too high"
        # no answer in time
        client, response, _ = app._waiting_replies[0]
        app._waiting_replies = [(client, response, 0)]
        handle_until(lambda: replies[2])
        assert "no answer" in replies[2]["data"][0]["error"]
        app.answer()
        for thread, client in zip(threads, clients, strict=True):
            thread.join()
            client.close()
        app.zmq_ipc.close()


def test_client_recovers_after_timeout(rep_socket):
    sock, address = rep_socket
    client = HardwareControlClient(address, pid=1, timeout=200, app_name="test")
    client.is_alive = lambda: True

    with pytest.raises(RuntimeError, match="Timeout"):
        client.list_instruments()
    sock.recv_string()
    sock.send_string("{}")

    def answer():
        sock.recv_string()
        sock.send_string(json.dumps({"status": "success"}))

    thread = threading.Thread(target=answer)
    thread.start()
    assert client.list_instruments() == {"status": "success"}
    thread.join()
    client.close()


def test_single_instrument_stop():
    instrument = Instrument("remote", "127.0.0.1:1")
    instrument._dummy = True
    instrument.try_connect = lambda: True
    address = f"127.0.0.1:{free_port()}"

    thread = threading.Thread(
        target=ZMQSingleInstrument, args=(instrument, address), daemon=True
    )
    thread.start()

    context = zmq.Context()
    client = context.socket(zmq.REQ)
    client.setsockopt(zmq.RCVTIMEO, 2000)
    client.setsockopt(zmq.LINGER, 0)
    client.connect(f"tcp://{address}")
    try:
        client.send_string("APP")
        assert client.recv_string() == "Unknown command"
        client.send_string("APP tcp://127.0.0.1:1")
        assert client.recv_string().startswith("remote")
        client.send_string("STOP")
        assert client.recv_string() == "ACK"
        thread.join(timeout=5)
        assert not thread.is_alive()
    finally:
        client.close()
        context.term()


def test_formatters_show_errors_of_later_entries():
    data = {
        "status": "success",
        "data": [
            {"instrument": "A", "parameter": "B", "status": "success"},
            {"instrument": "A", "parameter": "C", "status": "error", "error": "bad"},
        ],
    }
    for name in ["format_markdown", "format_csv", "format_sheets", "format_compact"]:
        assert "bad" in getattr(formatters, name)(data)


@pytest.mark.parametrize(
    "command, response, expected",
    [
        ("get_parameters", {"status": "success", "data": [{"value": 1}]}, 0),
        ("get_parameters", {"status": "success", "data": [{"error": "no"}]}, 1),
        ("set_parameters", {"status": "success", "data": [{"status": "success"}]}, 0),
        (
            "set_parameters",
            {"status": "success", "data": [{"status": "success"}, {"status": "error"}]},
            1,
        ),
        ("set_parameters", {"status": "error", "error": "off"}, 1),
    ],
)
def test_query_config_exit_code(
    monkeypatch, tmp_path, capsys, command, response, expected
):
    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def get_parameters(self, entries):
            return response

        set_parameters = get_parameters

        def close(self):
            pass

    monkeypatch.setattr(hc_query, "HardwareControlClient", FakeClient)
    monkeypatch.setattr(
        hc_query,
        "discover_app",
        lambda *a: {"ipc_address": "", "pid": 1, "app_name": "test"},
    )
    filename = tmp_path / "config.json"
    filename.write_text(json.dumps({"command": command}))
    args = {"<file>": filename, "--app": None, "--pid": None, "--format": "json"}
    assert hc_query.cmd_config(args) == expected


@pytest.mark.parametrize(
    "arguments, code, expected",
    [
        ("get PSU.V_READ", 0, "3.5"),
        ("set PSU.V_SET=2", 0, "success"),
        ("set PSU.V_SET=20", 1, "above the maximum of 10"),
        ("call PSU.ON", 0, "success"),
        ("call PSU.MOVE -- -2.5", 0, "success"),
        ("call PSU.MOVE --format=json 9", 0, "done"),
        ("call PSU.MOVE", 1, "needs 1 arguments"),
        ("call PSU", 1, "Expected INSTRUMENT.PARAMETER"),
        ("parameters PSU", 0, "MOVE(distance)"),
        ("parameters PSU --format csv", 0, "V_SET,read/set,float,V,,10,"),
        ("parameters PSU --format json", 0, "can_read"),
        ("parameters NOPE", 1, "Unknown instrument"),
        ("info --format json", 0, "fake"),
    ],
)
def test_hc_query(monkeypatch, capsys, tmp_path, arguments, code, expected):
    app = FakeApp(directory=tmp_path)
    app.birth_time = datetime.datetime.now(datetime.UTC)
    app.list_instruments = lambda: ["PSU"]
    app.remote_access.configure("full")
    capabilities = app._data["PSU"]["__capabilities__"]
    capabilities["commands"].append("MOVE")
    capabilities["descriptions"] = {"V_SET": Parameter(float, "V", maximum=10)}
    capabilities["arguments"] = {"MOVE": {"distance": Parameter(float, "mm")}}
    app._data["PSU"]["MOVE"] = {"pre_call_hooks": [], "widgets": []}
    app._data["PSU"]["V_READ"]["read_value"] = 3.5

    class Client(HardwareControlClient):
        def __init__(self, **kwargs):
            pass

        def _send_request(self, request, extra_timeout=0):
            response = app._process_ipc_command(request)
            app.answer()
            return response

        def close(self):
            pass

    monkeypatch.setattr(hc_query, "HardwareControlClient", Client)
    info = {"ipc_address": "", "pid": 1, "app_name": "test"}
    monkeypatch.setattr(hc_query, "discover_app", lambda *a: info)
    monkeypatch.setattr(sys, "argv", ["hc-query", *arguments.split()])
    monkeypatch.setenv("COLUMNS", "200")
    assert hc_query.main() == code
    output = capsys.readouterr()
    assert expected in output.out + output.err
    if "MOVE" in arguments and code == 0:
        value = float(arguments.split()[-1])
        assert app.zmq_publisher.messages[-1][1].arguments == [value]
