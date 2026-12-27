"""
.. image:: /images/CAENR14xxET.jpg
  :height: 200

.. image:: /images/CAENR803x.jpg
  :height: 200

"""

from functools import partial
import logging
import re

import numpy as np


from ...base import Instrument
from ...base.hooks import (
    scaling_converter,
    format_int,
    reject_above_limit,
)
from .caen_simulator import CaenSimulator

logger = logging.getLogger(__name__)


# replies to a refused command: wrong command, channel, parameter or value, or
# a set while the instrument is in local mode
_ERROR_REPLY = re.compile(r"\b(CMD|CH|PAR|VAL|LOC):ERR")


# replies of a channel that is off, and of a value, for dummy mode
_DUMMY_STATUS_OFF = "#BD:00,CMD:OK,VAL:00000"


def _dummy_reply(value: str | float) -> str:
    """Return the reply of the CAEN with a value; numbers with 6 digits at most."""
    if isinstance(value, float):
        value = f"{value:.6g}"
    return f"#BD:00,CMD:OK,VAL:{value}"


# turns the values of the simulator into replies
_DUMMY_REPLY = _dummy_reply


def _parse_instrument_response(value: str) -> str | None:
    """Return the value in a reply, or None if there is none."""
    # sockets return the control character as the two characters '\\r'
    value = value.strip().removesuffix(r"\r")
    if value.endswith("CMD:OK"):
        return None
    if _ERROR_REPLY.search(value):
        logger.error(f"CAEN: read refused, the reply was '{value}'")
        return None
    _, found, result = value.partition("VAL:")
    if not found:
        logger.error(f"CAEN: no value in the reply '{value}'")
        return None
    return result


def _create_parse_status(bitmask):
    """Create a function that parses the CAEN status."""

    def parse_status(value: str) -> int:
        value = _parse_instrument_response(value)
        if value is None:
            return None
        value = int(float(value))
        return value & bitmask > 0

    return parse_status


class Caen_RSeries(Instrument):
    """CAEN R Series high voltage power supply instrument class.

    PARAMETERS
        * CH<X>_ENABLE (*bool*)
            * On/off status of channel 'X'.
        * CH<X>_V_MAX (*float*)
            * Maximum voltage for channel 'X'.
        * CH<X>_I_MAX (*float*)
            * Maximum current for channel 'X' in A. This limit is kept in the
              driver: a higher CH<X>_I_SET is rejected. It does not change the
              set current, and needs to be set again after a restart of the
              program.
        * CH<X>_V_OUT (*float*)
            * Current voltage of channel 'X'.
        * CH<X>_I_OUT (*float*)
            * Current current of channel 'X'.
        * CH<X>_V_SET (*float*)
            * New voltage to set for channel 'X'.
        * CH<X>_I_SET (*float*)
            * New current to set for channel 'X'.
        * CH<X>_STATUS (*dict*)
            * Dictionary of channel 'X' status parameters.
        * CH<X>_<bit> (*ON_OFF*, *RAMPING_UP*, *RAMPING_DOWN*, *OVER_CURRENT*, *OVER_VOLTAGE*, *UNDER_VOLTAGE*, *MAX_VOLTAGE*, *TRIPPED*, *OVER_POWER*, *OVER_TEMPERATURE*, *DISABLED*, *KILL*, *INTERLOCKED*, *CALIBRATION_ERROR*)
            * Individual status parameter for channel 'X'.

    In dummy mode a :class:`~.caen_simulator.CaenSimulator` ramps the outputs,
    limits the current and trips.
    """

    simulator = CaenSimulator

    def __init__(
        self,
        instrument_name: str = "Caen_RSeries",
        connection_addr: str = "",
        num_channels: int = 16,
    ):
        super().__init__(
            instrument_name=instrument_name, connection_addr=connection_addr
        )

        # software limits for the current in A, for the channels that have one
        self.max_I = {}

        self.status = {
            "ON_OFF": 1,
            "RAMPING_UP": 2,
            "RAMPING_DOWN": 4,
            "OVER_CURRENT": 8,
            "OVER_VOLTAGE": 16,
            "UNDER_VOLTAGE": 32,
            "MAX_VOLTAGE": 64,
            "TRIPPED": 128,
            "OVER_POWER": 256,
            "OVER_TEMPERATURE": 512,
            "DISABLED": 1024,
            "KILL": 2048,
            "INTERLOCKED": 4096,
            "CALIBRATION_ERROR": 8192,
        }

        for channel in range(num_channels):
            self.add_parameter(
                f"CH{channel}_ENABLE",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:STAT",
                set_command=f"$BD:00,CMD:SET,CH:{channel},PAR:{{}}",
                pre_hooks=[lambda value: "ON" if value else "OFF"],
                post_hooks=[_create_parse_status(1)],
                dummy_return=_DUMMY_STATUS_OFF,
                dummy_reply=_DUMMY_REPLY,
                type=bool,
            )

            self.add_parameter(
                f"CH{channel}_V_MAX",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:MAXV",
                set_command=f"$BD:00,CMD:SET,CH:{channel},PAR:MAXV,VAL:{{}}",
                post_hooks=[
                    _parse_instrument_response,
                ],
                dummy_return=_dummy_reply("20.0"),
                dummy_reply=_DUMMY_REPLY,
                type=float,
                unit="V",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_I_MAX",
                read_command=partial(self.max_I.get, channel),
                set_command=partial(self._set_I_max, channel),
                dummy_return="25.0",
                type=float,
                unit="A",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_RAMP_UP",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:RUP",
                set_command=f"$BD:00,CMD:SET,CH:{channel},PAR:RUP,VAL:{{}}",
                post_hooks=[_parse_instrument_response],
                dummy_return=_dummy_reply("13.0"),
                dummy_reply=_DUMMY_REPLY,
                type=float,
                unit="V/s",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_RAMP_DOWN",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:RDW",
                set_command=f"$BD:00,CMD:SET,CH:{channel},PAR:RDW,VAL:{{}}",
                post_hooks=[_parse_instrument_response],
                dummy_return=_dummy_reply("13.0"),
                dummy_reply=_DUMMY_REPLY,
                type=float,
                unit="V/s",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_RAMP_UPDOWN",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:RUP",  # not sure what the best to do here is
                set_command=self._set_ramp_up_down(channel),
                post_hooks=[_parse_instrument_response],
                dummy_return=_dummy_reply("13.0"),
                dummy_reply=_DUMMY_REPLY,
                type=float,
                unit="V/s",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_V_OUT",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:VMON",
                post_hooks=[
                    _parse_instrument_response,
                ],
                dummy_return=_dummy_reply("10.0"),
                dummy_reply=_DUMMY_REPLY,
                type=float,
                unit="V",
            )

            self.add_parameter(
                f"CH{channel}_I_OUT",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:IMON",
                post_hooks=[
                    _parse_instrument_response,
                    scaling_converter(1e-6),
                ],
                dummy_return=_dummy_reply("15.0"),
                dummy_reply=_DUMMY_REPLY,
                type=float,
                unit="A",
            )

            self.add_parameter(
                f"CH{channel}_V_SET",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:VSET",
                set_command=f"$BD:00,CMD:SET,CH:{channel},PAR:VSET,VAL:{{}}",
                post_hooks=[_parse_instrument_response],
                dummy_return=_dummy_reply("10.0"),
                dummy_reply=_DUMMY_REPLY,
                type=float,
                unit="V",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_I_SET",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:ISET",
                set_command=f"$BD:00,CMD:SET,CH:{channel},PAR:ISET,VAL:{{}}",
                pre_hooks=[
                    reject_above_limit(
                        partial(self.max_I.get, channel),
                        f"{instrument_name} CH{channel}_I_SET",
                    ),
                    scaling_converter(1e6),
                ],
                post_hooks=[
                    _parse_instrument_response,
                    scaling_converter(1e-6),
                ],
                dummy_return=_dummy_reply("15.0"),
                dummy_reply=_DUMMY_REPLY,
                type=float,
                unit="A",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_POWER_DOWN",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:PDWN",
                set_command=f"$BD:00,CMD:SET,CH:{channel},PAR:PDWN,VAL:{{}}",
                post_hooks=[
                    _parse_instrument_response,
                ],
                dummy_return=_dummy_reply("KILL"),
                dummy_reply=_DUMMY_REPLY,
                type=str,
                choices=("KILL", "RAMP"),
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_STATUS",
                read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:STAT",
                post_hooks=[
                    _parse_instrument_response,
                    format_int,
                    self._return_status,
                ],
                dummy_return=_DUMMY_STATUS_OFF,
                dummy_reply=_DUMMY_REPLY,
                type=dict,
            )

            for bit_name, bit in self.status.items():
                self.add_parameter(
                    f"CH{channel}_{bit_name}",
                    read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:STAT",
                    post_hooks=[_create_parse_status(bit)],
                    dummy_return=self.dummy_status_return,
                    dummy_reply=_DUMMY_REPLY,
                    type=bool,
                )

    def dummy_status_return(self) -> str:
        """Return a status where each bit is set with a probability of 1/10."""
        status = sum(bit for bit in self.status.values() if np.random.randint(10) == 0)
        return _dummy_reply(str(status))

    def _set_I_max(self, channel, value):
        self.max_I[channel] = float(value)
        self.warn_if_above_limit(f"CH{channel}_I_SET", float(value))

    def _set_ramp_up_down(self, channel):
        """Set both up and down ramp values.

        In Volts/second
        """

        def set_ramp_value(value):
            self.set_value(f"CH{channel}_RAMP_UP", value)
            self.set_value(f"CH{channel}_RAMP_DOWN", value)

        return set_ramp_value

    def _return_status(self, value):
        return {name: bool(value & bit) for name, bit in self.status.items()}

    def write(self, command: str):
        """The write commands on the CAEN always send back a '#CMD:OK' that needs to be read back."""
        reply = self.query(command)
        if reply is not None and _ERROR_REPLY.search(reply):
            self.report_problem(f"'{command}' refused, the reply was '{reply}'")
