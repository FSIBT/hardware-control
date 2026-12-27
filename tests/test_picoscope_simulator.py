"""The Picoscope in dummy mode: traces with noise, and breakdowns."""

import numpy as np
import pytest

from hardware_control.instruments.picotech.Picoscope import Picoscope
from hardware_control.instruments.picotech.picoscope_simulator import (
    PicoscopeSimulator,
)
from hardware_control.simulation import ManualClock


def scope(**settings) -> Picoscope:
    instrument = Picoscope("scope", "2000a", [0, 1])
    instrument._dummy = instrument._online = True
    instrument.start_simulation(ManualClock(), **settings)
    return instrument


def test_the_driver_has_the_simulator():
    assert Picoscope.simulator is PicoscopeSimulator


def test_a_trace_covers_the_timebase():
    instrument = scope()
    instrument["TIMEBASE"] = 2e-3
    instrument["TIME_OFFSET"] = 5e-4
    times, values = instrument["CH1_WAVEFORM"]
    assert len(times) == len(values) == 500
    assert times[0] == pytest.approx(-5e-4) and times[-1] == pytest.approx(1.5e-3)


def test_traces_have_noise():
    instrument = scope(noise=0.0)
    first = instrument["CH0_WAVEFORM"]
    assert np.array_equal(first, instrument["CH0_WAVEFORM"])
    instrument._simulator.update_settings(0.0, noise=0.05)
    assert not np.array_equal(first, instrument["CH0_WAVEFORM"])


def test_a_breakdown_is_in_the_next_trace_of_its_channel_only():
    instrument = scope(noise=0.0, breakdown_amplitude=5.0)
    quiet = instrument["CH0_WAVEFORM"][1]
    instrument.trigger_fault(1, "breakdown", {"channel": 0}, 0.0)
    assert instrument.active_faults() == {1: ("breakdown", {"channel": 0})}
    assert np.max(np.abs(instrument["CH1_WAVEFORM"][1])) < 4
    trace = instrument["CH0_WAVEFORM"][1]
    assert np.max(np.abs(trace - quiet)) == pytest.approx(5.0, rel=0.05)
    # it ended with that trace
    assert instrument.active_faults() == {}
    assert np.array_equal(instrument["CH0_WAVEFORM"][1], quiet)


def test_a_cleared_breakdown_does_not_come():
    instrument = scope(noise=0.0)
    quiet = instrument["CH0_WAVEFORM"][1]
    instrument.trigger_fault(1, "breakdown", {"channel": 0}, 0.0)
    instrument.clear_fault(1, 0.0)
    assert np.array_equal(instrument["CH0_WAVEFORM"][1], quiet)


def test_a_breakdown_needs_a_channel_of_the_scope():
    instrument = scope()
    with pytest.raises(ValueError, match="channel=3"):
        instrument.trigger_fault(1, "breakdown", {"channel": 3}, 0.0)
    assert instrument.simulation_faults()["breakdown"].parameters == {"channel": [0, 1]}
