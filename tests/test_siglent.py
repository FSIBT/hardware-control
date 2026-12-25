"""Siglent SDG: replies as in the programming guide (PG02)."""

import pytest

from hardware_control.instruments import Siglent_SDG

from fake_device import FakeVisa, online

SINE = (
    "C1:BSWV WVTP,SINE,FRQ,1000000HZ,PERI,1e-06S,AMP,2.5V,"
    "OFST,-0.25V,HLEV,1V,LLEV,-1.5V,PHSE,0"
)
SINE_VRMS = SINE.replace("OFST", "AMPVRMS,0.88Vrms,MAX_OUTPUT_AMP,20V,OFST")
NOISE = "C1:BSWV WVTP,NOISE,STDEV,0.5V,MEAN,0V"


def sdg(reply):
    return online(Siglent_SDG("sdg", "None"), FakeVisa({"C1:BSWV?": reply}))


@pytest.mark.parametrize("reply", [SINE, SINE_VRMS, SINE + "\n"])
def test_numbers_are_complete(reply):
    gen = sdg(reply)
    assert gen["CH1_FREQUENCY"] == "1000000"
    assert gen["CH1_AMPLITUDE"] == "2.5"
    assert gen["CH1_OFFSET"] == "-0.25"
    assert gen["CH1_WAVEFORM"] == "Sine"


def test_noise_has_no_frequency():
    gen = sdg(NOISE)
    assert gen.get_value("CH1_FREQUENCY") is None
    assert gen.get_value("CH1_WAVEFORM") == "Noise"


def test_unknown_unit_is_not_a_number(caplog):
    assert sdg("C1:BSWV WVTP,SINE,FRQ,1KHZ").get_value("CH1_FREQUENCY") is None
    assert "1KHZ" in caplog.text


def test_ramp_is_read_as_ramp():
    assert sdg("C1:BSWV WVTP,RAMP,FRQ,1HZ")["CH1_WAVEFORM"] == "Ramp"
