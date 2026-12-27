"""Blocks make a dummy value follow a value that was set."""

import logging
import math

import pytest

import hardware_control as hc
from hardware_control.base.hooks import scaling_converter
from hardware_control.simulation import Block, Lag, ManualClock, Noise, Ramp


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


class Broken(Block):
    def value(self, instrument, now):
        raise ZeroDivisionError("oops")

    def advance(self, instrument, now):
        raise ZeroDivisionError("oops")


def test_a_block_that_raises_gives_none_and_one_error(clock, caplog):
    psu = supply(clock, Broken())
    with caplog.at_level(logging.ERROR):
        assert psu.get_value("V_OUT") is None
        assert psu.get_value("V_OUT") is None
    assert len([r for r in caplog.records if "'V_OUT'" in r.message]) == 1


def test_a_block_that_raises_does_not_stop_sets(clock, caplog):
    psu = supply(clock, Broken())
    with caplog.at_level(logging.ERROR):
        psu["V_SET"] = 5
        psu["V_SET"] = 6
    assert psu["V_SET"] == 6
    assert len([r for r in caplog.records if "'V_OUT'" in r.message]) == 1


def test_a_ramp_that_follows_text_does_not_stop_sets(clock):
    psu = supply(clock, Ramp(follow="MODE", rate=1))
    psu.add_parameter("MODE", "MODE?", "MODE {}", dummy_return="A", type=str)
    psu["MODE"] = "B"
    psu["V_SET"] = 5
    assert psu["MODE"] == "B"
    assert psu["V_SET"] == 5
    clock.advance(1)
    assert psu.get_value("V_OUT") is None


def test_a_block_that_follows_an_unknown_parameter_is_reported(clock, caplog):
    psu = supply(clock, Ramp(follow="V_SETT", rate=1))
    with caplog.at_level(logging.ERROR):
        psu.get_value("V_OUT")
        psu.get_value("V_OUT")
    reports = [r for r in caplog.records if "V_SETT" in r.message]
    assert len(reports) == 1


def test_a_lag_needs_a_positive_time_constant():
    with pytest.raises(ValueError, match="tau"):
        Lag(follow="V_SET", tau=0)


def test_ramp_and_lag_take_the_rate_first_for_a_world():
    from hardware_control.simulation import Lag, Ramp

    ramp = Ramp(1000)
    assert (ramp.follow, ramp.rate) == (None, 1000)
    lag = Lag(30, start=5)
    assert (lag.follow, lag.tau, lag.value(None, 0.0)) == (None, 30, 5.0)
    assert Ramp("V_SET", 13).follow == "V_SET"
    with pytest.raises(TypeError, match="rate"):
        Ramp("V_SET")
    with pytest.raises(TypeError, match="tau"):
        Lag()
