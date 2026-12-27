"""Siglent SDG Series.

.. image:: /images/SDG1000X.webp
  :height: 200

See class definition for details.

"""

import logging
import re

from ...base import Instrument
from ...base.hooks import splitter, format_float

logger = logging.getLogger(__name__)


# the waveform of a channel in dummy mode, as in the reply to C1:BSWV?
_DUMMY_WAVE = "WVTP,SQUARE,FRQ,100HZ,AMP,2V,OFST,0V"


def _number(name: str, unit: str):
    """Create a hook that finds a number in a reply, e.g. 'FRQ,1000HZ'.

    The fields in the reply depend on the model and the waveform, e.g. noise has
    no frequency. The value is then None.
    """

    def converter(reply):
        fields = reply.strip().split(" ")[-1].split(",")
        value = dict(zip(fields[::2], fields[1::2])).get(name)
        if value is None:
            logger.debug(f"Siglent_SDG: no {name} in the reply '{reply}'")
            return None
        match = re.fullmatch(rf"([-+.\dE]+?)({unit})?", value, re.IGNORECASE)
        if match is None:
            logger.error(f"Siglent_SDG: cannot read {name} in the reply '{reply}'")
            return None
        return match[1]

    return converter


class Siglent_SDG(Instrument):
    """Siglent SDG Series instrument class.

    Instrument home page: https://www.siglent.eu/waveform-generators

    """

    def __init__(
        self,
        instrument_name: str = "SIGLENT-SDG",
        connection_addr: str = "",
    ):
        super().__init__(
            instrument_name=instrument_name,
            connection_addr=connection_addr,
        )

        self.number_of_channels = 2

        for ch in range(1, self.number_of_channels + 1):
            self.add_parameter(
                f"CH{ch}_ENABLE",
                read_command=f"C{ch}:OUTP?",
                set_command=f"C{ch}:OUTP {{}}",
                post_hooks=[splitter([0]), splitter([-1], delimiter=" ")],
                dummy_return=f"C{ch}:OUTP ON,LOAD,HZ",
                type=bool,
            )
            self.add_lookup(f"CH{ch}_ENABLE", {"True": "ON", "False": "OFF"})

            self.add_parameter(
                f"CH{ch}_WAVEFORM",
                read_command=f"C{ch}:BSWV?",
                set_command=f"C{ch}:BSWV WVTP,{{}}",
                post_hooks=[splitter([1])],
                dummy_return=f"C{ch}:BSWV {_DUMMY_WAVE}",
                type=str,
                restore=True,
            )
            self.add_lookup(
                f"CH{ch}_WAVEFORM",
                {
                    "Sine": "SINE",
                    "Square": "SQUARE",
                    "Triangle": "RAMP",
                    "Ramp": "RAMP",  # the last one is used for the readback
                    "Pulse": "PULSE",
                    "PRBS": "PRBS",
                    "Noise": "NOISE",
                    "DC": "DC",
                    "Arbitrary": "ARB",
                },
            )
            self.add_parameter(
                f"CH{ch}_FREQUENCY",
                read_command=f"C{ch}:BSWV?",
                set_command=f"C{ch}:BSWV FRQ,{{}}",
                pre_hooks=[format_float(".6E")],
                post_hooks=[_number("FRQ", "HZ")],
                dummy_return=f"C{ch}:BSWV {_DUMMY_WAVE}",
                type=float,
                unit="Hz",
                restore=True,
            )

            self.add_parameter(
                f"CH{ch}_AMPLITUDE",
                read_command=f"C{ch}:BSWV?",
                set_command=f"C{ch}:BSWV AMP,{{}}",
                pre_hooks=[format_float(".6E")],
                post_hooks=[_number("AMP", "V")],
                dummy_return=f"C{ch}:BSWV {_DUMMY_WAVE}",
                type=float,
                unit="V",
                restore=True,
            )

            self.add_parameter(
                f"CH{ch}_OFFSET",
                read_command=f"C{ch}:BSWV?",
                set_command=f"C{ch}:BSWV OFST,{{}}",
                pre_hooks=[format_float(".6E")],
                post_hooks=[_number("OFST", "V")],
                dummy_return=f"C{ch}:BSWV {_DUMMY_WAVE}",
                type=float,
                unit="V",
                restore=True,
            )

            self.add_parameter(
                f"CH{ch}_IMPEDANCE",
                read_command=f"C{ch}:OUTP?",
                set_command=f"C{ch}:OUTP LOAD,{{}}",
                post_hooks=[splitter([2])],
                dummy_return=f"C{ch}:OUTP ON,LOAD,HZ",
                type=str,
                restore=True,
            )
            self.add_lookup(
                f"CH{ch}_IMPEDANCE",
                {
                    "50-OHM": "50",
                    "Hi-Z": "HZ",
                },
            )
