"""Multimeters: a query is a parameter, since a command does not read the reply."""

import pytest

from hardware_control.instruments import HP_33401A, Keithley_2001, Keithley_2400

from fake_device import FakeVisa, online


@pytest.mark.parametrize("cls", [HP_33401A, Keithley_2001, Keithley_2400])
def test_no_query_is_a_command(cls):
    meter = online(cls("meter", "None"), FakeVisa({"FETC?": "1", ":FETC?": "1"}))
    assert not [c for c in meter.commands.values() if c.endswith("?")]
    assert meter["FETCH"] == "1"


def test_hp_34401a_configuration():
    meter = online(HP_33401A("meter", "None"), FakeVisa({"CONF?": '"RES 1E3,1E-3"'}))
    assert meter["CONF_RES"] == '"RES 1E3,1E-3"'
