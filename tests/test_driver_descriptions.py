"""All drivers describe their parameters, and the simulated values match."""

import logging

import pytest

import hardware_control.instruments as instruments

ARGUMENTS = {
    "Ni_9000": {
        "modules": [1, 2],
        "analog_channels": {1: ["i0", "o0"]},
        "digital_channels": {2: ["i0", "o0"]},
    },
    "Picoscope": {"pico_series": "2000a", "channels": [0]},
}
DRIVERS = [
    "Adam_6015",
    "Adam_6024",
    "Alicat_M_Series",
    "Caen_RSeries",
    "GP_356",
    "HP_33401A",
    "HP_3478A",
    "Keithley_2001",
    "Keithley_2400",
    "Keysight_33500B",
    "Keysight_36300",
    "Keysight_4000X",
    "Lakeshore_224",
    "Lakeshore_372",
    "Ni_9000",
    "Picoscope",
    "Rigol_DP832",
    "Rigol_DS1000Z",
    "SRS_CIS200",
    "SRS_DG535",
    "SRS_DG645",
    "Siglent_SDG",
    "Spellman_SL",
    "Stradus",
    "TDKL_GenH",
    "TENMA_72_2710",
    "TPI",
    "VQM835",
]
# their type changes together with the messages, or their setting is revised
NOT_YET = ("_WAVEFORM", "_I_PROT")


def create(name):
    try:
        cls = getattr(instruments, name)
    except ImportError as e:
        pytest.skip(f"library of the vendor is missing: {e}")
    arguments = dict(ARGUMENTS.get(name, {}))
    if name != "Picoscope":
        arguments["connection_addr"] = "None"
    return cls(instrument_name=name, **arguments)


@pytest.mark.parametrize("name", DRIVERS)
def test_every_parameter_has_a_type(name):
    missing = [
        parameter
        for parameter, description in create(name).descriptions.items()
        if description.type is None and not parameter.endswith(NOT_YET)
    ]
    assert missing == []


@pytest.mark.parametrize("name", DRIVERS)
def test_simulated_values_match_the_description(name, caplog):
    instrument = create(name)
    instrument._dummy = True
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        for parameter in instrument.read_commands:
            value = instrument.get_value(parameter)
            assert value is not None, parameter
            choices = instrument.descriptions[parameter].choices
            assert not choices or value in choices, parameter
    assert caplog.text == ""
