"""Tests for on_online, on_offline, on_change, names, and limits of the App."""

import json

from fake_app import FakeApp
import numpy as np
import pytest

from hardware_control.base import hooks
from hardware_control.base.Dataset import Dataset
from hardware_control.base.parameter import Parameter
from hardware_control.base.result import Status


@pytest.fixture
def app():
    app = FakeApp()
    app._online_states["PSU"] = False
    app._data["PSU"]["__capabilities__"]["descriptions"] = {
        "V_SET": Parameter(float, "V", 0, 60),
        "V_READ": Parameter(float, "V"),
    }
    return app


def online(app, state=True):
    app._handle_value("PSU", "ONLINE", state)


def sent(app):
    return [
        (m.parameter, m.value) for _, m in app.zmq_publisher.messages if m.priority == 1
    ]


def test_on_online_and_offline(app, caplog, tmp_path):
    calls = []
    file = tmp_path / "settings.json"
    file.write_text(json.dumps({"V_SET": 5}))
    app.add_load_settings_hook("PSU", file)
    app.on_online("PSU", lambda: 1 / 0)
    app.on_online("PSU", lambda: app.set_instrument_parameter("PSU", "V_SET", 1))
    app.on_online("PSU", lambda: calls.append("on"))
    app.on_offline("PSU", lambda: calls.append("off"))
    app.add_hook("PSU", "ONLINE", "post_read_hooks", lambda v: calls.append(v) or v)
    online(app, False)  # no change
    assert calls == []
    for state in (True, True, False, True):
        online(app, state)
    # an error does not stop the others
    assert calls == [True, "on", False, "off", True, "on"]
    assert caplog.text.count("division by zero") >= 2
    assert "'<lambda>' for 'PSU-ONLINE'" in caplog.text
    # the settings in the file come after the function
    assert sent(app) == [("V_SET", 1), ("V_SET", 5)] * 2
    # and the values are read back
    assert all(m.read_back for _, m in app.zmq_publisher.messages)
    # it is online already
    app.on_online("PSU", lambda: calls.append("late"))
    assert calls[-1] == "late"
    app.on_online("NOPE", lambda: calls.append("never"))
    assert calls[-1] == "late" and "NOPE" in caplog.text


def test_outputs_of_all_settings_files_are_last(app, tmp_path):
    entry = app._data["PSU"]["V_SET"]
    app._data["PSU"]["CH1_ENABLE"] = {**entry}
    for name, settings in (
        ("a", {"CH1_ENABLE": True, "V_SET": 1}),
        ("b", {"V_SET": 2}),
    ):
        (tmp_path / name).write_text(json.dumps(settings))
        app.add_load_settings_hook("PSU", tmp_path / name)
    (tmp_path / "c").write_text("[1]")
    app.add_load_settings_hook("PSU", tmp_path / "c")
    online(app)
    assert sent(app) == [("V_SET", 2), ("CH1_ENABLE", True)]


def test_on_change(app, caplog):
    values = []
    app.on_change("PSU", "V_READ", values.append)
    app.on_change("PSU", "V_READ", lambda value: 1 / 0)
    assert ("PSU", "V_READ") in app.request_updates
    nan = float("nan")
    for value in (None, 1.0, 1.0, 1, 2.0, nan, nan, True, 1):
        app._handle_value("PSU", "V_READ", value)
    assert [str(v) for v in values] == ["1.0", "2.0", "nan", "True", "1"]
    assert app.get_instrument_parameter("PSU", "V_READ") == 1
    assert "Error in the function '<lambda>' for 'PSU-V_READ'" in caplog.text
    # arrays, and a value that is there already
    late = []
    app.on_change("PSU", "V_READ", late.append, auto_update=False)
    for _ in range(2):
        app._handle_value("PSU", "V_READ", np.zeros(2))
    assert len(late) == 3
    app.on_change("PSU", "ON", values.append)
    assert "is a command" in caplog.text


def test_virtual_instrument(app):
    values = []
    app.add_virtual_instrument("DATA", ["X"])
    app.on_online("DATA", lambda: values.append("online"))
    app.on_change("DATA", "X", values.append)
    for value in (1, 1, 2):
        app.update_virtual_instrument_parameter("DATA", "X", value)
    assert values == ["online", 1, 2]


def test_names_and_units(app, caplog):
    dataset = Dataset("d", app)
    dataset.track_instrument("PSU", "V_READ")
    assert app.get_name("PSU", "V_READ") == "V_READ"
    assert dataset.get_name("PSU:V_READ") == "PSU:V_READ"
    assert dataset.get_name("time:time") == "Time"
    assert app.get_unit("PSU", "V_READ") == "V"
    app.set_name("PSU", "V_READ", "Heater voltage ")
    assert app.get_name("PSU", "V_READ") == "Heater voltage"
    assert dataset.get_name("PSU:V_READ") == "Heater voltage"
    app.set_name("PSU", "V_READ", "Heater voltage")
    assert caplog.text == ""
    app.set_name("PSU", "V_SET", "Heater voltage", "mV")
    assert "have the same name" in caplog.text
    assert app.get_unit("PSU", "V_SET") == "mV"
    # a hook can change the unit, unless we know it
    app.add_hook("PSU", "V_READ", "post_read_hooks", hooks.format_float(".2f"))
    assert app.get_unit("PSU", "V_READ") == "V"
    app.add_hook("PSU", "V_READ", "post_read_hooks", hooks.scaling_converter(1000))
    assert app.get_unit("PSU", "V_READ") == ""
    app.set_name("PSU", "V_READ", "")
    assert app.get_name("PSU", "V_READ") == "V_READ"
    assert app.get_unit("NOPE", "V") == ""
    for wrong in (("NOPE", "V"), ("PSU", "NOPE")):
        with pytest.raises(ValueError, match="NOPE"):
            app.set_name(*wrong, "name")


def test_limits(app):
    results = []

    def set_value(value, **kwargs):
        app.set_instrument_parameter(
            "PSU", "V_SET", value, on_result=results.append, **kwargs
        )
        app.answer()
        return results[-1].status

    assert app.get_limits("PSU", "V_SET") == (0, 60)
    app.set_limits("PSU", "V_SET", maximum=5)
    assert app.get_limits("PSU", "V_SET") == (0, 5)
    assert set_value(5) is Status.DONE
    for value in (6, "6", float("nan"), "x"):
        assert set_value(value) is Status.REJECTED
    assert "above the maximum of 5" in results[1].message
    # the limit is in the unit before the hooks
    app.add_hook("PSU", "V_SET", "pre_set_hooks", hooks.scaling_converter(10))
    assert set_value(5) is Status.DONE and sent(app)[-1] == ("V_SET", 50)
    assert app.get_limits("PSU", "V_SET") == (None, 5)
    assert set_value(6, skip_hooks=True) is Status.DONE
    app.set_limits("PSU", "V_SET")
    assert set_value(6) is Status.DONE
    assert set_value(7) is Status.REJECTED  # by the driver, 70 V
    for wrong in (
        {"minimum": 2, "maximum": 1},
        {"minimum": float("nan")},
        {"maximum": "x"},
    ):
        with pytest.raises(ValueError):
            app.set_limits("PSU", "V_SET", **wrong)
    for name, reason in (
        ("NOPE", "has no parameter"),
        ("ON", "cannot be set"),
        ("V_READ", "cannot be set"),
    ):
        with pytest.raises(ValueError, match=reason):
            app.set_limits("PSU", name, maximum=1)


class BadWidget:
    def hc_update(self):
        raise RuntimeError("bad widget")

    update_state = update_description = hc_update


def test_an_error_does_not_stop_anything_else(app, caplog):
    calls = []
    app.on_online("PSU", lambda: calls.append("online"))
    app.on_change("PSU", "V_READ", calls.append)
    app._data["PSU"]["ONLINE"]["widgets"].append(BadWidget())
    app._data["PSU"]["V_READ"]["widgets"].append(BadWidget())
    online(app)
    app._handle_value("PSU", "V_READ", 5)
    assert calls == ["online", 5]
    assert caplog.text.count("bad widget") >= 2

    app.add_hook("PSU", "ONLINE", "post_read_hooks", lambda value: 1 / 0)
    app.add_hook("PSU", "V_READ", "post_read_hooks", lambda value: 1 / 0)
    online(app, False)
    online(app)
    app._handle_value("PSU", "V_READ", 6)
    assert calls == ["online", 5, "online"]
    assert app.get_instrument_parameter("PSU", "V_READ") == 5
    assert "Error in a post_read hook of 'PSU-V_READ'" in caplog.text


def test_a_value_that_is_not_known_anymore(app):
    calls = []
    online(app)
    app.on_change("PSU", "V_READ", calls.append)
    # hooks only get values
    app.add_hook("PSU", "V_READ", "post_read_hooks", lambda value: value + 1)
    for value in (5, None, None, 6):
        app._handle_value("PSU", "V_READ", value)
    assert calls == [6, None, 7]
    data = Dataset("test", app)
    app.virtual_instruments = set()
    data.track_instrument("PSU", "V_READ", auto_update=False)
    data.update_data()
    app._handle_value("PSU", "V_READ", None)
    data.update_data()
    assert data.data["PSU:V_READ"] == [7, None]
