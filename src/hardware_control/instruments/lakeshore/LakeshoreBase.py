"""
Base class for Lake Shore temperature measurement instruments.

"""

from functools import partial
import logging
import math
import random
import time

from ...base import Instrument

logger = logging.getLogger(__name__)


def simulated_temperature(channel: int | str) -> float:
    """A temperature in K that changes slowly, for dummy mode."""
    number = sum(str(channel).encode())
    slow = math.sin(time.time() / 40 + number)
    return round(290 + number % 7 * 5 + 6 * slow + random.gauss(0, 0.1), 3)


class LakeshoreBase(Instrument):
    """
    Most Lake Shore instrument seem to use the same basic commands and differ mostly in channel
    numbers, etc.
    """

    def __init__(
        self,
        instrument_name: str = "LAKESHORE_224",
        connection_addr: str = "",
        default_port: int = 7777,
        num_channels: int = 0,
        active_channels=None,
    ):
        super().__init__(
            instrument_name=instrument_name,
            connection_addr=connection_addr,
            default_port=7777,
        )

        self.manufacturer = "Lakeshore"
        self.model = "not set"

        self.num_channels = num_channels
        self.active_channels = active_channels
        self._termination = "\r\n"

        # curves of the channels that were turned off
        self._curves = {}

        self.check_connection_commands = ["*IDN?"]

        for channel in self.active_channels:
            self.add_command(f"SET_CH{channel}_OFF", f"INCRV {channel},0")
            self.add_command(
                f"READ_CH{channel}_STATUS", partial(self.read_status, channel)
            )

            self.add_parameter(
                f"CH{channel}_CURVE",
                read_command=f"INCRV? {channel}",
                set_command=f"INCRV {channel},{{}}",
                dummy_return=1,
                type=int,
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_READ_TEMP",
                read_command=f"KRDG? {channel}",
                post_hooks=[lambda value: value if value != "00" else None],
                dummy_return=partial(simulated_temperature, channel),
                type=float,
                unit="K",
            )

            self.add_parameter(
                f"CH{channel}_ON-OFF",
                read_command=f"INCRV? {channel}",
                set_command=partial(self.set_on_off, channel),
                post_hooks=[lambda value: int(value) != 0],
                dummy_return="True",
                type=bool,
                restore=True,
            )

    def set_on_off(self, channel, value):
        """Turn the conversion to a temperature on or off.

        Off means that no curve is selected. On selects the curve again that was
        in use before.
        """
        if self._dummy:
            return
        present = self.query(f"INCRV? {channel}")
        if present is None:
            self.report_problem(f"the present curve of channel {channel} is not known")
            return
        is_on = int(present) != 0
        if not value:
            if is_on:
                self._curves[channel] = int(present)
                self.write(f"INCRV {channel},0")
        elif not is_on:
            if channel in self._curves:
                self.write(f"INCRV {channel},{self._curves[channel]}")
            else:
                self.report_problem(
                    f"the curve of channel {channel} is not known, "
                    f"set CH{channel}_CURVE to turn it on."
                )

    def read_status(self, channel):
        """
        Read all settings of the instrument

        """
        if self._dummy:
            status = {}
            status["CURVE"] = "1"
            status["NAME"] = "dummy"
        else:
            status = {}
            status["CURVE"] = self.query(f"INCRV? {channel}")
            status["NAME"] = self.query(f"INNAME? {channel}")

        return status
