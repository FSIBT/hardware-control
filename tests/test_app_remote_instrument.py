"""Tests for an App whose remote instrument starts late, crashes and restarts."""

import json
import os
import signal
import subprocess
import sys
import time

import pytest
import zmq

import hardware_control as hc
from hardware_control.base.App import App
from hardware_control.base.gui_control import ValidatedControl

OWN_PROCESS = "HC_TEST_APP_PROCESS"
ADAPTER = sys.modules[hc.ZMQRemoteAdapter.__module__]

TOKEN = "a long text that nobody can guess"

# writes everything it is told to stdout
REMOTE_PROGRAM = """
import sys
import hardware_control as hc

class Driver(hc.Instrument):
    def __init__(self):
        super().__init__("PSU", "127.0.0.1:1")
        self.v = "0"
        self.add_parameter("V", read_command=lambda: self.v, set_command=self.set_v)
        self.add_command("RESET", lambda: print("RESET", flush=True))

    def set_v(self, value):
        self.v = value
        print("V", value, flush=True)

    def establish_connection(self):
        return True

    def close(self):
        print("closed", flush=True)

hc.ZMQSingleInstrument(Driver(), sys.argv[1], *sys.argv[2:])
"""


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


@pytest.mark.skipif(OWN_PROCESS not in os.environ, reason="needs its own process")
def test_remote_program_starts_late_and_restarts(tmp_path, monkeypatch, caplog):
    """One test, since only one App can exist in a process."""
    from PyQt6.QtWidgets import QGroupBox

    monkeypatch.setattr(ADAPTER, "RETRY_INTERVAL", 0.1)
    with zmq.Context() as context, context.socket(zmq.REP) as s:
        address = f"127.0.0.1:{s.bind_to_random_port('tcp://127.0.0.1')}"
    programs = []

    def start_program():
        programs.append(
            subprocess.Popen(
                [sys.executable, "-c", REMOTE_PROGRAM, address, TOKEN],
                stdout=subprocess.PIPE,
                text=True,
            )
        )
        return programs[-1]

    app = App()

    def wait_for(condition, timeout=15):
        end = time.monotonic() + timeout
        while time.monotonic() < end and not condition():
            app.processEvents()
            time.sleep(0.01)
        return condition()

    def get(parameter):
        return app.get_instrument_parameter("PSU", parameter)

    class Control(ValidatedControl, QGroupBox):
        _required_parameters = ["V", "W"]

    try:
        app.add_remote_instrument("BAD", "no-port")
        assert "invalid address" in caplog.text and app.list_instruments() == []

        # the program is not running: everything can be set up
        start = time.monotonic()
        app.add_remote_instrument("PSU", address, timeout=0.2, token=TOKEN)
        assert time.monotonic() - start < 2
        assert get("ONLINE") is False
        settings = tmp_path / "settings.json"
        settings.write_text(json.dumps({"V": 3}))
        app.add_load_settings_hook("PSU", settings)
        seen = []
        app.add_hook("PSU", "V", "post_read_hooks", lambda v: seen.append(v) or v)
        control = Control(app, "PSU", "test")
        label = hc.gui.HCLabel(app, "PSU", "V", "V")
        missing = hc.gui.HCLabel(app, "PSU", "TYPO", "TYPO")
        button = hc.gui.HCPushButton(app, "PSU", "RESET", "Reset")
        label.show()
        missing.show()
        late = hc.gui.HCDoubleSpinComboBox(app, "PSU", "TYPO2", "T", {"V": 1})
        late.spin.show()
        late.combo.show()
        one, everything = hc.Dataset("one", app), hc.Dataset("all", app)
        one.track_instrument("PSU", "V")
        everything.track_instrument("PSU")
        results = []
        app.set_instrument_parameter("PSU", "V", 9, on_result=results.append)
        app.call_instrument_command("PSU", "RESET", on_result=results.append)
        assert [r.status for r in results] == ["failed", "failed"]
        assert "offline" in app._check_settable("PSU", "V", 9)
        assert "offline" in app._check_callable("PSU", "RESET")
        assert "offline" in app._check_readable("PSU", "V")
        assert app._check_readable("PSU", "ONLINE") is None

        # it starts: settings are loaded and values arrive
        program = start_program()
        assert wait_for(lambda: get("ONLINE") is True)
        assert program.stdout.readline() == "V 3\n"
        assert wait_for(lambda: get("V") == 3)
        assert seen[-1] == 3 and "3" in label.text()
        button.click()
        assert program.stdout.readline() == "RESET\n"
        assert missing.isHidden() and not label.isHidden()
        assert late.spin.isHidden() and late.combo.isHidden()
        assert not app.is_parameter("PSU", "TYPO")
        # the same if the parameters are known already
        known = hc.gui.HCDoubleSpinComboBox(app, "PSU", "TYPO3", "T", {"V": 1})
        assert known.spin.isHidden() and known.combo.isHidden()
        assert "no parameter/command 'TYPO'" in caplog.text
        assert (
            "missing required parameters" in caplog.text
            and "W (readable)" in caplog.text
        )
        assert {p for _, p, _ in everything.instruments} == {"V", "ONLINE"}
        assert one.instruments == [("PSU", "V", 1)]

        # it crashes
        lost = []
        program.send_signal(signal.SIGSTOP)
        app.set_instrument_parameter("PSU", "V", 1, on_result=lost.append)
        program.send_signal(signal.SIGKILL)
        assert wait_for(lambda: get("ONLINE") is False, timeout=3)
        assert lost[0].status == "failed" and "lost the connection" in lost[0].message
        assert "Lost the connection" in caplog.text

        # and comes back, again with the settings
        program = start_program()
        assert wait_for(lambda: get("ONLINE") is True)
        assert program.stdout.readline() == "V 3\n"
        app.set_instrument_parameter("PSU", "V", 4)
        assert program.stdout.readline() == "V 4\n"
        assert wait_for(lambda: get("V") == 4)
        assert control is not None

        # a normal end of the App also ends the program
        app.close()
        assert program.wait(timeout=10) == 0
        assert program.stdout.read() == "closed\n"
    finally:
        for program in programs:
            program.kill()
            program.wait()
            program.stdout.close()


APP_PROGRAM = """
import sys
from PyQt6.QtCore import QTimer
import hardware_control as hc

address, token, value, end = sys.argv[1:]
app = hc.App()
app.add_remote_instrument("PSU", address, token=token or None)

def step():
    if app.is_online("PSU"):
        timer.stop()
        app.set_instrument_parameter("PSU", "V", int(value), on_result=done)

def done(result):
    print(result.status, flush=True)
    if end == "close":
        app.close()
        app.quit()

timer = QTimer()
timer.timeout.connect(step)
timer.start(20)
app.exec()
"""


@pytest.mark.parametrize("token", ["", TOKEN])
def test_killed_app_can_connect_again(token):
    with zmq.Context() as context, context.socket(zmq.REP) as s:
        address = f"127.0.0.1:{s.bind_to_random_port('tcp://127.0.0.1')}"
    programs = []

    def start(code, *args):
        programs.append(
            subprocess.Popen(
                [sys.executable, "-c", code, address, *args],
                stdout=subprocess.PIPE,
                text=True,
                env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            )
        )
        return programs[-1]

    try:
        remote = start(REMOTE_PROGRAM, *([token] if token else []))
        for i in range(2):
            app = start(APP_PROGRAM, token, str(i), "wait")
            assert app.stdout.readline() == "done\n"
            assert remote.stdout.readline() == f"V {i}\n"
            app.kill()
            app.wait()
        app = start(APP_PROGRAM, token, "7", "close")
        assert remote.stdout.readline() == "V 7\n"
        assert app.wait(timeout=10) == 0
        assert remote.wait(timeout=10) == 0
        assert remote.stdout.read() == "closed\n"
    finally:
        for program in programs:
            program.kill()
            program.wait()
            program.stdout.close()


DUMMY_REMOTE = """
import sys
import hardware_control as hc

class Driver(hc.Instrument):
    def __init__(self):
        super().__init__("PSU", "127.0.0.1:1")
        self.add_parameter("V", "V?", "V {}", dummy_return="0", type=float)

    def establish_connection(self):
        return True

    def close(self):
        print("closed", flush=True)

hc.ZMQSingleInstrument(Driver(), sys.argv[1], dummy=True)
"""

DUMMY_APP = """
import sys
from PyQt6.QtCore import QTimer
import hardware_control as hc

address, dummy = sys.argv[1], sys.argv[2] == "dummy"
app = hc.App(dummy=dummy)
app.add_remote_instrument("PSU", address, timeout=5)
print("connected", app._remote_instruments["PSU"].connected, flush=True)
if not dummy:
    print("health", app._remote_instruments["PSU"].dummy_differs, flush=True)
    sys.exit()

def done(result):
    print(result.status, flush=True)
    sim = app.simulation
    fault = sim.trigger("PSU", "offset", parameter="V", value=1.0)
    print("active", [(r["id"], r["fault"]) for r in sim.active()], flush=True)
    sim.clear(fault)
    print("active", sim.active(), flush=True)
    app.close()
    app.quit()

app.set_instrument_parameter("PSU", "V", 2.0, on_result=done)
QTimer.singleShot(10000, app.quit)
app.exec()
"""


def test_dummy_app_and_dummy_remote_program():
    with zmq.Context() as context, context.socket(zmq.REP) as s:
        address = f"127.0.0.1:{s.bind_to_random_port('tcp://127.0.0.1')}"
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}

    def start(code, *args):
        return subprocess.Popen(
            [sys.executable, "-c", code, address, *args],
            stdout=subprocess.PIPE,
            text=True,
            env=env,
        )

    remote = start(DUMMY_REMOTE)
    try:
        # an App that is not in dummy mode does not use it
        real = start(DUMMY_APP, "real")
        out, _ = real.communicate(timeout=30)
        assert out.split("\n")[:2] == ["connected False", "health True"]
        app = start(DUMMY_APP, "dummy")
        out, _ = app.communicate(timeout=30)
        assert out.split("\n")[:4] == [
            "connected True",
            "done",
            "active [(1, 'offset')]",
            "active []",
        ], out
        assert remote.wait(timeout=10) == 0
        assert remote.stdout.read() == "closed\n"
    finally:
        remote.kill()
        remote.wait()
        remote.stdout.close()
