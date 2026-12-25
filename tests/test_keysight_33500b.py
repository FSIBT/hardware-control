"""Keysight 33500B driver: readback of the settings."""

import pytest

from hardware_control.instruments import Keysight_33500B

from fake_device import FakeVisa, online


def generator(replies=None):
    return online(Keysight_33500B("gen", "None"), FakeVisa(replies))


@pytest.mark.parametrize(
    "reply, value",
    [
        ("+1.000000000000000E+06", "1"),
        ("+2.500000000000000E+05", "0.25"),
        ("+2.000000000000000E+01", "2e-05"),
    ],
)
def test_frequency_is_in_mhz_both_ways(reply, value):
    gen = generator({"SOUR1:FREQ?": reply})
    assert gen["CH1_FREQUENCY"] == value
    gen["CH1_FREQUENCY"] = value
    assert float(gen.device.sent[-1].split()[1]) == float(reply)


def test_offset_is_not_the_amplitude():
    gen = generator({"SOUR1:VOLT?": "+2.0E+00", "SOUR1:VOLT:OFFS?": "+5.0E-01"})
    assert float(gen["CH1_OFFSET"]) == 0.5
    assert float(gen["CH1_AMPLITUDE"]) == 2


@pytest.mark.parametrize(
    "reply, value", [("+5.0E+01", "50-OHM"), ("9.9E+37", "Hi-Z"), ("+7.5E+01", "75")]
)
def test_impedance(reply, value):
    assert generator({"OUTP1:LOAD?": reply})["CH1_IMPEDANCE"] == value


def test_volts_div_names_the_channel():
    gen = generator({":CHAN1:SCAL?": "1"})
    assert gen["CH1_VOLTS_DIV"] == "1"
    gen["CH1_VOLTS_DIV"] = "2"
    assert gen.device.sent[-1] == ":CHAN1:SCAL 2.000000E+00"
