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

hc.ZMQSingleInstrument(Driver(), sys.argv[1])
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

    monkeypatch.setattr(ADAPTER, "CONNECTION_CHECK_INTERVAL", 0.2)
    monkeypatch.setattr(ADAPTER, "REMOTE_TIMEOUT", 2)
    with zmq.Context() as context, context.socket(zmq.REP) as s:
        address = f"127.0.0.1:{s.bind_to_random_port('tcp://127.0.0.1')}"
    programs = []

    def start_program():
        programs.append(
            subprocess.Popen(
                [sys.executable, "-c", REMOTE_PROGRAM, address],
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
        app.add_remote_instrument("PSU", address, timeout=0.2)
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
        program.send_signal(signal.SIGKILL)
        assert wait_for(lambda: get("ONLINE") is False)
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
