"""
.. image:: /images/SpellmanSL120P300.png
  :height: 200

"""

import logging

import numpy as np


from ...base import Instrument
from ...base.hooks import (
    format_float,
    format_int,
    reject_above_limit,
    scaling_converter,
)

logger = logging.getLogger(__name__)

"""Reads out: HV, current, interlock status and Sets the HV"""


class Spellman_SL(Instrument):
    """Spellman SL 120KV 300W high voltage power supply instrument class.

    PARAMETERS
        * CH0_V_READ (*float*)
            * Present voltage of channel 0.
        * CH0_I_READ (*float*)
            * Present current of channel 0.
        * CH0_V_SET (*float*)
            * New voltage to set for channel 0.
        * CH0_I_SET (*float*)
            * New current to set for channel 0.
        * CH0_STATUS (*dict*)
            * Dictionary of channel 0 status parameters.
        * CH0_<bit> (*INTERLOCK*, *HV_ON*, *OVER_VOLTAGE*, *OVER_CURRENT*, *OVER_POWER*, *REGULATOR_ERROR*, *ARC_FAULT*, *OVER_TEMP*, *ADJUSTABLE_OVERLOAD*, *SYSTEM_FAULT*, REMOTE_LOCAL*)
            * Individual status parameter for channel 0.

    """

    """ip address: 192.168.10.61"""

    def __init__(
        self,
        instrument_name: str = "Spellman_SL",
        connection_addr: str = "",
    ):
        super().__init__(
            instrument_name=instrument_name, connection_addr=connection_addr
        )

        self.max_V = 120
        self.max_I = 2.5

        self.status = {
            "INTERLOCK_CLOSED": 1,
            "HV_ON": 2,
            "OVER_VOLTAGE": 3,
            "OVER_CURRENT": 4,
            "OVER_POWER": 5,
            "REGULATOR_ERROR": 6,
            "ARC_FAULT": 7,
            "OVER_TEMP": 8,
            "ADJUSTABLE_OVERLOAD": 9,
            "SYSTEM_FAULT": 10,
            "REMOTE_MODE": 11,
        }

        COMMANDS = {
            "CH0_HV_ON": f"{chr(2)}99,{chr(3)}",
            "CH0_HV_OFF": f"{chr(2)}98,{chr(3)}",
        }
        for k, v in COMMANDS.items():
            self.add_command(k, v)

        self.add_parameter(
            "CH0_V_READ",
            read_command=f"{chr(2)}14,{chr(3)}",
            post_hooks=[scaling_converter(120 / 4095), format_float(".3f")],
            dummy_return="683",  # in counts of 120 kV / 4095, about 20 kV
            type=float,
            unit="kV",
        )

        self.add_parameter(
            "CH0_I_READ",
            read_command=f"{chr(2)}15,{chr(3)}",
            post_hooks=[scaling_converter(2.5 / 4095), format_float(".4f")],
            dummy_return="1638",  # in counts of 2.5 mA / 4095, about 1 mA
            type=float,
            unit="mA",
        )

        # spellman needs to be in remote mode to set voltage/current
        # can be changed using front dials
        # voltage has to be int
        self.add_parameter(
            "CH0_V_SET",
            set_command=f"{chr(2)}10,{{}},{chr(3)}",
            pre_hooks=[
                reject_above_limit(
                    lambda: self.max_V,
                    f"{instrument_name} CH0_V_SET",
                    allow_negative=False,
                ),
                scaling_converter(4095 / 120),
                format_int,
            ],
            type=float,
            unit="kV",
        )

        self.add_parameter(
            "CH0_I_SET",
            set_command=f"{chr(2)}11,{{}},{chr(3)}",
            pre_hooks=[
                reject_above_limit(
                    lambda: self.max_I,
                    f"{instrument_name} CH0_I_SET",
                    allow_negative=False,
                ),
                scaling_converter(4095 / 2.5),
                format_int,
            ],
            type=float,
            unit="mA",
            restore=True,
        )

        self.add_parameter(
            "CH0_STATUS",
            read_command=f"{chr(2)}32,{chr(3)}",
            post_hooks=[
                self.return_status,
            ],
            dummy_return=["32"] + ["0"] * len(self.status),
            type=dict,
        )

        for param_name, pos in self.status.items():
            self.add_parameter(
                f"CH0_{param_name}",
                read_command=f"{chr(2)}32,{chr(3)}",
                post_hooks=[
                    self.create_parse_status(pos),
                ],
                dummy_return=self.dummy_status_return,
                type=bool,
            )

    def create_parse_status(self, pos):
        def status_value(value):
            return value[pos] == "1"

        return status_value

    def dummy_status_return(self) -> list[str]:
        """Return the fields of a status where each is 1 with a probability of 1/10."""
        return ["32"] + [str(int(np.random.randint(10) == 0)) for _ in self.status]

    def read_package(self) -> list[str]:
        """Read a reply and return its comma separated fields.

        The reply consists of:

        * STX (0x02), the start of the message
        * two digits for the command, and a comma
        * one or more texts separated by commas, "$" for a message that was
          received successfully, or an error: 1 for a wrong number of parameters
          or a parameter out of range, 2 for a parsing error or an invalid command
        * ETX (0x03), the end of the message

        Example: set KV to 1024: ``<STX>10,1024,<ETX>``

        """
        reply = self.device.recv(200).decode("ascii", errors="replace")
        return reply.strip(f"{chr(2)}{chr(3)}").removesuffix(",").split(",")

    def _exchange(self, command: str) -> list[str] | None:
        """Send a command and return the fields of the reply, or None on an error."""
        if self._dummy or not self._online:
            return None
        try:
            self.device.sendall(command.encode())
            fields = self.read_package()
        except Exception:
            logger.error(f"{self.name}: '{command[1:-1]}' failed", exc_info=True)
            self._online = False
            return None
        # the command number is only missing in an error reply
        if fields[0] == "":
            self._log_refused(command, fields[1:])
            return None
        return fields

    def _log_refused(self, command: str, error: list[str]) -> None:
        reason = {
            "1": "wrong number of parameters or parameter out of range",
            "2": "parsing error or invalid command code",
        }.get(error[0] if error else "", f"unexpected reply {error}")
        self.report_problem(f"'{command[1:-1]}' refused: {reason}")

    def write(self, command: str) -> None:
        """Send a set command; the instrument confirms it with a '$'."""
        fields = self._exchange(command)
        if fields is not None and fields[1:] != ["$"]:
            self._log_refused(command, fields[1:])

    def query(self, command: str):
        """Return the value for voltage and current, all fields for the status."""
        fields = self._exchange(command)
        if fields is None:
            return None
        if fields[0] in ("14", "15"):
            return fields[1]
        return fields

    def return_status(self, fields: list[str]) -> dict[str, bool]:
        """Return the status by name; the first field is the command number.

        INTERLOCK_CLOSED, HV_ON, and REMOTE_MODE are True for closed, on, and
        remote. The others are True if there is a fault.
        """
        return {name: fields[pos] == "1" for name, pos in self.status.items()}
