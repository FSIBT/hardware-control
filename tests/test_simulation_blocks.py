"""Blocks make a dummy value follow a value that was set."""

import math

import pytest

import hardware_control as hc
from hardware_control.base.hooks import scaling_converter
from hardware_control.simulation import Lag, ManualClock, Noise, Ramp


@pytest.fixture
def clock():
    return ManualClock()


def supply(clock, block, **options) -> hc.Instrument:
    instrument = hc.Instrument("supply")
    instrument._dummy = instrument._online = True
    instrument._clock = clock
    instrument.add_parameter("V_SET", "VSET?", "VSET {}", dummy_return="0", type=float)
    instrument.add_parameter(
        "V_OUT", "VMON?", dummy_return=block, type=float, **options
    )
    return instrument


def test_a_ramp_follows_the_set_value(clock):
    psu = supply(clock, Ramp(follow="V_SET", rate=10))
    psu["V_SET"] = 100
    assert psu["V_OUT"] == 0
    clock.advance(5)
    assert psu["V_OUT"] == 50
    clock.advance(100)
    assert psu["V_OUT"] == 100
    psu["V_SET"] = 0
    clock.advance(2)
    assert psu["V_OUT"] == 80


def test_a_ramp_read_rarely_is_where_it_would_be(clock):
    psu = supply(clock, Ramp(follow="V_SET", rate=10))
    psu["V_SET"] = 100
    clock.advance(3)
    assert psu["V_OUT"] == 30


def test_a_lag_approaches_the_set_value(clock):
    psu = supply(clock, Lag(follow="V_SET", tau=10))
    psu["V_SET"] = 100
    clock.advance(10)
    assert psu["V_OUT"] == pytest.approx(100 * (1 - math.exp(-1)), abs=1e-9)


def test_blocks_add_up(clock):
    psu = supply(clock, Ramp(follow="V_SET", rate=10) + Noise(0))
    psu["V_SET"] = 100
    clock.advance(2)
    assert psu["V_OUT"] == 20


def test_noise_of_zero_is_zero(clock):
    psu = supply(clock, Noise(0))
    assert psu["V_OUT"] == 0


def test_dummy_reply_turns_a_block_value_into_the_reply(clock):
    psu = supply(
        clock,
        Ramp(follow="V_SET", rate=10),
        post_hooks=[lambda reply: reply.removeprefix("VAL:")],
        dummy_reply="VAL:{}",
    )
    psu["V_SET"] = 100
    clock.advance(5)
    assert psu["V_OUT"] == 50


def test_a_block_follows_the_value_after_the_pre_hooks(clock):
    psu = hc.Instrument("supply")
    psu._dummy = psu._online = True
    psu._clock = clock
    psu.add_parameter(
        "I_SET",
        "ISET?",
        "ISET {}",
        pre_hooks=[scaling_converter(1e6)],  # A -> uA
        post_hooks=[scaling_converter(1e-6)],
        dummy_return="0",
        type=float,
    )
    psu.add_parameter(
        "I_OUT",
        "IMON?",
        post_hooks=[scaling_converter(1e-6)],
        dummy_return=Ramp(follow="I_SET", rate=1e9),
        type=float,
    )
    psu["I_SET"] = 2e-6
    clock.advance(1)
    assert psu["I_OUT"] == pytest.approx(2e-6, abs=1e-12)
