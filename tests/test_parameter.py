"""Descriptions of parameters: conversion and checks of values."""

import json
import math

import numpy as np
import pytest

from hardware_control.base.parameter import Parameter


@pytest.mark.parametrize(
    "value", [True, 1, 1.0, "True", "TRUE", "true", "1", "ON", " on ", "+1.0E+00"]
)
def test_obvious_true(value):
    assert Parameter(bool).convert(value) is True


@pytest.mark.parametrize(
    "value", [False, 0, 0.0, "False", "FALSE", "false", "0", "OFF", "off", np.False_]
)
def test_obvious_false(value):
    assert Parameter(bool).convert(value) is False


@pytest.mark.parametrize("value", ["", "maybe", 2, "2", math.nan, None, [1]])
def test_neither_true_nor_false(value):
    with pytest.raises(ValueError):
        Parameter(bool).convert(value)


@pytest.mark.parametrize("value", [5, 5.0, "5", "5.0", " 5 ", "+5.0E+00", np.int16(5)])
def test_numbers(value):
    as_float = Parameter(float).convert(value)
    as_int = Parameter(int).convert(value)
    assert (as_float, type(as_float)) == (5.0, float)
    assert (as_int, type(as_int)) == (5, int)


@pytest.mark.parametrize("value", ["", "abc", "5 V", True, "True", None, [5]])
def test_not_a_number(value):
    for parameter in (Parameter(float), Parameter(int)):
        with pytest.raises(ValueError):
            parameter.convert(value)


def test_whole_numbers():
    big = 2**60 + 1  # would be rounded as a float
    assert Parameter(int).convert(str(big)) == big
    for value in (0.5, "0.5", math.inf, math.nan):
        with pytest.raises(ValueError):
            Parameter(int).convert(value)


def test_nan_can_be_read_but_not_set():
    assert math.isnan(Parameter(float).convert("nan"))
    with pytest.raises(ValueError):
        Parameter(float).check("nan")


@pytest.mark.parametrize(
    "value, sent", [(5, "5"), ("5", "5"), (5.0, "5.0"), ("0.1", "0.1"), (1e-6, "1e-06")]
)
def test_the_number_is_sent_as_it_was_entered(value, sent):
    assert f"{Parameter(float).check(value)}" == sent


def test_a_value_outside_of_the_limits_is_not_changed():
    voltage = Parameter(float, unit="V", minimum=0, maximum=10)
    assert [voltage.check(v) for v in (0, "10", 2.5)] == [0, 10, 2.5]
    for value in (-0.1, "10.1", math.inf):
        with pytest.raises(ValueError, match="minimum|maximum"):
            voltage.check(value)
    # what the instrument reports is never wrong
    assert voltage.convert("10.1") == 10.1


def test_limits_without_a_type():
    assert Parameter(maximum=10).check("5") == 5
    with pytest.raises(ValueError):
        Parameter(maximum=10).check("abc")


def test_choices():
    mode = Parameter(str, choices=["AC", "DC"])
    assert mode.check("AC") == "AC"
    with pytest.raises(ValueError, match="AC, DC"):
        mode.check("GND")
    assert Parameter(int, choices=["1", "2"]).check("2") == 2


def test_arrays_and_dictionaries():
    trace = Parameter(np.ndarray)
    for value in ("[[1,2],[3,4]]", [[1, 2], [3, 4]]):
        assert trace.convert(value).tolist() == [[1, 2], [3, 4]]
    with pytest.raises(ValueError):
        trace.convert("abc")
    status = {"HV_ON": 1}
    assert Parameter(dict).convert(status) is status
    with pytest.raises(ValueError):
        Parameter(dict).convert("abc")


def test_without_a_type_the_value_is_not_changed():
    for value in ("5", 5, True, None):
        assert Parameter().convert(value) is value
        assert Parameter().check(value) is value


@pytest.mark.parametrize(
    "arguments",
    [
        {"type": list},
        {"type": str, "maximum": 5},
        {"type": float, "minimum": 2, "maximum": 1},
        {"type": int, "choices": ["a"]},
    ],
)
def test_a_wrong_description(arguments):
    with pytest.raises(ValueError):
        Parameter(**arguments)


@pytest.mark.parametrize(
    "parameter",
    [
        Parameter(),
        Parameter(float, "V", 0, 10, restore=True),
        Parameter(str, choices=("AC", "DC")),
        Parameter(np.ndarray),
    ],
)
def test_a_description_can_be_sent(parameter):
    data = json.loads(json.dumps(parameter.as_dict()))
    assert Parameter.from_dict(data) == parameter


def test_case_does_not_matter_for_choices():
    waveform = Parameter(str, choices=("SINE", "SQUARE"))
    assert waveform.check("Sine") == "SINE"
    with pytest.raises(ValueError):
        waveform.check("Sin")
    # both exist, so only the exact text is clear
    unit = Parameter(str, choices=("mV", "MV"))
    assert unit.check("MV") == "MV"
    with pytest.raises(ValueError):
        unit.check("mv")


def test_description_from_a_later_version():
    description = Parameter(float, "V", 0, 5)
    assert Parameter.from_dict({**description.as_dict(), "new": 1}) == description
    assert Parameter.from_dict({"unit": "V"}) == Parameter(unit="V")
