"""
.. image:: /images/Keysight_E36312A.webp
  :height: 200

"""

from functools import partial
import logging

from ...base import Instrument
from ...base.hooks import reject_above_limit

logger = logging.getLogger(__name__)


class Keysight_36300(Instrument):
    """Keysight E36300 Series Triple Output Power Supply base instrument class.

    PARAMETERS
        * VERSION
            * Present SCPI version and version year.
        * ERRORS
            * The last 20 instrument errors.
        * CH<X>_ENABLE (*bool*)
            * Enable and disable the instrument.
        * CH<X>_V_SET (*float*)
            * Instrument voltage for channel 'X'.
        * CH<X>_I_SET (*float*)
            * Instrument current for channel 'X'.
        * CH<X>_V_OUT
            * Output voltage for channel 'X'.
        * CH<X>_I_OUT
            * Output current for channel 'X'.
        * CH<X>_V_PROT (*float*)
            * Level at which overvoltage protection trips for channel 'X'.
        * CH<X>_I_PROT (*bool*)
            * Overcurrent protection for channel 'X': if on, the output switches
              off when it reaches the current in CH<X>_I_SET.

    The attributes ``max_V`` and ``max_I`` hold an optional software limit per
    channel (None: no limit); voltages and currents above it are rejected.

    COMMANDS
        * CLEAR
            * Clear the internal instrument errors.
        * ALLOW_NEG_OUTPUT
            * Allow negative outputs.

    """

    def __init__(
        self,
        instrument_name: str = "Keysight_36300",
        connection_addr: str = "",
    ):
        super().__init__(
            instrument_name=instrument_name,
            connection_addr=connection_addr,
        )

        # The instrument has channels 1, 2, and 3
        self.chan_nums = list(range(1, 4))
        self.max_V = [None] * len(self.chan_nums)
        self.max_I = [None] * len(self.chan_nums)

        self.add_parameter(
            "VERSION",
            read_command="SYST:VERS?",
            dummy_return="YYYY.V",
            type=str,
        )

        self.add_parameter(
            "ERRORS",
            read_command="SYST:ERR?",
            dummy_return="",
            type=str,
        )

        self.add_parameter(
            "PERSONA",
            read_command="SYSTem:PERSona:MODel?",
            dummy_return="3631A",
            type=str,
        )

        for channel in self.chan_nums:
            self.add_parameter(
                f"CH{channel}_ENABLE",
                read_command=f"OUTPUT:STATE? (@{channel})",
                set_command=f"OUTP {{}}, (@{channel})",
                pre_hooks=[lambda value: "ON" if value else "OFF"],
                dummy_return="True",
                type=bool,
            )

            self.add_parameter(
                f"CH{channel}_V_SET",
                read_command=f":SOURCE:VOLT? (@{channel})",
                set_command=f"SOURCE:VOLT {{}}, (@{channel})",
                pre_hooks=[
                    reject_above_limit(
                        partial(self.get_max_V, channel),
                        f"{instrument_name} CH{channel}_V_SET",
                    )
                ],
                dummy_return="5",
                type=float,
                unit="V",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_I_SET",
                read_command=f":SOURCE:CURR? (@{channel})",
                set_command=f"SOURCE:CURR {{}}, (@{channel})",
                pre_hooks=[
                    reject_above_limit(
                        partial(self.get_max_I, channel),
                        f"{instrument_name} CH{channel}_I_SET",
                    )
                ],
                dummy_return="6",
                type=float,
                unit="A",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_V_OUT",
                read_command=f"MEAS:VOLT? (@{channel})",
                dummy_return="4.99",
                type=float,
                unit="V",
            )

            self.add_parameter(
                f"CH{channel}_I_OUT",
                read_command=f"MEAS:CURR? (@{channel})",
                dummy_return="5.99",
                type=float,
                unit="A",
            )

            self.add_parameter(
                f"CH{channel}_V_PROT",
                read_command=None,
                set_command=f"SOURCE:VOLTAGE:PROTECTION {{}}, (@{channel})",
                dummy_return="6",
                type=float,
                unit="V",
                restore=True,
            )

            self.add_parameter(
                f"CH{channel}_I_PROT",
                read_command=None,
                set_command=f"SOURCE:CURRENT:PROTECTION:STATE {{}}, (@{channel})",
                pre_hooks=[lambda value: "ON" if value else "OFF"],
                dummy_return="False",
                type=bool,
                restore=True,
            )

        self.add_command("CLEAR", "*CLS")
        self.add_command("ALLOW_NEG_OUTPUT", "SYST:PERS:MOD E3631A")

    def get_max_V(self, channel):
        """Software limit for the voltage of a channel, or None."""
        return self.max_V[channel - 1]

    def get_max_I(self, channel):
        """Software limit for the current of a channel, or None."""
        return self.max_I[channel - 1]
