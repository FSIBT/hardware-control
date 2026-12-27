"""The simulator of the ADAM 6024 in dummy mode.

The setting ``connections`` says which analog input is wired to which analog
output, e.g. ``{2: 0}`` reads output 0 back on input 2. A connected input
follows its output with the time constant ``tau``; the other inputs read
``level``. All inputs have Gaussian noise of ``noise`` volts.
"""

from __future__ import annotations

import math
import random
from typing import TYPE_CHECKING, Any

from ...simulation import Simulator, simulates, simulates_set

if TYPE_CHECKING:
    from ...base.Instrument import Instrument

N_INPUTS = 7
N_OUTPUTS = 2


class AdamSimulator(Simulator):
    """Inputs that read back the outputs they are connected to, or a level."""

    settings = {"connections": {}, "tau": 1.0, "level": 0.0, "noise": 0.01}

    def __init__(self, instrument: Instrument, **settings: Any) -> None:
        super().__init__(instrument, **settings)
        self.outputs = [0.0] * N_OUTPUTS
        # the value of each connected input at a time: input -> (value, time)
        self.inputs: dict[int, tuple[float, float]] = {}

    def check_settings(self, values: dict[str, Any]) -> None:
        """Also check the channels of ``connections`` and that ``tau`` is above 0."""
        super().check_settings(values)
        for into, output in values.get("connections", {}).items():
            for channel, count, what in (
                (into, N_INPUTS, "input"),
                (output, N_OUTPUTS, "output"),
            ):
                if (
                    not isinstance(channel, int)
                    or isinstance(channel, bool)
                    or not 0 <= channel < count
                ):
                    raise ValueError(
                        f"connections: {channel!r} is no {what}; "
                        f"they are 0 to {count - 1}"
                    )
        if "tau" in values and not values["tau"] > 0:
            raise ValueError(f"tau must be above 0 s, not {values['tau']}")

    def update_settings(self, now: float, **values: Any) -> None:
        """Bring the inputs up to ``now`` with the old settings, then change them."""
        self.check_settings(values)
        with self.lock:
            self._advance(now)
            super().update_settings(now, **values)

    def _advance(self, now: float) -> None:
        """Move every connected input towards its output, up to ``now``."""
        tau = self.settings["tau"]
        for into, output in self.settings["connections"].items():
            value, then = self.inputs.get(into, (0.0, now))
            if now > then:
                value += (self.outputs[output] - value) * (
                    1 - math.exp(-(now - then) / tau)
                )
            self.inputs[into] = (value, now)

    @simulates_set("CH{channel}_SET_VOLTAGE")
    def set_output(self, value: Any, now: float, channel: int) -> None:
        self._advance(now)
        self.outputs[channel] = float(value)

    @simulates("CH{channel}_READ_VOLTAGE")
    def read_input(self, now: float, channel: int) -> float:
        if channel in self.settings["connections"]:
            self._advance(now)
            value = self.inputs[channel][0]
        else:
            value = self.settings["level"]
        noise = self.settings["noise"]
        return value + (random.gauss(0, noise) if noise else 0.0)

    def state(self) -> dict:
        return {
            "outputs": list(self.outputs),
            "inputs": {into: value for into, (value, _t) in self.inputs.items()},
        }
