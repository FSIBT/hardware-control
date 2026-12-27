"""
Stanford Research Systems DG645 delay generator.

"""

import logging

from ...base import Instrument
from ...base.hooks import substring_hook

logger = logging.getLogger(__name__)


class SRS_DG645(Instrument):
    """Stanford Research Systems DG645 instrument class.

    Manual: https://www.thinksrs.com/downloads/pdfs/manuals/DG645m.pdf

    PARAMETERS
        * TRIGGER_SOURCE (*INTERNAL*, *EXTERNAL_RISING*, *EXTERNAL_FALLING*, *SINGLE_EXTERNAL_RISING*, *SINGLE_EXTERNAL_FALLING*, *SINGLE*, *LINE*)
            * Trigger source.
        * TRIGGER_LEVEL (*float*)
            * Level for external triggers in V.
        * INTERNAL_TRIGGER_RATE (*float*)
            * Rate of the internal trigger in Hz.
        * BURST_COUNT (*int*)
            * Number of pulses in a burst.
        * BURST_DELAY (*float*)
            * Delay of the burst in s.
        * BURST_PERIOD (*float*)
            * Time between the pulses of a burst in s.
        * CH<X>_OUTPUT_OFFSET, CH<X>_OUTPUT_AMPLITUDE (*float*)
            * Level of output 'X' (AB, CD, EF or GH) in V.
        * CH<X>_OUTPUT_POLARITY (*0*, *1*)
            * Polarity of output 'X': 1 is positive.
        * CH<X>_RELATIVE
            * Channel that the delay of 'X' (T0, T1 or A to H) refers to. To set
              it, give the number of that channel and the delay in s, e.g. "0,1e-6".

    COMMANDS
        * SINGLE_TRIGGER
            * Set the trigger source to single shot, which triggers once.
    """

    _CHANNEL_NAMES_B = {
        "T0": "0",
        "AB": "1",
        "CD": "2",
        "EF": "3",
        "GH": "4",
    }

    _CHANNEL_NAMES_C = {
        "T0": "0",
        "T1": "1",
        "A": "2",
        "B": "3",
        "C": "4",
        "D": "5",
        "E": "6",
        "F": "7",
        "G": "8",
        "H": "9",
    }

    def __init__(
        self,
        instrument_name: str = "SRS_DG645",
        connection_addr: str = "",
    ):
        super().__init__(
            instrument_name=instrument_name,
            connection_addr=connection_addr,
        )

        self.manufacturer = "SRS"
        self.model = "DG645"

        #   Device Specific Values
        self.delay = 0.25
        self.startup_delay = 3.0
        self._termination = "\r\n"

        self.check_connection_commands = ["*IDN?"]

        self.add_command("SINGLE_TRIGGER", "TSRC 5")
        self.add_parameter(
            "TRIGGER_SOURCE",
            read_command="TSRC?",
            set_command="TSRC {}",
            dummy_return="0",
            type=str,
        )
        trigger_source = {
            "INTERNAL": "0",
            "EXTERNAL_RISING": "1",
            "EXTERNAL_FALLING": "2",
            "SINGLE_EXTERNAL_RISING": "3",
            "SINGLE_EXTERNAL_FALLING": "4",
            "SINGLE": "5",
            "LINE": "6",
        }

        self.add_lookup("TRIGGER_SOURCE", trigger_source)

        self.add_parameter(
            "TRIGGER_LEVEL",
            read_command="TLVL?",
            set_command="TLVL {}",
            dummy_return="1.0",
            type=float,
            unit="V",
            restore=True,
        )

        self.add_parameter(
            "INTERNAL_TRIGGER_RATE",
            read_command="TRAT?",
            set_command="TRAT {}",
            dummy_return="3.0",
            type=float,
            unit="Hz",
            restore=True,
        )

        self.add_parameter(
            "BURST_COUNT",
            read_command="BURC?",
            set_command="BURC {}",
            dummy_return="500",
            type=int,
            restore=True,
        )

        self.add_parameter(
            "BURST_DELAY",
            read_command="BURD?",
            set_command="BURD {}",
            dummy_return="500.0",
            type=float,
            unit="s",
            restore=True,
        )

        self.add_parameter(
            "BURST_PERIOD",
            read_command="BURP?",
            set_command="BURP {}",
            dummy_return="500.0",
            type=float,
            unit="s",
            restore=True,
        )

        for inst_ch_name, channel in self._CHANNEL_NAMES_B.items():
            if inst_ch_name in ["T0", "T1"]:
                continue
            self.add_parameter(
                f"CH{inst_ch_name}_OUTPUT_OFFSET",
                read_command=f"LOFF? {channel}",
                set_command=f"LOFF {channel},{{}}",
                dummy_return="0.2",
                type=float,
                unit="V",
                restore=True,
            )
            self.add_parameter(
                f"CH{inst_ch_name}_OUTPUT_AMPLITUDE",
                read_command=f"LAMP? {channel}",
                set_command=f"LAMP {channel},{{}}",
                dummy_return="3.2",
                type=float,
                unit="V",
                minimum=0.1,
                maximum=4,
                restore=True,
            )
            self.add_parameter(
                f"CH{inst_ch_name}_OUTPUT_POLARITY",
                read_command=f"LPOL? {channel}",
                set_command=f"LPOL {channel},{{}}",
                dummy_return="1",
                type=int,
                choices=(0, 1),
                restore=True,
            )

        for inst_ch_name, channel in self._CHANNEL_NAMES_C.items():
            # the reply is 'relative channel','delay'; only return the channel
            self.add_parameter(
                f"CH{inst_ch_name}_RELATIVE",
                read_command=f"DLAY? {channel}",
                set_command=f"DLAY {channel},{{}}",
                post_hooks=[
                    substring_hook(None, 1),
                    self.numeric_to_alpha,
                ],
                dummy_return="0,+0.000000000000",
                type=str,
                restore=True,
            )

    def on_connect(self):
        """Clear the status every time we connect to the instrument."""
        self.write("*CLS")

    def numeric_to_alpha(self, value):
        inverse_CHANNEL_NAMES = {b: a for a, b in self._CHANNEL_NAMES_C.items()}
        value = inverse_CHANNEL_NAMES[value]

        return value
