"""Driver for the Keithley 2400 source meter.

.. image:: /images/Keithley_2400.jpg
  :height: 200

Photo: `Dave Jones
<https://commons.wikimedia.org/wiki/File:Keithley_2400_Source_Measure_Unit_(16460720980).jpg>`__,
`CC BY 2.0 <https://creativecommons.org/licenses/by/2.0/>`__, cropped.
"""

from functools import partial
import logging
import random

from ...base import Instrument

logger = logging.getLogger(__name__)


# a reply to a measurement: voltage, current, resistance, time, and status
_DUMMY_MEASUREMENT = (
    "+1.000000E+00,+1.000000E-03,+1.000000E+03,+0.000000E+00,+0.000000E+00"
)


class Keithley_2400(Instrument):
    """A driver for the Keithley 2400 source meter."""

    def __init__(
        self,
        instrument_name: str = "Keithley_2400",
        connection_addr: str = "",
    ):
        super().__init__(
            instrument_name=instrument_name,
            connection_addr=connection_addr,
            default_port=7777,
        )

        self.manufacturer = "Keithley"
        self.model = "2400"

        self._termination = "\n"
        ## the <RMT> also include an EOI char, need to test

        self.check_connection_commands = ["*IDN?"]

        ## add some low level command
        self.add_command(f"SEND_TRIG", f"*TRG")

        # queries: these return the last reading
        self.add_parameter(
            "FETCH",
            read_command=":FETC?",
            dummy_return="1.0",
            type=str,
        )
        self.add_parameter(
            "DATA",
            read_command=":DATA?",
            dummy_return="1.0",
            type=str,
        )

        ## add high level measurement command for resistance
        self.add_parameter(
            "MEAS_RES",
            read_command=f":MEAS:RES?",
            post_hooks=[self.parse_resistor],
            dummy_return=_DUMMY_MEASUREMENT,
            type=float,
            unit="Ohm",
        )
        self.add_parameter(
            "MEAS_VOLT",
            read_command=f":MEAS:VOLT?",
            post_hooks=[self.parse_voltage],
            dummy_return=_DUMMY_MEASUREMENT,
            type=float,
            unit="V",
        )
        self.add_parameter(
            "CONF_RES",
            read_command=f":CONF:RES?",
            dummy_return="RES",
            type=str,
        )

    def parse_resistor(self, value):
        value = value.split(",")[2]
        return value

    def parse_voltage(self, value):
        value = value.split(",")[0]
        return value

    def read_status(self, channel):
        """
        Read all settings of the instrument

        """
        if self._dummy:
            status = {}
            status["CONF"] = "1"
            status["NAME"] = "dummy"
        else:
            status = {}
            status["CONF"] = self.query(f":CONF? {channel}")

        return status
