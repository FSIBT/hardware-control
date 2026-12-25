"""Every control must work with every driver that its documentation names."""

import importlib
import inspect
import os
import pkgutil
import re
import subprocess
import sys

import numpy as np
import pytest

import hardware_control.gui.controls as controls_package
from hardware_control.base.gui_control import ValidatedControl, for_channels

OWN_PROCESS = "HC_TEST_APP_PROCESS"

ANALOG = {"TYPE": "ANALOG", "LABEL": "a", "UNITS": "V", "OPTIONS": {}}
# arguments for the controls, by control and driver, or for all drivers
CONTROL_ARGUMENTS = {
    ("Oscilloscope", "Keysight_4000X"): {"channels": [1, 2], "units": ["V", "V"]},
    ("Oscilloscope", "Rigol_DS1000Z"): {
        "channels": [1, 2, 3, 4],
        "units": ["V"] * 4,
        "instrument_type": "rigol",
    },
    ("Oscilloscope", "Picoscope"): {
        "channels": [0, 1],
        "units": ["V", "V"],
        "instrument_type": "picoscope",
    },
    ("FunctionGenerator", "Keysight_33500B"): {"num_channels": 1},
    "KeysightPowerSupply": {
        "channels": [1, 2, 3],
        "channel_colors": ["red", "blue", "green"],
    },
    "MultiPowerSupply": {
        "channels": [1],
        "show_VI_limits": True,
        "enable_power_buttons": "both",
    },
    "TempMonitor": {"channel_list": ["A"]},
    "TempMonitor_Adam": {"channel_list": [1, 2]},
    "IOModule": {"channel_data": {"x": {"DIR": "INPUT", "ID_STR": "CH1", **ANALOG}}},
}
DRIVER_ARGUMENTS = {"Picoscope": ("2000a", [0, 1])}


def documented_drivers():
    """Yield all (control, "module.Driver") pairs from the See Also sections."""
    for module in pkgutil.iter_modules(controls_package.__path__):
        module = importlib.import_module(f"{controls_package.__name__}.{module.name}")
        for name, cls in inspect.getmembers(module, inspect.isclass):
            if cls.__module__ == module.__name__ and issubclass(cls, ValidatedControl):
                for path in re.findall(
                    r"hardware_control\.instruments\.[\w.]+", cls.__doc__ or ""
                ):
                    yield pytest.param(cls, path, id=f"{name}-{path.split('.')[-1]}")


def documented_driver(path):
    module, name = path.rsplit(".", 1)
    return getattr(importlib.import_module(module), name)


@pytest.mark.parametrize("control, path", list(documented_drivers()))
def test_documented_driver_exists(control, path):
    assert inspect.isclass(documented_driver(path))


def test_for_channels():
    names = ["TIMEBASE", "CH{ch}_OFFSET"]
    assert for_channels(names, [1, 2]) == ["TIMEBASE", "CH1_OFFSET", "CH2_OFFSET"]


def test_optional_parameters_are_documented_but_not_required():
    class Control(ValidatedControl):
        """Doc."""

        _optional_parameters = ["LABEL"]

    assert "Optional" in Control.__doc__ and "``LABEL``" in Control.__doc__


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


@pytest.fixture(scope="module")
def app():
    from hardware_control.base.App import App

    # it adds old names to PyQt6, which can hide errors
    assert "qtpy" not in sys.modules
    app = App()
    app.zmq_timer.stop()
    app.update_instrument_timer.stop()
    yield app
    app.close()


def add(app, driver, **kwargs):
    """Register the parameters of a driver without starting its thread."""
    name = f"instrument-{len(app._data)}"
    arguments = DRIVER_ARGUMENTS.get(driver.__name__)
    if arguments is None:
        arguments = ("127.0.0.1:1",)
        if len(inspect.signature(driver.__init__).parameters) < 3:
            arguments = ()
    instrument = driver(name, *arguments, **kwargs)
    app._data[name] = {}
    app.register_parameters_and_commands(name, *instrument.list_parameters())
    return name


own_process = pytest.mark.skipif(
    OWN_PROCESS not in os.environ, reason="needs its own process"
)


@own_process
@pytest.mark.parametrize("control, path", list(documented_drivers()))
def test_control_accepts_driver(app, control, path, caplog):
    driver = documented_driver(path)
    name = add(app, driver)
    caplog.clear()
    arguments = CONTROL_ARGUMENTS.get(
        (control.__name__, driver.__name__), CONTROL_ARGUMENTS.get(control.__name__, {})
    )
    control(app, name, **arguments)
    assert "qtpy" not in sys.modules
    assert [r.message for r in caplog.records if r.levelname == "ERROR"] == []


@own_process
def test_optional_widgets_are_hidden_and_not_updated(app):
    from hardware_control.gui.controls.Oscilloscope import Oscilloscope
    from hardware_control.instruments import Rigol_DS1000Z

    name = add(app, Rigol_DS1000Z)
    scope = Oscilloscope(app, name, [1], ["V"], instrument_type="rigol")
    # the plot also works with a single channel
    scope.disp.user_range_btn.setChecked(True)
    for trace in ("[[0, 1], [2, 3]]", np.array([[0, 1], [2, 3]])):
        assert scope.disp.load_waveform(1, trace).tolist() == [[0, 1], [2, 3]]
    channel = scope.channel_widgets[0]
    assert not channel.impedance._visible and channel.BW_lim._visible
    updated = {p for n, p in app.request_updates if n == name}
    assert {"CH1_WAVEFORM", "CH1_BW_LIM", "LABELS_ENABLED"} <= updated
    assert not {"NUM_POINTS", "CH1_IMPEDANCE", "RUN"} & updated


@own_process
def test_two_channels_need_an_instrument_with_two_channels(app):
    from hardware_control.gui.controls.FunctionGenerator import FunctionGenerator
    from hardware_control.instruments import Keysight_33500B

    with pytest.raises(ValueError, match="CH2_ENABLE"):
        FunctionGenerator(app, add(app, Keysight_33500B))
    control = FunctionGenerator(app, add(app, Keysight_33500B, number_of_channels=2))
    assert control.track1._visible


@own_process
def test_parameters_that_can_only_be_set_are_not_read(app, monkeypatch):
    app._data["W"] = {}
    app.register_parameters_and_commands("W", ["ONLINE", "R"], ["W"], [])
    app._online_states["W"] = True
    requests = []
    monkeypatch.setattr(app, "request_updates", {("W", "R"), ("W", "W")})
    monkeypatch.setattr(
        app, "update_instrument_parameter", lambda i, p, priority: requests.append(p)
    )
    app.update_instruments()
    assert requests == ["R"]
