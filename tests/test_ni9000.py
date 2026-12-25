"""NI 9000 driver with a fake nidaqmx task."""

import sys

from nidaqmx.constants import TerminalConfiguration
import pytest

from hardware_control.instruments.ni import Ni_9000

# the class has the same name as its module
module = sys.modules[Ni_9000.__module__]


class Channels:
    """Only has the functions that nidaqmx has for this kind of channel."""

    def __init__(self, log, *names):
        for name in names:
            setattr(self, name, self._record(log, name))

    @staticmethod
    def _record(log, name):
        return lambda *args, **kwargs: log.append((name, args, kwargs))


class FakeTask:
    log = []
    value = 1.5

    def __init__(self):
        self.ai_channels = Channels(self.log, "add_ai_voltage_chan")
        self.ao_channels = Channels(self.log, "add_ao_voltage_chan")
        self.di_channels = Channels(self.log, "add_di_chan")
        self.do_channels = Channels(self.log, "add_do_chan")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return None

    def write(self, value):
        self.log.append(("write", value))

    def read(self):
        return self.value

    def is_task_done(self):
        return True


@pytest.fixture
def daq(monkeypatch):
    monkeypatch.setattr(module.nidaqmx, "Task", FakeTask)
    FakeTask.log = []
    return Ni_9000(
        "daq",
        "cDAQ1",
        modules=[1, 2],
        analog_channels={1: ["o0", "i1"]},
        digital_channels={2: ["o3", "i4"]},
    )


def test_analog_output_uses_the_range(daq):
    daq["CHMod1/ao0_ANALOG"] = "2.5"
    daq["CHMod1/ao0_V_MAX"] = "5"
    daq["CHMod1/ao0_V_MIN"] = "0"
    daq["CHMod1/ao0_ANALOG"] = "3"
    name = ("cDAQ1Mod1/ao0",)
    assert FakeTask.log == [
        ("add_ao_voltage_chan", name, {"min_val": -10.0, "max_val": 10.0}),
        ("write", 2.5),
        ("add_ao_voltage_chan", name, {"min_val": 0.0, "max_val": 5.0}),
        ("write", 3.0),
    ]


def test_analog_input_uses_the_terminal_configuration(daq, caplog):
    param = "CHMod1/ai1_TERMINAL_CONFIG"
    assert daq["CHMod1/ai1_ANALOG"] == "1.5"
    daq[param] = "RSE"
    daq["CHMod1/ai1_ANALOG"]
    daq[param] = "typo"
    assert "typo" in caplog.text
    assert daq[param] == "RSE"
    used = [kwargs["terminal_config"] for _, _, kwargs in FakeTask.log]
    assert used == [TerminalConfiguration.DEFAULT, TerminalConfiguration.RSE]


@pytest.mark.parametrize("value, sent", [("True", True), ("False", False), ("1", True)])
def test_digital_output(daq, value, sent):
    daq["CHMod2/do3_DIGITAL"] = value
    assert FakeTask.log == [("add_do_chan", ("cDAQ1Mod2/do3",), {}), ("write", sent)]


def test_digital_output_rejects_other_values(daq, caplog):
    daq["CHMod2/do3_DIGITAL"] = "maybe"
    assert FakeTask.log == []
    assert "maybe" in caplog.text


def test_digital_input(daq, monkeypatch):
    monkeypatch.setattr(FakeTask, "value", False)
    assert daq["CHMod2/di4_DIGITAL"] == "False"
    assert FakeTask.log == [("add_di_chan", ("cDAQ1Mod2/di4",), {})]


def test_range_defaults_and_display(daq, caplog):
    assert daq["CHMod1/ao0_V_MAX"] == 10
    assert daq["CHMod1/ao0_V_MIN"] == -10
    daq["CHMod1/ao0_V_MAX"] = "5"
    with caplog.at_level("INFO"):
        daq.command("DISPLAY_CONFIGURATION")
    assert "Mod1/ao0:5.0" in caplog.text
