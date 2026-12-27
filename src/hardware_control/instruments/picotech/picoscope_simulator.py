"""The simulator of a Picoscope in dummy mode.

Each channel shows a slowly decaying oscillation with Gaussian noise of
``noise`` volts, over the ``TIMEBASE`` and shifted by the ``TIME_OFFSET`` that
were set. The fault ``breakdown`` puts one breakdown of ``breakdown_amplitude``
volts into the next trace of a channel and then ends, e.g. triggered by the
events of a world.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from ...simulation import Fault, Simulator, simulates

if TYPE_CHECKING:
    from ...base.Instrument import Instrument

POINTS = 500


class PicoscopeSimulator(Simulator):
    """Traces with noise, and breakdowns as faults."""

    settings = {"noise": 0.05, "breakdown_amplitude": 5.0}
    faults = {"breakdown": Fault("a breakdown in the next trace", channel=int)}

    def __init__(self, instrument: Instrument, **settings: Any) -> None:
        super().__init__(instrument, **settings)
        channels = list(getattr(instrument, "channels", []))
        # the channels of this scope
        self.faults = {
            "breakdown": Fault("a breakdown in the next trace", channel=channels)
        }
        # breakdowns that the next trace of a channel shows: channel -> fault ids
        self.pending: dict[int, list[int]] = {}

    def start_breakdown(self, fault_id: int, now: float, channel: int) -> None:
        self.pending.setdefault(channel, []).append(fault_id)

    def stop_breakdown(self, fault_id: int, now: float, channel: int) -> None:
        if fault_id in self.pending.get(channel, []):
            self.pending[channel].remove(fault_id)

    def times(self) -> np.ndarray:
        """The times of a trace in s, from the timebase and offset that were set."""
        timebase = float(getattr(self.instrument, "timebase", 5e-3))
        offset = float(getattr(self.instrument, "offset_position", 0.0))
        return np.linspace(0, timebase, POINTS) - offset

    @simulates("CH{channel}_WAVEFORM")
    def waveform(self, now: float, channel: int) -> np.ndarray:
        times = self.times()
        start = np.clip(times, 0, None)
        decay = np.exp(-start * 1500 * (1 + channel % 2))
        values = (
            (1 + channel) * np.sin(2 * np.pi * 2000 * (1 + channel) * start) * decay
        )
        if noise := self.settings["noise"]:
            values = values + np.random.normal(0, noise, POINTS)
        if ids := self.pending.pop(channel, []):
            # a fast rise and a decay, a fifth into the trace
            t0 = times[0] + 0.2 * (times[-1] - times[0])
            tau = (times[-1] - times[0]) / 50
            after = times >= t0
            pulse = np.zeros(POINTS)
            pulse[after] = np.exp(-(times[after] - t0) / tau)
            values = values + self.settings["breakdown_amplitude"] * pulse
            for fault_id in ids:
                self.end(fault_id)
        return np.array([times, values])

    def state(self) -> dict:
        return {"pending breakdowns": {c: len(i) for c, i in self.pending.items() if i}}
