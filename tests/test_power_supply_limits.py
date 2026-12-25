"""Limits of power supplies: a value above a limit is never sent."""

import logging

import pytest

from hardware_control.base.hooks import reject_above_limit
from hardware_control.instruments.keysight import Keysight_36300
from hardware_control.instruments.rigol import Rigol_DP832

from fake_device import FakeVisa, online


@pytest.mark.parametrize("value", [4.9, 5, "5", "-5", -4.0, 0])
def test_hook_passes_values_within_the_limit_unchanged(value):
    assert reject_above_limit(lambda: 5.0, "V")(value) is value


@pytest.mark.parametrize("value", [5.1, "5.1", -5.1, "nan", "inf", "abc", ""])
def test_hook_rejects_and_logs(value, caplog):
    with caplog.at_level(logging.ERROR):
        assert reject_above_limit(lambda: 5.0, "PSU CH1_V_SET")(value) is None
    assert "PSU CH1_V_SET" in caplog.text


def test_hook_without_a_limit_passes_everything():
    assert reject_above_limit(lambda: None, "V")("1e9") == "1e9"


def test_hook_uses_the_present_limit_and_its_magnitude():
    limits = [None]
    hook = reject_above_limit(lambda: limits[0], "V")
    assert hook(10) == 10
    limits[0] = -5  # a limit given as negative for a negative channel
    assert hook(-10) is None
    assert hook(-4) == -4


def test_hook_can_refuse_negative_values():
    hook = reject_above_limit(lambda: 5, "V", allow_negative=False)
    assert hook(-1) is None
    assert hook(0) == 0


# --- Rigol DP832 -------------------------------------------------------------


@pytest.fixture
def rigol():
    replies = {"SOUR1:VOLT?": "10.000", "SOUR1:CURR?": "2.0"}
    return online(Rigol_DP832("psu", "None"), FakeVisa(replies))


def test_rigol_limits(rigol):
    rigol["CH1_V_MAX"] = "12"
    rigol["CH1_I_MAX"] = "3"
    rigol.device.sent.clear()
    for param, good, bad in [("V", "12", "12.1"), ("I", "3", "3.1")]:
        rigol[f"CH1_{param}_SET"] = bad
        assert rigol.device.sent == []
        rigol[f"CH1_{param}_SET"] = good
        assert len(rigol.device.sent) == 1
        rigol.device.sent.clear()
    rigol["CH2_V_SET"] = "30"  # other channels have their own limit
    assert rigol.device.sent == ["SOUR2:VOLT 30"]


def test_rigol_limit_below_the_setpoint_warns_and_sends_no_set(rigol, caplog):
    rigol["CH1_V_MAX"] = "5"
    assert rigol.max_V[0] == 5
    assert "CH1_V_SET" in caplog.text
    assert rigol.device.sent == ["SOUR1:VOLT?"]


def test_limit_can_be_set_while_offline(rigol, caplog):
    rigol._online = False
    rigol["CH1_V_MAX"] = "5"
    assert rigol.max_V[0] == 5
    assert caplog.text == ""


# --- Keysight 36300 ----------------------------------------------------------


def test_keysight_limits():
    psu = online(Keysight_36300("psu", "None"), FakeVisa())
    psu.max_V[0] = 10.0
    psu.max_I[2] = 1.0
    psu["CH1_V_SET"] = "11"
    psu["CH3_I_SET"] = "2"
    assert psu.device.sent == []
    psu["CH1_V_SET"] = "5"
    psu["CH3_I_SET"] = "0.5"
    assert psu.device.sent == ["SOURCE:VOLT 5, (@1)", "SOURCE:CURR 0.5, (@3)"]


def test_keysight_protection():
    psu = online(Keysight_36300("psu", "None"), FakeVisa())
    psu["CH2_V_PROT"] = 6
    psu["CH2_I_PROT"] = True
    psu["CH3_I_PROT"] = False
    assert psu.device.sent == [
        "SOURCE:VOLTAGE:PROTECTION 6, (@2)",
        "SOURCE:CURRENT:PROTECTION:STATE ON, (@2)",
        "SOURCE:CURRENT:PROTECTION:STATE OFF, (@3)",
    ]


def test_rigol_reads_the_output_current():
    psu = online(Rigol_DP832("psu", "None"), FakeVisa({"MEAS:CURR? CH2": "1.5"}))
    assert psu["CH2_I_OUT"] == 1.5
