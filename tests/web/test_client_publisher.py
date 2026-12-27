"""Tests for WebPublisher and its status indicator against a real server."""

import logging
import math
import os
import queue
import socket
import sqlite3
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest

pytest.importorskip("flask")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from hardware_control.base.alarm import Alarm  # noqa: E402
from hardware_control.base.alarm_manager import AlarmManager  # noqa: E402
from hardware_control.base.images import to_jpeg  # noqa: E402
from hardware_control.base.parameter import Parameter  # noqa: E402
from hardware_control.web import WebClient, WebClientError, WebPublisher  # noqa: E402
from hardware_control.web.backlog import Backlog  # noqa: E402
from hardware_control.web import publisher as publisher_module  # noqa: E402
from hardware_control.web.publisher import (  # noqa: E402
    _Worker,
    _sampled_value,
    default_backlog_file,
)
from hardware_control.web.status_gui import WebPublisherIndicator  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    # no display is needed, e.g. in CI
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    yield QApplication.instance() or QApplication([])


def wait_until(predicate, timeout=10.0):
    """Process Qt events (the status signal is queued) until ``predicate()``."""
    app = QApplication.instance()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    app.processEvents()
    return bool(predicate())


class FakeApp:
    """What the publisher needs of an App: values in a dict, a real AlarmManager."""

    def __init__(self):
        self.values = {}
        self.app_name = "publisher test"
        self.dummy = False
        self.virtual_instruments = set()
        self.reads = []  # (instrument, parameter) in the order they were read
        self.aboutToQuit = MagicMock()
        self.auto_updates = []
        self.alarm_manager = AlarmManager(app=self)
        self.names = {}
        self.descriptions = {}
        self.streams = {}  # (instrument, stream) -> function

    def get_instrument_parameter(self, instrument, parameter, return_set_value=False):
        self.reads.append((instrument, parameter))
        if parameter == "ONLINE" and (instrument, parameter) not in self.values:
            if instrument in self.virtual_instruments:
                raise KeyError("virtual instruments have no ONLINE parameter")
            return True
        return self.values[(instrument, parameter)]

    def get_name(self, instrument, parameter, default):
        return self.names.get((instrument, parameter), default)

    def get_unit(self, instrument, parameter):
        return self.get_parameter_description(instrument, parameter).unit

    def get_parameter_description(self, instrument, parameter):
        return self.descriptions.get((instrument, parameter), Parameter())

    def on_data(self, instrument, stream, function, in_thread=False):
        assert in_thread  # never in the GUI thread
        self.streams[(instrument, stream)] = function

    def add_auto_update_instrument_parameter(self, instrument, parameter):
        self.auto_updates.append((instrument, parameter))


@pytest.fixture
def app(qapp):
    return FakeApp()


@pytest.fixture
def make_publisher(app, tmp_path):
    """Create publishers; at the end stop them and check no thread is left."""
    publishers = []

    def make(url, token, interval=10.0, name="backlog", **kwargs):
        pub = WebPublisher(
            app, url, token, interval=interval, backlog_file=tmp_path / name, **kwargs
        )
        publishers.append(pub)
        pub.backlog = tmp_path / name
        return pub

    yield make
    for pub in publishers:
        pub.stop()
    assert wait_until(
        lambda: not [t for t in threading.enumerate() if t.name == "web-publisher"],
        timeout=5,
    )


def start_manual(pub):
    """Start the worker, but tick by hand: the timer would make runs unpredictable."""
    pub.start()
    pub._timer.stop()


def tick(pub):
    pub.tick()
    time.sleep(0.002)  # every tick gets its own time


def reader(live_server):
    url, _write, read_token = live_server
    return WebClient(url, read_token)


def last_values(web):
    """channel name -> last value, from /api/v1/status."""
    experiment = web.status()["experiments"].get("B")
    if experiment is None:
        return {}
    return {c["name"]: c["last"] and c["last"][1] for c in experiment["channels"]}


def backlog_rows(path):
    """(points, ticks, events) waiting in the backlog file, from this thread."""
    backlog = Backlog(path)
    try:
        batch = backlog.take(10000)
    finally:
        backlog.close()
    return batch.points, batch.ticks, batch.events


def test_sampled_and_state_reach_server(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V", unit="V", label="HV")
    pub.publish("ng", "on", channel="ng_on", kind="state")
    assert app.auto_updates == [("psu", "V"), ("ng", "on")]
    app.values = {("psu", "V"): "12.5", ("ng", "on"): "1"}
    start_manual(pub)
    tick(pub)
    web = reader(live_server)
    assert wait_until(lambda: last_values(web) == {"psu_V": 12.5, "ng_on": "1"})
    assert wait_until(lambda: pub.status[0] == "connected")
    channels = {c["name"]: c for c in web.status()["experiments"]["B"]["channels"]}
    assert channels["psu_V"]["kind"] == "sampled"
    assert channels["psu_V"]["unit"] == "V"
    assert channels["psu_V"]["label"] == "HV"
    assert channels["ng_on"]["kind"] == "state"


def test_timer_ticks(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token, interval=0.1)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 3.0}
    pub.start()
    web = reader(live_server)
    assert wait_until(lambda: last_values(web) == {"psu_V": 3.0})
    assert pub.run_id and len(pub.run_id) == 32


@pytest.mark.parametrize("bad", ["ERROR", "None", "nan", "inf", "", None, float("nan")])
def test_non_numeric_sampled_values_sent_as_null(app, live_server, make_publisher, bad):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 1.0}
    start_manual(pub)
    tick(pub)
    web = reader(live_server)
    assert wait_until(lambda: last_values(web) == {"psu_V": 1.0})
    app.values[("psu", "V")] = bad
    tick(pub)
    assert wait_until(
        lambda: len(web.data(["B/psu_V"], 0)["channels"]["B/psu_V"]["points"]) == 2
    )
    points = web.data(["B/psu_V"], 0)["channels"]["B/psu_V"]["points"]
    assert points[-1][1] is None
    # set after the answer of the server
    assert wait_until(lambda: pub.status[0] == "connected")


def test_state_sent_on_every_tick(app, restartable_server, make_publisher):
    """The server drops repeats it already covers; after a gap they are needed."""
    server, write_token, _ = restartable_server
    server.stop()  # nothing is pushed: what is queued stays in the backlog
    pub = make_publisher(server.url, write_token, interval=60)
    pub.publish("ng", "on", kind="state")
    pub.publish("psu", "V")
    app.values = {("ng", "on"): "0", ("psu", "V"): 1.0}
    start_manual(pub)
    for value in ["0", "0", "1", "1", "None", "nan", "0", "0"]:
        app.values[("ng", "on")] = value
        tick(pub)
    assert wait_until(lambda: len(backlog_rows(pub.backlog)[1]) == 8)
    points, ticks, _events = backlog_rows(pub.backlog)
    states = [p["v"] for p in points if p["channel"] == "ng_on"]
    # every tick; "None" and "nan" are both unknown
    assert states == ["0", "0", "1", "1", None, None, "0", "0"]
    assert len([p for p in points if p["channel"] == "psu_V"]) == 8


def queued_points(pub):
    """The points of everything that ``tick`` queued so far (no worker running)."""
    points = []
    while not pub._queue.empty():
        points += pub._queue.get_nowait()[0]
    return {p["channel"]: p["v"] for p in points}


@pytest.fixture
def offline_pub(app, make_publisher):
    """A publisher that is not started, with a queue that the test reads."""
    pub = make_publisher("http://localhost:1", "1.secret")
    pub.publish("psu", "V")
    pub.publish("ng", "on", kind="state")
    pub._queue = queue.Queue()
    app.values = {("psu", "V"): "12.5", ("ng", "on"): "1"}
    return pub


def test_offline_instrument_publishes_unknown(app, offline_pub):
    """The stale read_value of an instrument that is offline is not current."""
    pub = offline_pub
    pub.tick()
    assert queued_points(pub) == {"psu_V": 12.5, "ng_on": "1"}
    app.values[("psu", "ONLINE")] = False
    pub.tick()
    assert queued_points(pub) == {"psu_V": None, "ng_on": "1"}
    app.values[("ng", "ONLINE")] = False
    pub.tick()
    assert queued_points(pub) == {"psu_V": None, "ng_on": None}
    app.values[("psu", "ONLINE")] = True
    app.values[("ng", "ONLINE")] = True
    pub.tick()
    assert queued_points(pub) == {"psu_V": 12.5, "ng_on": "1"}


def test_offline_flag_is_ignored_in_dummy_mode(app, offline_pub):
    app.dummy = True
    app.values[("psu", "ONLINE")] = False
    offline_pub.tick()
    assert queued_points(offline_pub) == {"psu_V": 12.5, "ng_on": "1"}


def test_virtual_instrument_is_not_asked_for_online(app, make_publisher):
    pub = make_publisher("http://localhost:1", "1.secret")
    app.virtual_instruments.add("derived")
    app.values = {("derived", "hv"): 3.0}
    pub.publish("derived", "hv")
    pub._queue = queue.Queue()
    pub.tick()
    assert queued_points(pub) == {"derived_hv": 3.0}
    assert ("derived", "ONLINE") not in app.reads


def test_unreadable_online_parameter_keeps_the_value(app, offline_pub):
    """Not knowing whether it is online is not a reason to hide the value."""

    def broken(instrument, parameter, return_set_value=False):
        if parameter == "ONLINE":
            raise RuntimeError("boom")
        return app.values[(instrument, parameter)]

    app.get_instrument_parameter = broken
    offline_pub.tick()
    assert queued_points(offline_pub) == {"psu_V": 12.5, "ng_on": "1"}


def test_unchanged_state_is_in_every_batch_but_stored_once(
    app, live_server, make_publisher
):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token, interval=60)
    pub.publish("ng", "on", kind="state")
    app.values = {("ng", "on"): "1"}
    batches = []
    original = pub.client.push

    def spy(body):
        result = original(body)  # stored by the server when this returns
        batches.append([p["v"] for p in body["points"] if p["channel"] == "ng_on"])
        return result

    pub.client.push = spy
    start_manual(pub)
    for _ in range(3):
        tick(pub)
    # the unchanged value of every tick was pushed (maybe several in a batch)
    assert wait_until(lambda: [v for b in batches for v in b] == ["1", "1", "1"])
    web = reader(live_server)
    points = web.data(["B/ng_on"], 0)["channels"]["B/ng_on"]["points"]
    assert [p[1] for p in points] == ["1"]  # one row, not three


def test_server_down_then_up_no_loss(app, restartable_server, make_publisher):
    server, write_token, read_token = restartable_server
    pub = make_publisher(server.url, write_token, interval=0.1)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 1.0}
    pushed = []
    original = pub.client.push

    def spy(body):
        result = original(body)
        pushed.extend((p["channel"], p["t"]) for p in body["points"])
        return result

    pub.client.push = spy
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: pub.status[0] == "connected")

    server.stop()
    for i in range(5):
        app.values[("psu", "V")] = float(i)
        tick(pub)
    assert wait_until(lambda: pub.status[0] == "buffering")
    assert wait_until(lambda: len(backlog_rows(pub.backlog)[0]) == 5)
    assert pub.status[1] > 0

    server.start()
    assert wait_until(lambda: pub.status[0] == "connected" and pub.status[1] == 0)
    assert backlog_rows(pub.backlog) == ([], [], [])
    assert len(pushed) == 6
    assert len(set(pushed)) == 6  # nothing sent twice
    web = WebClient(server.url, read_token)
    points = web.data(["B/psu_V"], 0)["channels"]["B/psu_V"]["points"]
    assert [p[1] for p in points] == [1.0, 0.0, 1.0, 2.0, 3.0, 4.0]
    assert web.status()["experiments"]["B"]["online"] is True


def test_conflict_keeps_backlog(app, live_server, make_publisher):
    url, write_token, _ = live_server
    app.values = {("psu", "V"): 1.0}
    first = make_publisher(url, write_token, interval=5.0, name="first")
    first.publish("psu", "V")
    start_manual(first)
    tick(first)
    assert wait_until(lambda: first.status[0] == "connected")
    # The second run drops its rows from the time the server last heard the first
    # run, shifted by the clock difference, which includes the delay of the network.
    # Its row must come clearly later, also on a slow machine.
    time.sleep(0.5)

    second = make_publisher(url, write_token, interval=0.1, name="second")
    second.publish("psu", "V")
    start_manual(second)
    tick(second)
    assert wait_until(lambda: second.status[0] == "error")
    assert "another run is active" in second.status[2]
    points, ticks, _ = backlog_rows(second.backlog)
    assert len(points) == 1 and len(ticks) == 1

    # once the first run has shut down, the second one gets through
    first.stop()
    assert wait_until(lambda: second.status[0] == "connected" and second.status[1] == 0)
    assert backlog_rows(second.backlog) == ([], [], [])


def test_alarm_events_and_latched(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 1.0}
    alarm = Alarm("psu", "V", "HV high", ">", 30000, action=lambda a: None)
    manager = app.alarm_manager
    manager.add_alarm(alarm)
    start_manual(pub)
    tick(pub)
    web = reader(live_server)
    assert wait_until(lambda: pub.status[0] == "connected")
    assert web.status()["experiments"]["B"]["latched"] == []

    manager.process_update("psu", "V", 31000)
    assert wait_until(
        lambda: web.status()["experiments"]["B"]["latched"] == ["HV high"]
    )
    events = web.events(0)["events"]
    assert [(e["alarm"], e["action"], e["message"]) for e in events] == [
        ("HV high", "triggered", "psu:V > 30000")
    ]

    manager.clear(alarm)
    assert wait_until(lambda: web.status()["experiments"]["B"]["latched"] == [])
    events = web.events(0)["events"]
    assert [(e["action"], e["message"]) for e in events] == [
        ("triggered", "psu:V > 30000"),
        ("cleared", "psu:V > 30000"),
    ]
    # the client can follow the events by id
    answer = web.events(0, after_id=events[0]["id"])
    assert [e["action"] for e in answer["events"]] == ["cleared"]
    assert answer["last_id"] == events[-1]["id"]


def test_stop_sends_shutdown(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 1.0}
    start_manual(pub)
    tick(pub)
    web = reader(live_server)
    assert wait_until(lambda: web.status()["experiments"].get("B", {}).get("online"))
    pub.stop()
    assert web.status()["experiments"]["B"]["online"] is False
    pub.stop()  # twice is fine


def test_stop_without_start(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.stop()
    pub.stop()


def test_start_connects_about_to_quit_once(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    start_manual(pub)
    pub.stop()
    start_manual(pub)  # a second run gets a new run id
    pub.stop()
    app.aboutToQuit.connect.assert_called_once_with(pub.stop)


def test_stop_does_not_hang_on_a_silent_server(app, make_publisher):
    with socket.socket() as listener:  # accepts, never answers
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        pub = make_publisher(url, "token")
        pub.client.timeout = 0.5
        pub.publish("psu", "V")
        app.values = {("psu", "V"): 1.0}
        start_manual(pub)
        tick(pub)
        begin = time.monotonic()
        pub.stop(timeout=2.0)
        assert time.monotonic() - begin < 2.5


@pytest.mark.parametrize("name", ["hv\n", "\nhv", "h\nv", "a" * 65, ""])
def test_publish_rejects_names_the_server_would_reject(
    app, live_server, make_publisher, name
):
    # "$" matches before a final newline; the server refuses such a name, and
    # a batch that gets a 400 is dropped, so it has to fail here instead
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    with pytest.raises(ValueError, match="channel name"):
        pub.publish("psu", "V", channel=name)


def test_publish_checks(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    with pytest.raises(ValueError, match="channel name"):
        pub.publish("my psu", "V")
    with pytest.raises(ValueError, match="kind"):
        pub.publish("psu", "V", kind="weird")
    pub.publish("psu", "V")
    with pytest.raises(ValueError, match="already"):
        pub.publish("psu", "V")
    with pytest.raises(ValueError):
        WebPublisher(app, url, write_token, interval=0)


def test_default_backlog_file_is_stable_per_target(app, tmp_path):
    """The default file does not depend on the App, so a restart finds its rows."""
    url, token = "http://localhost:1", "7.secret-a"
    pub = WebPublisher(app, url, token)
    path = pub.backlog_file
    assert path.parent.name == "web_backlog"
    assert path.suffix == ".sqlite"
    assert path == default_backlog_file(url, token)
    app.app_name = "another_name_1234"  # e.g. the next run gets a new pid
    assert WebPublisher(app, url, token).backlog_file == path
    # the secret is not part of the name, nor of the hash; the URL is normalised
    assert default_backlog_file(url, "7.other-secret") == path
    assert default_backlog_file("HTTP://LocalHost:1/", token) == path
    assert "secret" not in path.name
    # another token id or another server is another file
    assert default_backlog_file(url, "8.secret-a") != path
    assert default_backlog_file("http://localhost:2", token) != path
    assert default_backlog_file("http://localhost:1/hc", token) != path


def test_default_backlog_rows_survive_a_restart(app, tmp_path, monkeypatch):
    monkeypatch.setattr(
        publisher_module, "user_data_dir", lambda *args, **kwargs: str(tmp_path)
    )
    url, token = "http://localhost:1", "7.secret"
    first = WebPublisher(app, url, token)
    first.backlog_file.parent.mkdir(parents=True)
    backlog = Backlog(first.backlog_file)
    backlog.add([{"channel": "hv", "t": 5.0, "v": 1.0}], [5.0], [])
    backlog.close()
    app.app_name = "app_99999"
    second = WebPublisher(app, url, token)
    assert second.backlog_file == first.backlog_file
    backlog = Backlog(second.backlog_file)
    try:
        assert backlog.take().points == [{"channel": "hv", "t": 5.0, "v": 1.0}]
    finally:
        backlog.close()


def test_indicator_text_follows_status(app, qapp):
    pub = WebPublisher(app, "http://localhost:1", "token")
    indicator = WebPublisherIndicator(pub)
    pub.status_changed.emit("connected", 0, "all good")
    assert indicator.text() == "Web OK"
    assert indicator.toolTip() == "all good"
    assert indicator.state == "ok"
    pub.status_changed.emit("buffering", 12, "cannot reach the server")
    assert indicator.text() == "Web: buffering 12"
    assert indicator.toolTip() == "cannot reach the server"
    assert indicator.state == "warning"
    pub.status_changed.emit("error", 3, "HTTP 409: another run is active")
    assert indicator.text() == "Web: error"
    assert indicator.toolTip() == "HTTP 409: another run is active"
    assert indicator.state == "error"
    assert pub.status == ("error", 3, "HTTP 409: another run is active")


# -- fix round 1 -------------------------------------------------------------


def test_client_timeout_is_not_changed_by_stop(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.client.timeout = 7.0
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 1.0}
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: pub.status[0] == "connected")
    pub.stop()
    assert pub.client.timeout == 7.0
    start_manual(pub)
    assert pub.client.timeout == 7.0
    pub.stop()
    assert pub.client.timeout == 7.0


def test_rejected_400_batch_is_dropped(
    app, live_server, make_publisher, caplog, monkeypatch
):
    monkeypatch.setattr(publisher_module, "BATCH_SIZE", 1)
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}
    # a text value of a channel the server does not know: it answers 400
    backlog = Backlog(pub.backlog)
    backlog.add([{"channel": "ghost", "t": time.time() - 100, "v": "text"}], [], [])
    backlog.close()
    with caplog.at_level(logging.WARNING, logger=publisher_module.__name__):
        start_manual(pub)
        tick(pub)
        web = reader(live_server)
        assert wait_until(lambda: last_values(web) == {"psu_V": 2.0})
        assert wait_until(lambda: pub.status[0] == "error")
    assert "HTTP 400" in pub.status[2]
    assert backlog_rows(pub.backlog) == ([], [], [])
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert any("HTTP 400" in r.getMessage() for r in warnings)
    assert not any(write_token in r.getMessage() for r in caplog.records)
    # the next good push clears the error
    tick(pub)
    assert wait_until(lambda: pub.status[0] == "connected")


def add_points(pub, times, value=1.0):
    backlog = Backlog(pub.backlog)
    backlog.add([{"channel": "psu_V", "t": t, "v": value} for t in times], [], [])
    backlog.close()


def test_rows_are_kept_while_the_server_rejects_the_clock(
    app, live_server, make_publisher, monkeypatch
):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token, interval=0.1)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 1.0}
    original = pub.client.push
    ahead = [3600.0]

    def push(body):  # as if the clock of this computer were ahead
        return original({**body, "sent_at": body["sent_at"] + ahead[0]})

    monkeypatch.setattr(pub.client, "push", push)
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: pub.status[0] == "error")
    assert "clock" in pub.status[2]
    assert len(backlog_rows(pub.backlog)[0]) == 1
    ahead[0] = 0.0
    tick(pub)
    assert wait_until(lambda: pub.status[0] == "connected" and pub.status[1] == 0)
    web = reader(live_server)
    assert len(web.data(["B/psu_V"], 0)["channels"]["B/psu_V"]["points"]) == 2


def test_rows_from_the_future_do_not_block_the_others(
    app, live_server, make_publisher, caplog
):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}
    add_points(pub, [time.time() + 3600, time.time() + 7200])
    with caplog.at_level(logging.WARNING, logger=publisher_module.__name__):
        start_manual(pub)
        tick(pub)
        assert wait_until(lambda: pub.status[0] == "connected" and pub.status[1] == 0)
    assert backlog_rows(pub.backlog) == ([], [], [])
    assert last_values(reader(live_server)) == {"psu_V": 2.0}
    assert any("dropped 2 rows" in r.getMessage() for r in caplog.records)


def test_rows_from_the_future_are_kept_without_the_time_of_the_server(
    app, live_server, make_publisher, monkeypatch
):
    """This computer may have started with an old date: do not trust its clock."""
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}
    add_points(pub, [time.time() + 3600])
    original = pub.client.push

    def push(body):
        original(body)
        return {"ok": True}

    monkeypatch.setattr(pub.client, "push", push)
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: pub.status[0] == "connected")
    pub.stop()
    assert len(backlog_rows(pub.backlog)[0]) == 1


def too_large(limit, seen):
    """A push that answers 413 for more than ``limit`` points."""

    def push(body):
        rows = [p["t"] for p in body["points"]]
        if len(rows) > limit:
            raise WebClientError("HTTP 413: too large", 413)
        seen.extend(rows)
        return {"ok": True, "now": time.time()}

    return push


def test_a_batch_that_is_too_large_is_split(app, make_publisher, monkeypatch):
    pub = make_publisher("http://localhost:1", "1.x")
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}
    start = time.time() - 100
    times = [start + i for i in range(20)]
    add_points(pub, times)
    seen = []
    monkeypatch.setattr(pub.client, "push", too_large(3, seen))
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: pub.status[0] == "connected" and pub.status[1] == 0)
    assert seen[:20] == times and len(seen) == 21


def test_final_push_splits_a_batch_that_is_too_large(app, make_publisher, monkeypatch):
    pub = make_publisher("http://localhost:1", "1.x")
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}
    times = [time.time() - 100 + i for i in range(20)]
    add_points(pub, times)
    seen = []
    monkeypatch.setattr(pub.client, "push", too_large(3, seen))
    start_manual(pub)
    pub.stop()
    assert wait_until(lambda: backlog_rows(pub.backlog) == ([], [], []))
    assert seen[:20] == times


def test_only_a_single_row_that_is_too_large_is_dropped(
    app, make_publisher, monkeypatch, caplog
):
    pub = make_publisher("http://localhost:1", "1.x")
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}
    start = time.time() - 100
    add_points(pub, [start, start + 2])
    add_points(pub, [start + 1], value="x" * 100)
    seen = []

    def push(body):
        if any(p["v"] == "x" * 100 for p in body["points"]):
            raise WebClientError("HTTP 413: too large", 413, {"permanent": True})
        seen.extend(p["t"] for p in body["points"])
        return {"ok": True, "now": time.time()}

    monkeypatch.setattr(pub.client, "push", push)
    with caplog.at_level(logging.WARNING, logger=publisher_module.__name__):
        start_manual(pub)
        tick(pub)
        assert wait_until(lambda: len(seen) == 3)
        assert wait_until(lambda: pub.status[0] == "error" and pub.status[1] == 0)
    assert seen[:2] == [start, start + 2]
    assert any("rejected a row" in r.getMessage() for r in caplog.records)


def test_unauthorized_keeps_backlog(app, live_server, make_publisher):
    url, _write_token, _ = live_server
    pub = make_publisher(url, "not-a-token", interval=60)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 1.0}
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: pub.status[0] == "error")
    assert "401" in pub.status[2]
    points, ticks, _ = backlog_rows(pub.backlog)
    assert len(points) == 1 and len(ticks) == 1


def test_latched_alarm_with_empty_alias(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 1.0}
    alarm = Alarm("psu", "V", "", ">", 30000, action=lambda a: None)
    app.alarm_manager.add_alarm(alarm)
    start_manual(pub)
    app.alarm_manager.process_update("psu", "V", 31000)
    tick(pub)
    web = reader(live_server)
    assert wait_until(
        lambda: web.status()["experiments"].get("B", {}).get("latched") == ["psu:V"]
    )
    assert wait_until(lambda: pub.status[0] == "connected")
    tick(pub)  # publishing goes on
    assert wait_until(
        lambda: len(web.data(["B/psu_V"], 0)["channels"]["B/psu_V"]["points"]) == 2
    )
    assert wait_until(lambda: pub.status[0] == "connected")


def test_publish_checks_unit_and_label(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    with pytest.raises(TypeError, match="unit"):
        pub.publish("psu", "V", unit=5)
    with pytest.raises(TypeError, match="label"):
        pub.publish("psu", "V", label=["HV"])
    assert app.auto_updates == []  # nothing was registered


def test_backlog_error_keeps_worker_alive(
    app, live_server, make_publisher, monkeypatch
):
    original = Backlog.add
    calls = []

    def flaky(self, *args):
        calls.append(1)
        if len(calls) == 1:
            raise sqlite3.OperationalError("disk is full")
        return original(self, *args)

    monkeypatch.setattr(Backlog, "add", flaky)
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token, interval=0.1)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 4.0}
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: pub.status[0] == "error")
    assert "disk is full" in pub.status[2]
    web = reader(live_server)
    # the item was kept in memory and stored on the retry
    assert wait_until(lambda: last_values(web) == {"psu_V": 4.0})
    assert wait_until(lambda: pub.status[0] == "connected")


def test_start_refused_while_old_worker_is_alive(app, make_publisher):
    with socket.socket() as listener:  # accepts, never answers
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        pub = make_publisher(url, "token")
        pub.client.timeout = 1.0
        pub.publish("psu", "V")
        app.values = {("psu", "V"): 1.0}
        start_manual(pub)
        tick(pub)
        # wait for the worker's connection: its push now blocks on the silent
        # server (a fixed sleep was too short on a slow CI runner, where the
        # worker had not connected yet)
        listener.settimeout(10)
        conn, _ = listener.accept()
        with conn:
            pub.stop(timeout=0.2)
            with pytest.raises(RuntimeError, match="still"):
                pub.start()
            assert wait_until(
                lambda: (
                    not [t for t in threading.enumerate() if t.name == "web-publisher"]
                )
            )
            start_manual(pub)  # fine once the old worker has ended
            pub.stop()


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("ERROR", None),
        ("None", None),
        ("nan", None),
        ("inf", None),
        ("-inf", None),
        ("", None),
        (None, None),
        (float("nan"), None),
        (float("inf"), None),
        ("2.5", 2.5),
        (3, 3.0),
        (4.5, 4.5),
    ],
)
def test_sampled_value(raw, expected):
    assert _sampled_value(raw) == expected


def test_non_numeric_sampled_values_are_null_in_backlog(
    app, restartable_server, make_publisher
):
    server, write_token, _ = restartable_server
    server.stop()
    pub = make_publisher(server.url, write_token, interval=60)
    pub.publish("psu", "V")
    values = ["ERROR", "None", "nan", "inf", "", "1.5", 2]
    start_manual(pub)
    for value in values:
        app.values = {("psu", "V"): value}
        tick(pub)
    assert wait_until(lambda: len(backlog_rows(pub.backlog)[0]) == len(values))
    sent = [p["v"] for p in backlog_rows(pub.backlog)[0]]
    assert sent == [None, None, None, None, None, 1.5, 2.0]
    assert not any(isinstance(v, float) and not math.isfinite(v) for v in sent)


def test_state_is_sent_again_after_restart(app, restartable_server, make_publisher):
    server, write_token, _ = restartable_server
    server.stop()
    pub = make_publisher(server.url, write_token, interval=60)
    pub.publish("ng", "on", kind="state")
    app.values = {("ng", "on"): "1"}
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: len(backlog_rows(pub.backlog)[1]) == 1)
    pub.stop()
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: len(backlog_rows(pub.backlog)[1]) == 2)
    states = [p["v"] for p in backlog_rows(pub.backlog)[0]]
    assert states == ["1", "1"]


def test_publish_after_start(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 1.0, ("psu", "I"): 0.5}
    start_manual(pub)
    pub.publish("psu", "I")  # allowed while running: sent from the next tick
    tick(pub)
    web = reader(live_server)
    assert wait_until(lambda: last_values(web) == {"psu_V": 1.0, "psu_I": 0.5})


def test_worker_survives_a_deleted_qobject():
    """The status signal raises RuntimeError once its QObject is gone."""

    class Client:
        timeout = 1.0
        url = "http://nowhere"

        def push(self, body):
            raise WebClientError("down")

    def emit(state, count, message):
        raise RuntimeError("wrapped C/C++ object has been deleted")

    items = queue.Queue()
    items.put(([], [time.time()], [], ()))
    worker = _Worker(
        Client(), Path(":memory:"), "run", 0.1, [], items, threading.Event(), emit
    )
    thread = threading.Thread(target=worker.run)
    thread.start()
    thread.join(5)
    assert not thread.is_alive()


# -- what may not get lost or mixed up -------------------------------------------


def start_and_tick(pub):
    start_manual(pub)
    tick(pub)


def test_only_the_bad_row_of_a_batch_is_dropped(app, live_server, make_publisher):
    url, write_token, _ = live_server
    pub = make_publisher(url, write_token)
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}
    now = time.time()
    add_points(pub, [now - 100 + i for i in range(50)])
    backlog = Backlog(pub.backlog)  # not declared and not a number: a 400
    backlog.add([{"channel": "ghost", "t": now - 80.5, "v": "text"}], [], [])
    backlog.close()
    start_and_tick(pub)
    web = reader(live_server)
    assert wait_until(lambda: pub.status[0] == "error" and pub.status[1] == 0)
    points = web.data(["B/psu_V"], 0)["channels"]["B/psu_V"]["points"]
    assert len(points) == 51


def test_rows_of_a_renamed_channel_arrive(app, restartable_server, make_publisher):
    server, write_token, read_token = restartable_server
    server.stop()
    first = make_publisher(server.url, write_token)
    first.publish("ng", "on", channel="before", kind="state")
    app.values = {("ng", "on"): "yes"}
    start_and_tick(first)
    first.stop()
    server.start()
    second = make_publisher(server.url, write_token)
    second.publish("ng", "on", channel="after", kind="state")
    start_and_tick(second)
    web = WebClient(server.url, read_token)
    assert wait_until(lambda: last_values(web) == {"before": "yes", "after": "yes"})
    tick(second)
    # it is not shown as the current value
    assert wait_until(lambda: last_values(web) == {"before": None, "after": "yes"})
    points = web.data(["B/before"], 0)["channels"]["B/before"]["points"]
    assert [v for _t, v in points] == ["yes", None]


@pytest.mark.parametrize("status", [400, 413])
def test_an_error_of_a_proxy_keeps_the_rows(app, make_publisher, monkeypatch, status):
    pub = make_publisher("http://localhost:1", "1.x")
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}

    def push(body):
        raise WebClientError(f"HTTP {status}: Bad Request", status)

    monkeypatch.setattr(pub.client, "push", push)
    start_and_tick(pub)
    assert wait_until(lambda: pub.status[0] == "error")
    pub.stop()
    assert len(backlog_rows(pub.backlog)[0]) == 1


def test_rows_are_kept_if_the_server_accepts_nothing(app, make_publisher, monkeypatch):
    pub = make_publisher("http://localhost:1", "1.x")
    pub.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}

    def push(body):
        raise WebClientError("HTTP 400: bad interval", 400, {"permanent": True})

    monkeypatch.setattr(pub.client, "push", push)
    start_and_tick(pub)
    assert wait_until(lambda: pub.status[0] == "error")
    pub.stop()
    assert len(backlog_rows(pub.backlog)[0]) == 1


def test_a_second_program_does_not_use_the_same_file(
    app, live_server, make_publisher, caplog
):
    url, write_token, _ = live_server
    first = make_publisher(url, write_token)
    first.publish("psu", "V")
    app.values = {("psu", "V"): 2.0}
    start_and_tick(first)
    assert wait_until(lambda: first.status[0] == "connected")
    second = make_publisher(url, write_token)
    start_manual(second)
    assert wait_until(lambda: "in use" in second.status[2])
    assert second._worker.lock is None
    first.stop()
    second.stop()
    start_manual(second)  # now it is free
    assert wait_until(lambda: second._worker.lock is not None)


def test_rows_recorded_next_to_another_run_are_dropped(
    app, live_server, make_publisher
):
    url, write_token, _ = live_server
    app.values = {("psu", "V"): 2.0, ("psu", "I"): 1.0}
    first = make_publisher(url, write_token, name="one")
    first.publish("psu", "V")
    start_and_tick(first)
    assert wait_until(lambda: first.status[0] == "connected")
    # the clocks are compared with an accuracy of the time a request takes, so what is
    # compared needs some distance, here and below
    time.sleep(0.5)
    second = make_publisher(url, write_token, name="two")
    second.publish("psu", "I")
    earlier = time.time() - 50  # of a previous run: nobody else has it
    backlog = Backlog(second.backlog)
    backlog.add([{"channel": "psu_I", "t": earlier, "v": 9.0}], [], [])
    backlog.close()
    start_and_tick(second)
    assert wait_until(lambda: second.status[0] == "error")
    tick(first)
    web = reader(live_server)
    assert wait_until(
        lambda: len(web.data(["B/psu_V"], 0)["channels"]["B/psu_V"]["points"]) == 2
    )
    time.sleep(0.5)
    second._worker.next_attempt = 0.0
    tick(second)
    assert wait_until(lambda: len(backlog_rows(second.backlog)[0]) == 2)
    kept = [p["t"] for p in backlog_rows(second.backlog)[0]]
    assert kept[0] == earlier  # and the last one, after the other was heard


def test_readings_during_a_push_that_hangs_are_stored_at_the_end(app, make_publisher):
    with socket.socket() as listener:  # accepts, never answers
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        pub = make_publisher(f"http://127.0.0.1:{port}", "1.x")
        pub.client.timeout = 2.0
        pub.publish("psu", "V")
        app.values = {("psu", "V"): 1.0}
        start_and_tick(pub)
        time.sleep(0.3)  # the push is under way
        for _ in range(3):
            tick(pub)
        pub.stop(timeout=0.2)
        assert len(backlog_rows(pub.backlog)[0]) == 4


def test_interval_has_the_maximum_of_the_server(app, make_publisher):
    with pytest.raises(ValueError, match="86400"):
        make_publisher("http://localhost:1", "1.x", interval=86401)


# -- names, units, and types from the App ------------------------------------------


def channels_on_server(web):
    channels = web.status()["experiments"].get("B", {"channels": []})["channels"]
    return {c["name"]: (c["kind"], c["unit"], c["label"]) for c in channels}


def test_names_units_and_kinds_are_the_ones_of_the_app(app, make_publisher):
    app.descriptions = {
        ("psu", "V"): Parameter(float, "V"),
        ("psu", "ON"): Parameter(bool),
        ("psu", "MODE"): Parameter(str),
    }
    app.names[("psu", "V")] = "Heater voltage"
    pub = make_publisher("http://127.0.0.1:1", "token")
    for parameter in ("V", "ON", "MODE", "OTHER"):
        pub.publish("psu", parameter)
    # what is given here is used
    pub.publish("psu", "V", channel="own", kind="state", unit="kV", label="HV")
    pub.publish("psu", "V", channel="empty", unit="", label="")
    assert [tuple(c.values()) for c in pub._channels] == [
        ("psu_V", "sampled", "V", "Heater voltage"),
        ("psu_ON", "state", None, None),
        ("psu_MODE", "state", None, None),
        ("psu_OTHER", "sampled", None, None),
        ("own", "state", "kV", "HV"),
        ("empty", "sampled", "", ""),
    ]


def test_a_name_or_type_that_is_known_later_reaches_the_server(
    app, live_server, make_publisher
):
    url, write, _read = live_server
    pub = make_publisher(url, write)
    app.values = {("remote", "MODE"): "warm up", ("remote", "T"): 4.5}
    pub.publish("remote", "MODE")
    pub.publish("remote", "T")
    start_manual(pub)
    tick(pub)
    web = reader(live_server)
    assert wait_until(lambda: len(channels_on_server(web)) == 2)
    assert channels_on_server(web)["remote_MODE"] == ("sampled", None, None)

    # a remote instrument connects, and the program gives a name
    app.descriptions = {
        ("remote", "MODE"): Parameter(str),
        ("remote", "T"): Parameter(float, "K"),
    }
    app.names[("remote", "T")] = "Sample"
    tick(pub)
    assert wait_until(lambda: last_values(web)["remote_MODE"] == "warm up")
    assert channels_on_server(web) == {
        "remote_MODE": ("state", None, None),
        "remote_T": ("sampled", "K", "Sample"),
    }
    # also for rows that are sent by a later run
    pub.stop()
    backlog = Backlog(pub.backlog)
    try:
        known = backlog._conn.execute("SELECT data FROM channels").fetchall()
    finally:
        backlog.close()
    assert any("Sample" in data for (data,) in known)


def test_an_alarm_without_a_name_uses_the_name_of_the_parameter(app, make_publisher):
    pub = make_publisher("http://127.0.0.1:1", "token")
    alarm = Alarm("psu", "V", None, ">", 1)
    assert pub._alarm_name(alarm) == "psu:V"
    app.names[("psu", "V")] = "Heater voltage"
    assert pub._alarm_name(alarm) == "Heater voltage"
    assert pub._alarm_name(Alarm("psu", "V", "too hot", ">", 1)) == "too hot"


# -- pictures ----------------------------------------------------------------------


def pictures_on_server(web):
    return {p["name"]: p for p in web.status()["experiments"]["B"]["pictures"]}


def test_the_newest_picture_of_a_stream_is_sent(app, live_server, make_publisher):
    url, write, _read = live_server
    pub = make_publisher(url, write)
    pub.publish_picture("camera", "IMAGE", label="Beam", interval=3600)
    pub.publish_picture("camera", "IMAGE", channel="again", interval=0.001)
    add = app.streams[("camera", "IMAGE")]  # of the second one
    first = pub._pictures[0].add
    web = reader(live_server)
    for value in (0, 100, 200):  # before the start: only the newest one counts
        first(np.full((20, 30, 3), value, np.uint8))
        add(np.full((20, 30, 3), value, np.uint8))
    start_manual(pub)
    tick(pub)
    assert wait_until(lambda: len(pictures_on_server(web)) == 2)
    pictures = pictures_on_server(web)
    assert pictures["camera_IMAGE"]["label"] == "Beam"
    assert pictures["again"]["label"] is None
    assert abs(pictures["camera_IMAGE"]["t"] - time.time()) < 30
    jpeg = web.picture("B/camera_IMAGE")
    assert jpeg.startswith(b"\xff\xd8\xff")
    assert jpeg == to_jpeg(np.full((20, 30, 3), 200, np.uint8))

    # a new one, but only one of the two is due
    first(np.zeros((20, 30, 3), np.uint8))
    add(np.zeros((20, 30, 3), np.uint8))
    tick(pub)
    black = to_jpeg(np.zeros((20, 30, 3), np.uint8))
    assert wait_until(lambda: web.picture("B/again") == black)
    assert web.picture("B/camera_IMAGE") == jpeg


def test_a_picture_is_sent_when_the_server_is_back(
    app, restartable_server, make_publisher
):
    server, write, read = restartable_server
    server.stop()
    pub = make_publisher(server.url, write, interval=0.05)
    pub.publish_picture("camera", "IMAGE", interval=0.01)
    pub.start()
    app.streams[("camera", "IMAGE")](np.zeros((4, 4), np.uint8))
    assert wait_until(lambda: pub.status[0] == "buffering" and pub.status[1] > 0)
    server.start()
    web = WebClient(server.url, read)
    assert wait_until(lambda: "camera_IMAGE" in pictures_on_server(web), timeout=20)


def test_a_picture_without_an_answer_is_tried_again(app, make_publisher, caplog):
    pub = make_publisher("http://127.0.0.1:1", "token")
    pub.publish_picture("camera", "IMAGE", interval=0.001)
    picture = pub._pictures[0]
    worker = _Worker(
        pub.client, pub.backlog, "run", 1, [], queue.Queue(), threading.Event(),
        lambda *args: None, pub._pictures,
    )  # fmt: skip
    picture.add(np.zeros((4, 4), np.uint8))
    for _ in range(3):
        time.sleep(0.002)
        worker._send_pictures()
    assert len(picture.newest) == 1
    assert caplog.text.count("cannot send the picture 'camera_IMAGE'") == 1

    # while the data waits, pictures wait too
    worker.failures = 1
    picture.due = 0
    worker._send_pictures()
    assert picture.due == 0


def test_an_array_that_is_not_a_picture_does_not_stop_the_data(
    app, live_server, make_publisher, caplog
):
    url, write, _read = live_server
    app.values = {("psu", "V"): 1.5}
    pub = make_publisher(url, write)
    pub.publish("psu", "V")
    pub.publish_picture("scope", "TRACE", interval=0.001)
    start_manual(pub)
    web = reader(live_server)
    for value in (1.5, 2.5):
        app.values = {("psu", "V"): value}
        app.streams[("scope", "TRACE")](np.arange(10.0))
        tick(pub)
        assert wait_until(lambda value=value: last_values(web).get("psu_V") == value)
    assert wait_until(lambda: "is not a picture" in caplog.text)
    assert pictures_on_server(web) == {}


def test_publish_picture_checks(app, make_publisher):
    pub = make_publisher("http://127.0.0.1:1", "token")
    pub.publish_picture("camera", "IMAGE")
    with pytest.raises(ValueError, match="already"):
        pub.publish_picture("camera", "IMAGE")
    with pytest.raises(ValueError, match="channel name"):
        pub.publish_picture("my camera", "IMAGE")
    with pytest.raises(ValueError, match="interval"):
        pub.publish_picture("camera", "IMAGE", channel="b", interval=0)
    with pytest.raises(TypeError, match="label"):
        pub.publish_picture("camera", "IMAGE", channel="b", label=3)
    assert len(pub._pictures) == 1
