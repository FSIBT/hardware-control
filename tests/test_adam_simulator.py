"""The ADAM 6024 in dummy mode reads back its outputs on connected inputs."""

import math

import pytest

from hardware_control.instruments.advantech.adam_simulator import AdamSimulator
from hardware_control.instruments.advantech.Adam_6024 import Adam_6024
from hardware_control.simulation import ManualClock


def adam(**settings) -> tuple[Adam_6024, ManualClock]:
    clock = ManualClock()
    instrument = Adam_6024("adam")
    instrument._dummy = instrument._online = True
    instrument.start_simulation(clock, **{"noise": 0.0, **settings})
    return instrument, clock


def test_the_driver_has_the_simulator():
    assert Adam_6024.simulator is AdamSimulator


def test_an_input_that_is_not_connected_reads_the_level():
    instrument, _clock = adam(level=1.5)
    assert instrument["CH3_READ_VOLTAGE"] == 1.5
    assert instrument["CH0_READ_VOLTAGE"] == 1.5


def test_a_connected_input_follows_the_output_with_a_lag():
    instrument, clock = adam(connections={2: 1}, tau=2.0)
    assert instrument["CH2_READ_VOLTAGE"] == 0.0
    instrument["CH1_SET_VOLTAGE"] = 5
    clock.advance(2.0)
    assert instrument["CH2_READ_VOLTAGE"] == pytest.approx(
        5 * (1 - math.exp(-1)), abs=1e-3
    )
    clock.advance(100)
    assert instrument["CH2_READ_VOLTAGE"] == 5.0
    # the other input stays at the level
    assert instrument["CH3_READ_VOLTAGE"] == 0.0


def test_negative_values_fit_the_reply():
    instrument, _clock = adam(level=-2.25)
    assert instrument["CH6_READ_VOLTAGE"] == -2.25


def test_noise_around_the_level():
    instrument, _clock = adam(level=1.0, noise=0.1)
    values = {instrument["CH0_READ_VOLTAGE"] for _ in range(20)}
    assert len(values) > 1 and all(abs(v - 1.0) < 1 for v in values)


@pytest.mark.parametrize(
    "connections", [{7: 0}, {0: 2}, {"4": 0}, {0: "one"}, {True: 0}]
)
def test_wrong_connections(connections):
    instrument, clock = adam()
    with pytest.raises(ValueError, match="connections"):
        instrument._simulator.update_settings(clock.now(), connections=connections)


def test_tau_must_be_above_zero():
    with pytest.raises(ValueError, match="tau"):
        adam(tau=0.0)


def test_a_world_value_goes_into_the_reply():
    instrument, _clock = adam()
    instrument.set_world_values({"CH1_READ_VOLTAGE": 7.5})
    assert instrument["CH1_READ_VOLTAGE"] == 7.5
    assert instrument["CH0_READ_VOLTAGE"] == 0.0


def test_an_input_saturates_at_its_range_of_10_v():
    instrument, _clock = adam()
    instrument.set_world_values({"CH1_READ_VOLTAGE": 150.0, "CH2_READ_VOLTAGE": -12})
    assert instrument["CH1_READ_VOLTAGE"] == 10.0
    assert instrument["CH2_READ_VOLTAGE"] == -10.0
