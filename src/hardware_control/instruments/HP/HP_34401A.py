"""
Control class to handle HP 34401A Multimeter readouts.

.. image:: /images/HP-34401A.jpg
  :height: 200

Has been tested with HP34401A.
connection works over proprietary driver, with "tasks"
https://engineering.purdue.edu/~aae520/hp34401manual.pdf for the manual


"""

from functools import partial
import logging
import random

from ...base import Instrument

logger = logging.getLogger(__name__)


class HP_33401A(Instrument):
    """A driver for the HP 34401A.

    Currently only a few options are supported. Mainly default 2 and 4
    wire measurements.

    PARAMETERS
        * MEAS_RES (*float*)
            * 2 wire automated resistance measurement
        * MEAS_4RES (*float*)
            * 4 wire automated resistance measurement
        * FETCH (*str*)
            * Readings of the last INIT command
        * CONF_RES, CONF_4RES (*str*)
            * Present configuration of the multimeter

    """

    def __init__(
        self,
        instrument_name: str = "HP_34401A",
        connection_addr: str = "",
    ):
        super().__init__(
            instrument_name=instrument_name,
            connection_addr=connection_addr,
        )

        self.manufacturer = "HP"
        self.model = "34401A"

        self.check_connection_commands = ["*IDN?"]

        ## add some low level command
        self.add_command("SET_TRIG_EXT", "TRIG:SOUR EXT")
        self.add_command("SET_TRIG_INT", "TRIG:SOUR INT")
        self.add_command("INIT", "INIT")
        self.add_command("REMOTE", "SYSTEM:REMOTE")

        # returns the readings of the last INIT
        self.add_parameter(
            "FETCH",
            read_command="FETC?",
            dummy_return="1.0",
            type=str,
        )

        ## add high level measurement command for resistance
        self.add_parameter(
            "MEAS_RES",
            read_command="MEAS:RES?",
            dummy_return=1000.0,
            type=float,
            unit="Ohm",
        )
        self.add_parameter(
            "MEAS_4RES",
            read_command="MEAS:FRES?",
            dummy_return=1000.0,
            type=float,
            unit="Ohm",
        )
        self.add_parameter(
            "CONF_RES",
            read_command="CONF?",
            dummy_return="RES",
            type=str,
        )
        self.add_parameter(
            "CONF_4RES",
            read_command="CONF?",
            dummy_return="FRES",
            type=str,
        )

    def enable_remote(self):
        """Change connection to enable remote commands."""
        if self.connection_type == Instrument.VISA:
            self.device.control_ren(1)
