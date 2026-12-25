"""Tests for the settings that are restored after a crash."""

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
import tomllib

from fake_app import FakeApp
from PyQt6.QtCore import QCoreApplication, QObject, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
import pytest

from hardware_control.base import config, hooks
from hardware_control.base.messages import Get, Set
from hardware_control.base.parameter import Parameter
from hardware_control.base.restore import SettingsRestore, is_same
from hardware_control.base.restore_gui import RestoreMenu
from hardware_control.base.result import Status
from hardware_control.base.storage.target import Writer


class RestoreApp(QObject):
    """The methods of the App that matter here, without instruments."""

    def __init__(self, mode="always", dummy=False):
        super().__init__()
        self.fake = FakeApp(dummy)
        self.fake._online_states["PSU"] = False
        entry = self.fake._data["PSU"]["V_SET"]
        names = ["V_SET", "I_SET", "V_PROT", "CH1_ENABLE"]
        for name in names:
            self.fake._data["PSU"][name] = {
                **entry,
                "pre_set_hooks": [],
                "post_read_hooks": [],
                "widgets": [],
            }
        capabilities = self.fake._data["PSU"]["__capabilities__"]
        capabilities["set_parameters"] = names
        capabilities["read_parameters"] = ["V_SET", "I_SET", "V_PROT"]
        capabilities["descriptions"] = {
            "V_SET": Parameter(float, "V", 0, 60, restore=True),
            "I_SET": Parameter(float, "A", restore=True),
            "V_PROT": Parameter(float, "V", restore=True),
            "CH1_ENABLE": Parameter(bool, restore=True),  # still never restored
        }
        self.fake.writer = Writer()
        if mode is not None:
            config.save_restore_mode("test", mode)
        self.restore = SettingsRestore.__new__(SettingsRestore)
        self.fake.settings_restore = self.restore
        self.restore.__init__(self, "test")

    def __getattr__(self, name):
        return getattr(self.fake, name)

    def set(self, parameter, value, status=Status.DONE, **kwargs):
        self.set_instrument_parameter("PSU", parameter, value, **kwargs)
        self.answer(status)

    def answer(self, status=Status.DONE, only=None):
        for number, request in list(self._requests.items()):
            if only is None or request.result.name == only:
                self._handle_answer(number, status, "")

    def online(self, state=True):
        self._handle_value("PSU", "ONLINE", state)

    def read(self, **values):
        for name, value in values.items():
            self._handle_value("PSU", name, value)

    def take(self, kind=Set):
        """Return what was sent since the last call."""
        messages = [m for _, m in self.zmq_publisher.messages if isinstance(m, kind)]
        self.zmq_publisher.messages.clear()
        if kind is Get:
            return [m.parameter for m in messages]
        return [(m.parameter, m.value) for m in messages]

    def crash(self):
        """End without marking the settings as closed."""
        self.restore._write_later()
        self.writer.close()
        self.restore._unlock()
        self.restore._closed = True

    def end(self):
        self.restore.close()
        self.writer.close()


@pytest.fixture
def start(qapp):
    apps = []

    def start(*args, **kwargs):
        apps.append(RestoreApp(*args, **kwargs))
        return apps[-1]

    yield start
    for app in apps:
        app.end()


@pytest.fixture(scope="module")
def qapp():
    yield QApplication.instance() or QApplication([])


def saved(app):
    data = json.loads(app.restore.filename.read_text())
    return {
        name: {p: s["value"] for p, s in entry["settings"].items()}
        for name, entry in data["instruments"].items()
    }


def crashed(start, mode="always", age=0, **settings):
    """Crash a program after it set some values."""
    app = start(mode)
    app.online()
    for name, value in (settings or {"V_SET": 5, "I_SET": 1}).items():
        app.set(name, value)
    app.crash()
    if age:
        data = json.loads(app.restore.filename.read_text())
        data["instruments"]["PSU"]["alive"] -= age
        app.restore.filename.write_text(json.dumps(data))
    return app


def test_off_by_default(start):
    app = start(None)
    app.online()
    app.set("V_SET", 5)
    app.crash()
    assert not app.restore.directory.exists()


def test_only_values_that_differ_are_set(start):
    crashed(start, V_SET=5, V_PROT=20, CH1_ENABLE=True, I_SET=1)
    app = start()
    assert app.take() == []
    app.online()
    # the state of an output is not needed
    assert sorted(app.take(Get)) == ["I_SET", "V_PROT", "V_SET"]
    app.read(V_SET=0.0, V_PROT=10.0)
    assert app.take() == []  # one is missing
    app.read(I_SET=1.0)
    assert app.take() == [("V_PROT", 20), ("V_SET", 5)]  # limits first
    app.answer()
    assert app.restore.pending == {}
    app.restore._write_later()
    app.writer.wait()
    assert saved(app)["PSU"] == {
        "V_SET": 5,
        "V_PROT": 20,
        "CH1_ENABLE": True,
        "I_SET": 1,
    }
    # only once
    app.online(False)
    app.online()
    assert app.take() == []


def test_values_that_were_not_set_are_not_saved(start):
    app = crashed(start, V_SET=5)
    app = start()
    app.set("I_SET", 3, Status.FAILED)
    app.set("V_SET", 99)  # above the limit
    assert app.restore.current == {}


def test_after_a_normal_end_nothing_is_restored(start):
    app = start()
    app.online()
    app.set("V_SET", 5)
    app.end()
    app = start()
    assert app.restore.pending == {}
    # but there is an old file to look at
    assert (app.restore.directory / "settings.1.json").exists()


def test_five_old_files(start):
    for value in range(8):
        crashed(start, "ask", V_SET=value)
    old = sorted(p.name for p in start().restore.directory.glob("settings.*.json"))
    assert old == [f"settings.{i}.json" for i in range(1, 6)]


def test_a_value_set_by_on_online_does_not_hide_a_difference(start):
    crashed(start, V_SET=5)
    app = start()
    app.on_online("PSU", lambda: app.set_instrument_parameter("PSU", "V_SET", 0))
    app.online()
    # 5 can still be the old value, read before the 0 is set
    app.read(V_SET=5.0)
    assert app.take() == [("V_SET", 0), ("V_SET", 5)]


def test_no_answer_to_read(start, monkeypatch):
    monkeypatch.setattr("hardware_control.base.restore.READ_TIMEOUT", 0)
    crashed(start, V_SET=5)
    app = start()
    app.online()
    end = time.monotonic() + 5
    sent = []
    while not sent and time.monotonic() < end:
        QCoreApplication.processEvents()
        sent = app.take()
    assert sent == [("V_SET", 5)]


def test_offline_again(start):
    crashed(start, V_SET=5, I_SET=1)
    app = start()
    app.online()
    app.read(V_SET=0.0, I_SET=0.0)
    app.answer(only="V_SET")
    app.answer(Status.FAILED)
    assert list(app.restore.pending["PSU"]) == ["I_SET"]
    app.take()
    app.online(False)
    app.online()
    app.read(I_SET=0.0)
    assert app.take() == [("I_SET", 1)]
    app.answer(Status.FAILED)
    # a newer value wins
    app.set("I_SET", 2)
    app.take()
    app.online(False)
    app.online()
    assert app.take() == [] and app.restore.pending == {}
    assert app.restore.current["PSU"]["I_SET"].given == 2


def test_second_crash_before_the_restore(start):
    crashed(start, V_SET=5)
    for _ in range(2):
        app = start()
        app.fake._data["OTHER"] = app.fake._data["PSU"]
        app.restore.record("OTHER", "X", app.restore.pending["PSU"]["V_SET"])
        app.crash()
        assert saved(app)["PSU"] == {"V_SET": 5}
        assert "OTHER" in saved(app)


def test_hooks(start):
    """The hooks are used once, so that limits and ramps still work."""
    app = start()
    app.fake._data["PSU"]["V_SET"]["pre_set_hooks"] = [hooks.scaling_converter(0.1)]
    app.fake._data["PSU"]["I_SET"]["pre_set_hooks"] = [hooks.scaling_converter(0.1)]
    app.online()
    app.set("V_SET", 50)
    app.set("I_SET", 3, skip_hooks=True)
    first = app.take()
    app.crash()
    app = start()
    for name in ("V_SET", "I_SET"):
        app.fake._data["PSU"][name]["pre_set_hooks"] = [hooks.scaling_converter(0.1)]
    app.online()
    app.read(V_SET=0.0, I_SET=0.0)
    assert app.take() == first
    app.answer()
    app.crash()
    # a lower limit in the program
    app = start()
    app.set_limits("PSU", "V_SET", maximum=10)
    app.online()
    app.read(V_SET=0.0, I_SET=0.0)
    assert [name for name, _ in app.take()] == ["I_SET"]


def test_ask(start):
    crashed(start, "ask", V_SET=5, I_SET=1, CH1_ENABLE=True)
    app = start("ask")
    QCoreApplication.processEvents()
    dialog = app.restore.dialog
    assert dialog.isVisible() and not dialog.isModal()
    assert dialog._items["PSU", "V_SET"].text(1) == "5 V"
    assert dialog._items["PSU", "V_SET"].text(2) == "offline"
    assert "not restored" in dialog._items["PSU", "CH1_ENABLE"].text(0)
    app.online()
    app.read(V_SET=2.0)
    dialog.refresh()
    assert dialog._items["PSU", "V_SET"].text(2) == "2 V"
    assert app.take() == []

    dialog._items["PSU", "I_SET"].setCheckState(0, Qt.CheckState.Unchecked)
    dialog.refresh()
    QTest.keyClick(dialog, Qt.Key.Key_Return)  # nothing by accident
    assert app.restore.undecided()
    dialog.restore_button.click()
    assert app.restore.dialog is None
    app.read(V_SET=2.0)
    assert app.take() == [("V_SET", 5)]
    app.answer()
    assert "I_SET" not in app.restore.current["PSU"]


def test_decline(start):
    crashed(start, "ask")
    app = start("ask")
    app.restore.show_dialog()
    app.restore.dialog.close()  # decides nothing
    assert app.restore.undecided()
    app.restore.show_dialog()
    app.restore.dialog.decline_button.click()
    app.online()
    assert app.take() == [] and not app.restore.undecided()
    app.writer.wait()
    assert saved(app) == {}


@pytest.mark.parametrize("age", [25 * 3600, -3600])
def test_always_asks_for_old_values(start, age):
    crashed(start, age=age)
    app = start()
    app.online()
    assert app.take() == [] and app.restore.dialog.isVisible()


def test_two_programs(start, caplog):
    first, second = start(), start()
    assert first.restore.is_saving and not second.restore.is_saving
    assert "another program" in caplog.text
    second.restore.set_mode("off")
    assert first.restore.directory.exists()


def test_dummy_mode_saves_nothing(start):
    app = start(dummy=True)
    assert not app.restore.is_saving and not app.restore.directory.exists()


@pytest.mark.parametrize("text", ["", "{", "[]", '{"format": 99}', '{"format": 1}'])
def test_broken_file(start, caplog, text):
    app = crashed(start)
    app.restore.filename.write_text(text)
    app = start()
    assert app.restore.pending == {} and "Cannot restore" in caplog.text
    app.online()
    app.set("V_SET", 1)
    app.crash()
    assert saved(app)["PSU"] == {"V_SET": 1}


def test_menu(start):
    crashed(start, "ask")
    app = start("ask")
    app.settings_restore = app.restore
    menu = RestoreMenu(app)
    actions = menu.actions_by_mode
    assert menu.show_action.isEnabled()
    actions["off"].trigger()
    assert not app.restore.directory.exists()
    assert config.restore_config("test") == {"mode": "off"}
    app.online()
    app.set("V_SET", 7)
    actions["always"].trigger()  # also saves what was set before
    app.writer.wait()
    assert saved(app)["PSU"] == {"V_SET": 7}
    # a file that cannot be changed
    config.config_file("test").write_text("restore = {mode = 'always'}")
    actions["off"].trigger()
    assert app.restore.mode == "always" and actions["always"].isChecked()


@pytest.mark.parametrize(
    "text",
    [
        "",
        "# mine\n[history]\nenabled = true\nmode = 1\n",
        '[restore]\nmax_age_hours = 3 # why\nmode = "ask"  \n\n[logging]\nbackups = 2\n',
        "[ restore ] # x\nmax_age_hours = 3\n[logging]\nbackups = 2",
        "a = '''\n[restore]\n'''\n",
    ],
)
def test_change_the_configuration_file(text):
    file = config.config_file("test")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)
    before = tomllib.loads(text)
    if "'''" in text:
        with pytest.raises(config.ConfigError):
            config.save_restore_mode("test", "always")
        assert file.read_text() == text
        return
    config.save_restore_mode("test", "always")
    after = file.read_text()
    assert tomllib.loads(after).pop("restore")["mode"] == "always"
    assert before.get("history") == tomllib.loads(after).get("history")
    assert before.get("logging") == tomllib.loads(after).get("logging")
    assert all(part in after for part in ("# mine", "# why", "# x") if part in text)


def test_the_configuration_file_can_be_a_link(tmp_path):
    file = config.config_file("test")
    file.parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / "real.toml").write_text("")
    file.symlink_to(tmp_path / "real.toml")
    config.save_restore_mode("test", "ask")
    assert file.is_symlink() and "ask" in (tmp_path / "real.toml").read_text()


@pytest.mark.parametrize("line", ["mode = 'yes'", "max_age_hours = 0", "other = 1"])
def test_mistakes_in_the_configuration_file(line):
    file = config.config_file("test")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(f"[restore]\n{line}\n")
    with pytest.raises(config.ConfigError):
        config.restore_config("test")


def test_is_same():
    assert is_same(5, 5.0) and is_same("A", "A") and is_same(True, True)
    assert not is_same(1, True) and not is_same(None, 0) and not is_same("1", 1)
    assert not is_same(5.1, 5)


PROGRAM = """
    import sys, os
    from PyQt6.QtCore import QTimer
    from hardware_control.base.App import App
    from hardware_control.base.Instrument import Instrument

    class Psu(Instrument):
        def __init__(self):
            super().__init__("psu")
            self.value = 0.0
            self.add_parameter("V", read_command=lambda: self.value,
                               set_command=self.set, type=float, restore=True)
        def set(self, value):
            self.value = value
            print("set", value, flush=True)
        def establish_connection(self):
            return True
        def cleanup_connection(self):
            pass

    app = App(app_name="crashing")
    app.add_instrument(Psu())
    if sys.argv[1] == "crash":
        app.on_online("psu", lambda: app.set_instrument_parameter("psu", "V", 4))
    else:
        app.on_online("psu", lambda: QTimer.singleShot(2000, app.quit))
        app.aboutToQuit.connect(app.close)
    app.exec()
"""


@pytest.mark.skipif(sys.platform == "win32", reason="uses kill")
def test_a_real_crash(tmp_path):
    """Kill a program and start it again."""
    program = tmp_path / "program.py"
    program.write_text(textwrap.dedent(PROGRAM))
    names = ("XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME")
    environment = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        **{name: str(tmp_path) for name in names},
    }
    folder = tmp_path / "hardware-control"
    folder.mkdir()
    (folder / "crashing.toml").write_text('[restore]\nmode = "always"\n')

    def run(what):
        return subprocess.Popen(
            [sys.executable, str(program), what],
            env=environment,
            stdout=subprocess.PIPE,
            text=True,
        )

    file = folder / "settings" / "crashing" / "settings.json"
    with run("crash") as process:
        end = time.monotonic() + 30
        while time.monotonic() < end and process.poll() is None:
            if file.exists() and '"V"' in file.read_text():
                break
            time.sleep(0.1)
        process.send_signal(signal.SIGKILL)
    assert '"V"' in file.read_text()
    with run("again") as process:
        assert "set 4" in process.communicate(timeout=40)[0]
    assert json.loads(file.read_text())["closed"] is True
    with run("again") as process:
        assert "set" not in process.communicate(timeout=40)[0]
