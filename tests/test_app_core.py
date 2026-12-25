"""Tests for the App with real instrument threads: online state, settings and closing."""

import functools
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import numpy as np
import pytest
from setproctitle import getproctitle
import zmq

from hardware_control.base import zmq_helper
from hardware_control.base.App import App, settings_order
from hardware_control.base.Instrument import Instrument
from hardware_control.base.messages import Value, encode, topic
from hardware_control.base.parameter import Parameter


class Driver(Instrument):
    def __init__(self, name):
        super().__init__(name, "127.0.0.1:1")
        self.calls = []
        self.reachable = True
        for p in "ABC":
            self.add_parameter(
                p,
                read_command=lambda: 1,
                set_command=lambda value, p=p: self.calls.append((p, value)),
            )

    def try_connect(self):
        self._online = self.reachable
        return self._online

    def close(self):
        pass


OWN_PROCESS = "HC_TEST_APP_PROCESS"


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(zmq_helper, "CONNECTION_CHECK_INTERVAL", 0.2)
    app = App(app_name="test_app_core")
    app.zmq_timer.stop()
    app.update_instrument_timer.stop()
    yield app
    if not app.stop_threads_event.is_set():
        app.close()


def test_outputs_are_turned_on_last():
    settings = {"CH1_ENABLE": "True", "CH1_V_SET": 5, "CH2_ENABLE": 0, "RUN": "On"}
    assert settings_order(settings) == ["CH2_ENABLE", "CH1_V_SET", "CH1_ENABLE", "RUN"]


@pytest.mark.skipif(OWN_PROCESS in os.environ, reason="runs the tests below")
def test_in_own_process():
    """Only one QApplication can exist in a process, and other tests create one."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", __file__],
        env={**os.environ, OWN_PROCESS: "1", "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def handle(app, condition, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.parse_message_from_instruments()
        if condition():
            return True
        time.sleep(0.01)
    return False


def state(app, name="PSU"):
    return app.get_instrument_parameter(name, "ONLINE")


@pytest.mark.skipif(OWN_PROCESS not in os.environ, reason="needs its own process")
def test_app_online_and_settings(app, tmp_path, caplog):
    """One test, since only one App can exist in a process."""
    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"A": 1, "unknown": 2, "C": 3}))
    driver = Driver("PSU")
    driver.reachable = False
    app.add_instrument(driver)
    # one title for the program, and one for each thread
    assert getproctitle() == "hardware-control-test_app_core"
    if sys.platform == "linux":
        time.sleep(0.1)
        thread = app.threads[0].native_id
        assert Path(f"/proc/self/task/{thread}/comm").read_text() == "PSU\n"
    seen = []
    app.add_hook("PSU", "ONLINE", "post_read_hooks", lambda v: seen.append(v) or v)
    app.add_load_settings_hook("PSU", settings)

    # offline from the start, which is not reported as a change
    assert state(app) is False
    time.sleep(0.3)
    app.parse_message_from_instruments()
    assert state(app) is False and seen == []

    # settings are applied when the instrument comes online ...
    driver.reachable = True
    assert handle(app, lambda: state(app) is True, timeout=8)
    assert handle(app, lambda: len(driver.calls) == 2)
    assert driver.calls == [("A", 1), ("C", 3)]
    assert "unknown" in caplog.text

    # ... but not again for a repeated state, or when it goes offline
    subscriber = app.zmq_subscribers["PSU"]
    online = [encode(Value("ONLINE", state)) for state in (True, False, False)]
    old = [[b"PSU ONLINE True"]] * 2  # from version 4
    waiting = iter([*([topic("PSU"), *parts] for parts in online), *old])

    class Fake:
        def recv_multipart(self, flags, copy):
            try:
                return next(waiting)
            except StopIteration:
                raise zmq.Again

    app.zmq_subscribers["PSU"] = Fake()
    app.parse_message_from_instruments()
    app.zmq_subscribers["PSU"] = subscriber
    assert seen == [True, False]
    assert caplog.text.count("runs version 4.x") == 1
    assert state(app) is False
    time.sleep(0.2)
    assert len(driver.calls) == 2

    # saved settings can be loaded again
    saved_file = tmp_path / "saved.json"
    app.set_instrument_parameter("PSU", "B", 7)
    app.save_settings(saved_file)
    assert json.loads(saved_file.read_text()) == {"PSU": {"A": 1, "B": 7, "C": 3}}
    # the real online state arrives after the fake one and loads the settings again
    assert handle(app, lambda: len(driver.calls) == 5)
    assert ("B", 7) in driver.calls
    driver.calls.clear()
    app.load_settings_hook("PSU", saved_file)("True")
    assert handle(app, lambda: len(driver.calls) == 3)
    assert sorted(driver.calls) == [("A", 1), ("B", 7), ("C", 3)]

    # an error in a hook for one setting does not stop the others
    def broken(value):
        raise ValueError("broken hook")

    app.add_hook("PSU", "A", "pre_set_hooks", broken)
    driver.calls.clear()
    app.load_settings_hook("PSU", saved_file, skip_hooks=False)("True")
    assert handle(app, lambda: len(driver.calls) == 2)
    assert sorted(driver.calls) == [("B", 7), ("C", 3)]

    # a request that is not text gets an answer, and does not raise an exception
    for listener, handler in (
        (app.zmq_info, app.handle_request),
        (app.zmq_ipc, app.handle_ipc_request),
    ):
        with app.zmq_context.socket(zmq.REQ) as client:
            client.connect(listener.getsockopt_string(zmq.LAST_ENDPOINT))
            client.send(b"\xff\xfe")
            assert listener.poll(2000)
            handler()
            assert client.poll(2000)
            assert "error" in client.recv().decode().lower()

    # values keep their type in both directions, also arrays, and for spaces
    typed = Driver("TYPED")
    traces = []

    def read_trace():
        traces.append(np.random.rand(2, 10_000))
        return traces[-1]

    values = {"V": "+5.0E+00\r", "ON": "1", "TEXT": " two words ", "RAW": "1.0"}
    for p, kind, limit in (("V", float, 10), ("ON", bool, None), ("TEXT", str, None)):
        typed.add_parameter(
            p,
            read_command=lambda p=p: values[p],
            set_command=lambda value, p=p: typed.calls.append((p, value)),
            type=kind,
            maximum=limit,
        )
    typed.add_parameter("TRACE", read_trace, type=np.ndarray, copy=False)
    typed.add_parameter("RAW", lambda: values["RAW"])
    typed.add_parameter("EMPTY", lambda: "")
    app.add_instrument(typed)
    assert handle(app, lambda: state(app, "TYPED") is True)
    for p in ("EMPTY", "V", "ON", "TEXT", "RAW", "TRACE"):
        app.update_instrument_parameter("TYPED", p)
    get = functools.partial(app.get_instrument_parameter, "TYPED")
    assert handle(app, lambda: get("TRACE") is not None)
    assert [get(p) for p in ("V", "ON", "TEXT", "RAW", "EMPTY")] == [
        5.0,
        True,
        "two words",
        "1.0",
        None,
    ]
    assert np.shares_memory(get("TRACE"), traces[0])
    assert not get("TRACE").flags.writeable
    assert app.get_parameter_description("TYPED", "V").maximum == 10
    assert app.get_parameter_description("TYPED", "RAW") == Parameter()
    assert app.get_parameter_description("NOPE", "V") == Parameter()
    caplog.clear()
    for p, value in (("V", "11"), ("V", "x"), ("V", ""), ("ON", "maybe")):
        app.set_instrument_parameter("TYPED", p, value)
    assert caplog.text.count("rejected") == 4
    assert get("V", return_set_value=True) is None
    for p, value in (("V", "7"), ("ON", "off"), ("TEXT", "a b")):
        app.set_instrument_parameter("TYPED", p, value)
    assert handle(app, lambda: len(typed.calls) == 3)
    assert typed.calls == [("V", 7), ("ON", False), ("TEXT", "a b")]
    assert get("ON", return_set_value=True) is False

    # the App gets the result from the driver, and the value is read back
    results = {}

    def fail(value):
        raise RuntimeError("driver bug")

    typed.set_commands["TEXT"] = fail
    values["V"] = "8.0"
    for name, value in (("V", 8), ("TEXT", "x")):
        app.set_instrument_parameter(
            "TYPED", name, value, on_result=lambda r: results.update({r.name: r})
        )
    assert handle(app, lambda: len(results) == 2 and get("V") == 8)
    assert results["V"].done
    assert (
        results["TEXT"].status == "failed" and "driver bug" in results["TEXT"].message
    )

    # an exception in a slot is logged and the program goes on
    from PyQt6.QtCore import QTimer

    QTimer.singleShot(0, lambda: broken(1))
    app.processEvents()
    assert "Unhandled exception" in caplog.text

    # an instrument that hangs must not keep the App from closing
    hang = threading.Event()
    stuck = Driver("STUCK")
    stuck.add_parameter("HANG", set_command=lambda value: hang.wait(30))
    app.add_instrument(stuck)
    time.sleep(0.3)
    app.set_instrument_parameter("STUCK", "HANG", 1)
    saved = []
    dataset = type(
        "D", (), {"autosave_enabled": True, "autosave": lambda self: saved.append(1)}
    )()
    app.data_sets["d"] = dataset
    time.sleep(0.2)
    start = time.monotonic()
    with caplog.at_level(logging.WARNING):
        app.close()
    assert time.monotonic() - start < 8
    assert saved == [1]
    assert "STUCK" in caplog.text
    hang.set()
