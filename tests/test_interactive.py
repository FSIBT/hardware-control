"""Tests of the interactive Python tab and its short names."""

import os
import re
import subprocess
import sys
import time

from PyQt6.QtCore import QTimer
import pytest

import hardware_control as hc
from hardware_control.gui.widgets.interactive import (
    InstrumentAccess,
    InteractiveTools,
    allowed_values,
)

OWN_PROCESS = "HC_TEST_APP_PROCESS"
in_own_process = pytest.mark.skipif(
    OWN_PROCESS not in os.environ, reason="needs its own process"
)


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


class Supply(hc.Instrument):
    """A power supply that only exists in memory."""

    def __init__(self, name):
        super().__init__(name, "192.0.2.1:5000")
        self.sent = {}
        self.add_parameter(
            "CH1_V", read_command=lambda: self.sent.get("V", 0.0), type=float, unit="V"
        )
        self.add_parameter(
            "CH1_V_SET",
            set_command=self.set_voltage,
            type=float,
            unit="V",
            minimum=0,
            maximum=30,
        )
        self.add_command("CLEAR", self.sent.clear)

    def set_voltage(self, value):
        if value == 13:
            raise ValueError("bad luck")
        self.sent["V"] = value

    def establish_connection(self):
        return True

    def check_connection(self):
        return True


@pytest.fixture(scope="module")
def shared_app():
    """Only one, since Qt cannot create an application again and again."""
    app = hc.App()
    app.supply = Supply("psu")
    app.add_instrument(app.supply)
    app.add_virtual_instrument("my values", ["A"])
    app.data_sets["main"] = hc.Dataset("main", app)
    app.data_sets["main"].track_instrument("psu")
    wait_until(app, lambda: app.is_online("psu"))
    yield app
    app.close()


@pytest.fixture
def app(shared_app):
    """Give each test an App without old values and instruments of other tests."""
    yield shared_app
    wait_until(shared_app, lambda: not shared_app._requests)
    shared_app.supply.sent.clear()
    for name in ("later", "print"):
        shared_app._data.pop(name, None)
        shared_app.virtual_instruments.discard(name)
    shared_app.data_sets["main"].clear()


@pytest.fixture
def shown():
    return []


@pytest.fixture
def tools(app, shown):
    tools = InteractiveTools(app, show=shown.append)
    yield tools
    tools.close()


@pytest.fixture
def psu(tools):
    return tools.instruments["psu"]


def wait_until(app, condition, timeout=5):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "it did not happen in time"
        app.processEvents()
        time.sleep(0.005)


@in_own_process
class TestInstrument:
    def test_set_and_read(self, app, psu, shown):
        psu.CH1_V_SET = 5
        wait_until(app, lambda: app.supply.sent == {"V": 5})
        app.update_instrument_parameter("psu", "CH1_V")
        wait_until(app, lambda: psu.CH1_V == 5)
        assert psu["CH1_V"] == 5
        assert psu.CH1_V_SET == 5  # cannot be read, so the value that was set
        assert shown == []

    def test_command(self, app, psu):
        app.supply.sent["V"] = 3
        psu.CLEAR()
        wait_until(app, lambda: app.supply.sent == {})

    def test_wrong_number_of_arguments(self, psu, shown):
        psu.CLEAR(1)
        assert "needs 0 arguments" in shown[0]

    def test_value_outside_the_limits(self, app, psu, shown):
        psu.CH1_V_SET = 50
        assert "above the maximum of 30" in shown[0]
        assert app.supply.sent == {}

    def test_problem_in_the_driver(self, app, psu, shown):
        psu.CH1_V_SET = 13
        wait_until(app, lambda: shown)
        assert "bad luck" in shown[0]

    @pytest.mark.parametrize(
        ("name", "message"),
        [
            ("CH1_VSET", "Did you mean CH1_V_SET"),
            ("ch1_v_set", "Did you mean CH1_V_SET"),
            ("CH1_V", "can only be read. Did you mean CH1_V_SET"),
            ("CLEAR", "is a command"),
            ("xyz", "has no 'xyz'"),
        ],
    )
    def test_cannot_set(self, app, psu, name, message):
        with pytest.raises(AttributeError, match=message):
            setattr(psu, name, 5)
        with pytest.raises(KeyError, match=message):
            psu[name] = 5
        assert app.supply.sent == {}

    def test_cannot_read(self, psu):
        with pytest.raises(AttributeError, match="Did you mean CH1_V"):
            _ = psu.CH1V
        assert not hasattr(psu, "_repr_html_")

    def test_virtual_instrument(self, app, tools):
        values = tools.instruments["my values"]
        values.A = 7
        assert values.A == 7
        assert app.get_instrument_parameter("my values", "A") == 7

    def test_completion(self, psu):
        assert {"CH1_V", "CH1_V_SET", "CLEAR"} <= set(dir(psu))

    def test_table(self, app, psu):
        app.set_name("psu", "CH1_V", "heater voltage")
        app._store_value("psu", "CH1_V", 2.5)
        text = repr(psu)
        assert "psu (online)" in text
        assert re.search(r"^CH1_V +2.5 V +heater voltage$", text, re.MULTILINE)

    def test_remote_instrument_that_was_never_online(self, app, tools, monkeypatch):
        remote = InstrumentAccess(app, "psu", tools.show)
        monkeypatch.setattr(app, "parameters_known", lambda name: False)
        with pytest.raises(AttributeError, match="not known yet"):
            _ = remote.xyz


@in_own_process
class TestNames:
    def test_instruments(self, tools):
        assert list(tools.instruments) == ["psu", "my values"]
        assert "psu         online" in repr(tools.instruments)
        with pytest.raises(KeyError, match="Did you mean psu"):
            tools.instruments["pso"]

    def test_data(self, app, tools):
        app._store_value("psu", "CH1_V", 2.5)
        app.data_sets["main"].update_data()
        table = tools.data["main"]
        assert table["psu:CH1_V"].tolist() == [2.5]
        assert abs(table.index[0].timestamp() - time.time()) < 60
        assert table.index.tz is not None
        assert "time:time" not in table
        assert "main" in repr(tools.data)

    def test_data_without_rows(self, tools):
        assert len(tools.data["main"]) == 0

    def test_unknown_data(self, tools):
        with pytest.raises(KeyError, match="Did you mean main"):
            tools.data["mian"]
        with pytest.raises(KeyError, match="Did you mean main"):
            tools.plot("mian")

    def test_plot(self, app, tools):
        plot = tools.plot()
        assert plot.plot_set == "main"
        assert tools.plots == [plot]
        plot.close()
        wait_until(app, lambda: not tools.plots)

    def test_help(self, tools, capsys):
        tools.help_hc()
        text = capsys.readouterr().out
        assert "psu.CH1_V_SET = 5" in text
        assert 'plot("main")' in text
        for argument in ("psu", tools.instruments["psu"]):
            tools.help_hc(argument)
            text = capsys.readouterr().out
            assert "CH1_V_SET  set   float  V     0 to 30" in text
            assert "CLEAR()" in text

    def test_without_an_app(self):
        tools = InteractiveTools()
        assert set(tools.names()) == {"wait", "help_hc"}
        assert "wait(2)" in tools.help_text()

    @pytest.mark.parametrize(
        ("limits", "choices", "text"),
        [
            ((None, None), (), ""),
            ((0, None), (), "from 0"),
            ((None, 5), (), "up to 5"),
            ((0, 5), (), "0 to 5"),
            ((None, None), ("DC", "AC"), "DC, AC"),
        ],
    )
    def test_allowed_values(self, limits, choices, text):
        assert allowed_values(limits, choices) == text


@in_own_process
class TestWait:
    def test_program_goes_on(self, tools):
        calls = []
        QTimer.singleShot(10, lambda: calls.append(1))
        start = time.monotonic()
        tools.wait(0.1)
        assert calls == [1]
        assert 0.09 < time.monotonic() - start < 2

    def test_interrupt(self, tools):
        QTimer.singleShot(10, tools.interrupt)
        start = time.monotonic()
        with pytest.raises(KeyboardInterrupt):
            tools.wait(8)
        assert time.monotonic() - start < 5
        assert not tools.interrupt()  # nothing waits any more

    @pytest.mark.parametrize("seconds", [-1, float("nan"), float("inf")])
    def test_wrong_time(self, tools, seconds):
        with pytest.raises(ValueError, match="positive"):
            tools.wait(seconds)


@in_own_process
class TestConsole:
    @pytest.fixture
    def console(self, app):
        console = hc.gui.Qtconsole(app)
        wait_until(app, lambda: "In [" in console._control.toPlainText())
        yield console
        console.tools.close()
        console.kernel_client.stop_channels()
        console.kernel.shell.reset()

    def text_of(self, app, console, code):
        """Run code and return everything the tab shows afterwards."""
        console.execute(code)
        app.processEvents()
        return console._control.toPlainText()

    def test_start_text(self, app, console):
        text = console._control.toPlainText()
        assert "psu.CH1_V_SET = 5" in text
        assert len(text.splitlines()) < 25

    def test_instrument_by_name(self, app, console):
        app._store_value("psu", "CH1_V", 2.5)
        wait_until(
            app, lambda: "2.5 V" in self.text_of(app, console, "psu"), timeout=10
        )

    def test_rejected_value_is_shown(self, app, console):
        text = self.text_of(app, console, "psu.CH1_V_SET = 50")
        wait_until(app, lambda: "maximum of 30" in console._control.toPlainText())
        assert "Traceback" not in text

    def test_instrument_that_was_added_later(self, app, console):
        app.add_virtual_instrument("later", ["B"])
        console.update_names()
        assert console.kernel.shell.user_ns["later"].B is None

    def test_variable_of_the_user_is_kept(self, app, console):
        names = console.kernel.shell.user_ns
        names["later"] = 5
        app.add_virtual_instrument("later", ["B"])
        app.add_virtual_instrument("print", ["B"])
        console.update_names()
        assert names["later"] == 5
        assert "print" not in names

    def test_interrupt(self, app, console):
        QTimer.singleShot(50, console.request_interrupt_kernel)
        start = time.monotonic()
        text = self.text_of(app, console, "wait(8)")
        assert time.monotonic() - start < 5
        assert "KeyboardInterrupt" in text

    def test_starts_once_the_program_is_active(self, app, monkeypatch):
        """While macOS activates a program, an answer of the console can make it
        lose the activation: its window then takes no clicks and cannot be closed."""
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QApplication

        from hardware_control.gui.widgets import qtconsole

        monkeypatch.setattr(qtconsole, "_waits_for_activation", lambda: True)
        console = hc.gui.Qtconsole(app)
        try:
            app.processEvents()
            assert not console.kernel_client.channels_running
            QApplication.instance().applicationStateChanged.emit(
                Qt.ApplicationState.ApplicationActive
            )
            wait_until(app, lambda: "In [" in console._control.toPlainText())
        finally:
            console.tools.close()
            console.kernel_client.stop_channels()

    def test_without_an_app(self, app):
        console = hc.gui.Qtconsole(None)
        assert console.tools.app is None
        assert "psu" not in console.kernel.shell.user_ns
        console.kernel_client.stop_channels()


@in_own_process
def test_the_python_tab_has_sim(app, tools):
    from hardware_control.simulation.app_simulation import SimulationError

    sim = tools.names()["sim"]
    assert sim is app.simulation
    with pytest.raises(SimulationError, match="only in dummy mode"):
        sim.faults()


@in_own_process
def test_help_shows_sim_only_in_dummy_mode(app, tools):
    assert "sim" not in tools.help_text()
    app.dummy = True
    try:
        assert 'sim["psu"].offline()' in tools.help_text()
        assert "sim.clear()" in tools.help_text()
    finally:
        app.dummy = False


def test_no_app_no_sim():
    assert "sim" not in InteractiveTools(None).names()
