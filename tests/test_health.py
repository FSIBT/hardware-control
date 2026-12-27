"""Tests for the health monitor and its widget, with real instrument threads."""

import gc
import os
import subprocess
import sys
import threading
import time

import pytest
from PyQt6.QtWidgets import QLabel, QTabWidget

from hardware_control.base import zmq_helper
from hardware_control.base.App import App
from hardware_control.base.health import NOT_RESPONDING_TIME, HealthMonitor
from hardware_control.base.Instrument import Instrument
from hardware_control.gui.widgets.health import HealthWidget

OWN_PROCESS = "HC_TEST_APP_PROCESS"
needs_app = pytest.mark.skipif(
    OWN_PROCESS not in os.environ, reason="needs its own process"
)


class Driver(Instrument):
    def __init__(self, name, reachable=True):
        super().__init__(name, "127.0.0.1:1")
        self.reachable = reachable
        self.busy = threading.Event()
        self.release = threading.Event()
        self.add_parameter("WAIT", read_command=self.wait)
        self.add_parameter("SPIN", read_command=self.spin)
        self.add_parameter("A", read_command=lambda: 1)
        self.add_parameter("B", read_command=lambda: 1)

    def establish_connection(self):
        return self.reachable

    def cleanup_connection(self):
        pass

    def wait(self):
        self.busy.set()
        self.release.wait(10)
        return 1

    def spin(self):
        end = time.monotonic() + 0.3
        while time.monotonic() < end:
            pass
        return 1

    def close(self):
        self.release.set()


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setattr(zmq_helper, "CONNECTION_CHECK_INTERVAL", 0.2)
    gc.collect()  # Qt crashes if an old App is deleted while a new one exists
    app = App(app_name="test_health")
    app.zmq_timer.stop()
    app.update_instrument_timer.stop()
    yield app
    app.close()


@pytest.mark.skipif(OWN_PROCESS in os.environ, reason="runs the tests below")
def test_in_own_process():
    """Only one QApplication can exist in a process, and other tests create one."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", __file__],
        env={**os.environ, OWN_PROCESS: "1", "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def wait_until(app, predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.parse_message_from_instruments()
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def states(monitor):
    return {i.name: i.state for i in monitor.collect()[1]}


@needs_app
def test_states_and_ages(app):
    app.add_instrument(Driver("good"))
    app.add_instrument(Driver("bad", reachable=False))
    app.add_virtual_instrument("virtual", ["x"])
    monitor = HealthMonitor(app)
    assert monitor.collect()[1][0].last_message is None
    assert wait_until(app, lambda: states(monitor)["good"] == "online")
    assert wait_until(app, lambda: len(app.last_messages) == 2)
    assert states(monitor) == {"good": "online", "bad": "offline"}
    good = monitor.collect()[1][0]
    assert good.name == "good" and not good.remote
    assert 0 <= good.last_message < 2
    assert good.queue == 0


@needs_app
def test_online_state_does_not_depend_on_hooks(app):
    app.add_instrument(Driver("good"))
    app.add_hook("good", "ONLINE", "post_read_hooks", lambda value: None)
    monitor = HealthMonitor(app)
    assert wait_until(app, lambda: states(monitor)["good"] == "online")


@needs_app
def test_busy_instrument_has_a_queue_and_is_not_responding(app, monkeypatch):
    driver = Driver("slow")
    app.add_instrument(driver)
    monitor = HealthMonitor(app)
    assert wait_until(app, lambda: states(monitor)["slow"] == "online")
    app.update_instrument_parameter("slow", "WAIT")
    assert driver.busy.wait(5)
    # requests that arrive while the driver waits are only sorted in later
    adapter = app.threads[0]
    adapter.priority_queue[0].extend(["get A", "get B"])
    slow = monitor.collect()[1][0]
    assert slow.queue == 2 and slow.state == "online"
    app.parse_message_from_instruments()
    app.last_messages["slow"] -= NOT_RESPONDING_TIME + 1
    slow = monitor.collect()[1][0]
    assert slow.state == "not responding"
    assert slow.last_message > NOT_RESPONDING_TIME
    driver.release.set()
    assert wait_until(app, lambda: states(monitor)["slow"] == "online")
    assert wait_until(app, lambda: monitor.collect()[1][0].queue == 0)


@needs_app
def test_stopped_thread(app):
    app.add_instrument(Driver("a"))
    monitor = HealthMonitor(app)
    app.threads[0].stop = threading.Event()
    app.threads[0].stop.set()
    app.threads[0].join(5)
    a = monitor.collect()[1][0]
    assert a.state == "stopped" and a.cpu is None


@needs_app
@pytest.mark.skipif(sys.platform == "darwin", reason="no CPU time per thread")
def test_cpu_belongs_to_the_right_thread(app):
    app.add_instrument(Driver("spin"))
    app.add_instrument(Driver("idle"))
    monitor = HealthMonitor(app)
    assert wait_until(app, lambda: states(monitor)["spin"] == "online")
    monitor.reset()
    program, instruments = monitor.collect()
    assert program.cpu is None and instruments[0].cpu is None  # nothing to compare
    app.update_instrument_parameter("spin", "SPIN")
    time.sleep(0.5)
    program, (spin, idle) = monitor.collect()
    assert spin.cpu > 20  # 0.3 s of 0.5 s
    assert idle.cpu < spin.cpu / 2
    assert program.cpu > 20


@needs_app
def test_program(app):
    program, instruments = HealthMonitor(app).collect()
    assert instruments == []
    assert program.memory > 2**20
    assert program.threads >= 1
    assert 0 <= program.uptime < 60


@needs_app
def test_failing_psutil_gives_unknown_values(app, monkeypatch):
    import psutil

    def denied(*args):
        raise psutil.AccessDenied

    app.add_instrument(Driver("a"))
    monitor = HealthMonitor(app)
    for name in ("cpu_times", "threads", "memory_info", "num_threads"):
        monkeypatch.setattr(monitor._process, name, denied)
    for _ in range(2):
        program, (a,) = monitor.collect()
        assert program.cpu is program.memory is program.threads is a.cpu is None


@needs_app
def test_remote_instrument_that_is_not_running(app):
    app.add_remote_instrument("far", "127.0.0.1:1", timeout=0)
    (far,) = HealthMonitor(app).collect()[1]
    assert far.remote and far.state == "offline"
    assert far.queue is far.cpu is far.last_message is None


@needs_app
def test_remote_instrument_of_the_other_mode(app, monkeypatch):
    from hardware_control.gui.widgets.health import STATE_COLORS, STATE_HELP

    monkeypatch.setattr(app, "dummy", True)
    app.add_remote_instrument("far", "127.0.0.1:1", timeout=0)
    remote = app._remote_instruments["far"]
    assert remote.dummy is True
    remote.dummy_differs = True
    (far,) = HealthMonitor(app).collect()[1]
    assert far.state == "dummy mode differs"
    assert "dummy mode" in STATE_HELP[far.state] and far.state in STATE_COLORS


@needs_app
def test_widget_collects_only_while_visible(app):
    app.add_instrument(Driver("good"))
    app.add_instrument(Driver("bad", reachable=False))
    assert wait_until(app, lambda: app.is_online("good") and len(app.last_messages) > 1)
    widget = HealthWidget(app, interval=0.05)
    calls = []
    refresh = widget.monitor.collect
    widget.monitor.collect = lambda: calls.append(1) or refresh()
    tabs = QTabWidget()
    tabs.addTab(QLabel("first"), "First")
    tabs.addTab(widget, "Health")
    tabs.show()
    assert not wait_until(app, lambda: calls, timeout=0.3)

    tabs.setCurrentWidget(widget)
    assert wait_until(app, lambda: len(calls) > 2)
    texts = [
        [widget.table.item(row, column).text() for column in range(5)]
        for row in range(2)
    ]
    assert texts[0][:2] == ["good", "online"] and texts[1][:2] == ["bad", "offline"]
    assert texts[0][2].endswith("s ago") and texts[0][3] == "0"
    assert "memory" in widget.program_label.text()
    assert "less than 1m" in widget.program_label.text()

    app.add_instrument(Driver("new"))  # is shown without any further steps
    assert wait_until(app, lambda: widget.table.rowCount() == 3)

    tabs.setCurrentIndex(0)
    calls.clear()
    assert not wait_until(app, lambda: calls, timeout=0.3)
    assert not widget.timer.isActive()
    tabs.close()
