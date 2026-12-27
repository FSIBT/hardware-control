"""
Control class to handle different picoscopes.

.. image:: /images/Pico_6000.jpg
  :height: 200

Currently supports 2000, 5000, and 6000 Picoscopes.

"""

from functools import partial, wraps
import logging
import numpy as np

from ...base import Instrument
from ..utility import simulated_waveform
from .picoscope_simulator import PicoscopeSimulator

logger = logging.getLogger(__name__)

from ...base.hooks import format_float
from ...base.result import Status

from picoscope.ps2000a import PS2000a
from picoscope.ps5000a import PS5000a
from picoscope.ps6000 import PS6000


def open_scope(scope_class):
    """Create a scope object of the picoscope package and connect to it.

    Its ``__del__`` needs ``handle``, which its ``__init__`` only sets after loading the
    library of Pico Technology. Without the library, every failed attempt to connect
    printed an AttributeError when the object was deleted.
    """
    scope = scope_class.__new__(scope_class)
    scope.handle = None
    scope.__init__()
    return scope


def pico_error_check(func):
    """Decorator to log all errors thrown by Picoscope python package.

    Only for reading: an error in a function that sets something goes on to the App.
    """

    @wraps(func)
    def pico_error_wrapper(*args, **kwargs):
        try:
            ret = func(*args, **kwargs)
            return ret
        except Exception as e:
            logger.error(
                f"Picoscope {e.__class__.__name__} while calling {func.__name__}: {e}"
            )

    return pico_error_wrapper


class Picoscope(Instrument):
    """Picotech Picoscpe 2000a and 5000a series instrument class.

    Notes
    -----
    1. The picoscope.ps5000a python library is meant for both 5000a and 5000b
    series instruments.
    2. Picoscope channels are numbered such that the first channel is 0.

    PARAMETERS
        * TIMEBASE (*float*)
            * Horizontal resolution in time per division.
        * TIME_OFFSET (*float*)
            * Time offset from trigger.
        * TRIGGER_LEVEL (*float*)
            * Trigger level.
        * TRIGGER_EDGE (*BOTH*, *NEG*, *POS*, *ALT*)
            * Edge of waveform that the picoscope triggers on.
        * TRIGGER_CHANNEL (*int*)
            * The channel (1,2,3, or 4) to trigger on.
        * CH<X>_VOLTS_DIV (*float*)
            * The voltage per division for channel 'X'.
        * CH<X>_OFFSET (*float*)
            * The voltage offset for channel 'X'.
        * CH<X>_PROBE_ATTEN (*float*)
            * Probe attenuation for channel 'X'. For example, providing the value '10' would indicate a 10x or 10:1 probe.
        * CH<X>_COUPLING (*AC*, *DC*)
            * Coupling mode for channel 'X'.
        * CH<X>_WAVEFORM
            * Most recent waveform measurement from channel 'X'.

    COMMANDS
        * SINGLE_TRIGGER
            * Set the instrument to trigger once.
    """

    simulator = PicoscopeSimulator

    def __init__(
        self,
        instrument_name: str,
        pico_series: str,
        channels: list,
        timeout_ms: int = 20_000,
    ):
        super().__init__(instrument_name=instrument_name)
        self.ps = None

        self.pico_series = pico_series
        self.channels = channels
        self.timeout_ms = timeout_ms  # time (in ms) instrument waits for trigger before auto-triggering

        self.num_vert_divisions = 8
        self.record_length = 1e3  # Maximum 64 MS
        self.trigger_channel = 0
        self.offset_position = 0
        self.timebase = 10e-3  # time/div * number of divisions

        self.measurements = ["", "", "", "", ""]
        self.channel_params = {}
        self.trigger_params = {
            "trigger_level": 1.0,
            "channel": 0,
            "edge": "Rising",
        }

        self.add_parameter(
            "TIMEBASE",
            read_command=self._get_timebase,
            set_command=self._set_timebase,
            dummy_return="5e-3",
            type=float,
            unit="s",
            restore=True,
        )
        self.add_parameter(
            "TIME_OFFSET",
            read_command=self._get_timeoffset,
            set_command=self._set_timeoffset,
            dummy_return="6e-3",
            type=float,
            unit="s",
            restore=True,
        )

        self.add_parameter(
            "TRIGGER_LEVEL",
            read_command=self.create_get_trigger_func("trigger_level"),
            set_command=self.create_set_trigger_func("trigger_level"),
            dummy_return=1.0,
            type=float,
            unit="V",
            restore=True,
        )
        self.add_parameter(
            "TRIGGER_CHANNEL",
            read_command=self.create_get_trigger_func("channel"),
            set_command=self.create_set_trigger_func("channel"),
            dummy_return=0,
            type=int,
            restore=True,
        )
        self.add_parameter(
            "TRIGGER_EDGE",
            read_command=self.create_get_trigger_func("edge"),
            set_command=self.create_set_trigger_func("edge"),
            dummy_return="Rising",
            type=str,
            restore=True,
        )

        for channel in self.channels:
            self.channel_params[channel] = {
                "volts_div": 2.0,
                "offset": 0.0,
                "coupling": "DC",
                "probe_atten": 1.0,
            }
            self.add_parameter(
                f"CH{channel}_VOLTS_DIV",
                read_command=partial(self.create_get_channel_range, channel),
                set_command=self.create_set_channel_func(channel, "volts_div"),
                dummy_return=2.0,
                type=float,
                unit="V",
                restore=True,
            )
            self.add_parameter(
                f"CH{channel}_OFFSET",
                read_command=partial(self.create_get_channel_offset, channel),
                set_command=self.create_set_channel_func(channel, "offset"),
                dummy_return=0.0,
                type=float,
                unit="V",
                restore=True,
            )
            self.add_parameter(
                f"CH{channel}_COUPLING",
                read_command=partial(self.create_get_channel_coupling, channel),
                set_command=self.create_set_channel_func(channel, "coupling"),
                dummy_return="DC",
                type=str,
                choices=("AC", "DC"),
                restore=True,
            )
            self.add_parameter(
                f"CH{channel}_PROBE_ATTEN",
                read_command=partial(
                    self.create_get_channel_probe_attenuation, channel
                ),
                set_command=self.create_set_channel_func(channel, "probe_atten"),
                dummy_return=1.0,
                type=float,
                restore=True,
            )
            self.add_parameter(
                f"CH{channel}_WAVEFORM",
                read_command=partial(self._read_waveform, channel),
                set_command=None,
                dummy_return=partial(simulated_waveform, channel),
                type=np.ndarray,
                copy=False,
            )

        self.add_command("SINGLE_TRIGGER", self._trigger)

    def create_set_trigger_func(self, param):
        """Create a function that sets all parameters relating to triggering."""

        def func(value):
            params = {**self.trigger_params, param: value}
            channel = int(params["channel"])
            level = float(params["trigger_level"])
            if level >= float(self.channel_params[channel]["volts_div"]):
                self.report_problem(
                    "Trigger Level must be smaller than Volts/Div.",
                    status=Status.REJECTED,
                )
                return
            if not self._dummy:  # in dummy mode there is no scope
                self.ps.setSimpleTrigger(
                    trigSrc=channel,
                    threshold_V=level,
                    direction=params["edge"],
                    timeout_ms=self.timeout_ms,
                )
            self.trigger_params = params

        return func

    def create_get_trigger_func(self, param):
        """Create a function that gets all parameters relating to triggering."""

        @pico_error_check
        def func():
            return self.trigger_params[param]

        return func

    @pico_error_check
    def create_get_channel_offset(self, channel):
        """Return the voltage offset of a given channel."""
        return self.ps.CHOffset[channel]

    @pico_error_check
    def create_get_channel_coupling(self, channel):
        """Return the coupling of a given channel."""
        coupling = int(self.ps.CHCoupling[channel])
        lookup = {1: "DC", 0: "AC"}
        return lookup[coupling]

    @pico_error_check
    def create_get_channel_range(self, channel):
        """Return the voltage range of a given channel."""
        return self.ps.CHRange[channel]

    @pico_error_check
    def create_get_channel_probe_attenuation(self, channel):
        """Return the probe attenuation of a given channel."""
        return self.ps.ProbeAttenuation[channel]

    def create_set_channel_func(self, channel, param):
        """Create a channel specific function to set a parameter."""

        def func(value):
            params = {**self.channel_params[channel], param: value}
            if not self._dummy:  # in dummy mode there is no scope
                self.ps.setChannel(
                    channel=channel,
                    VRange=float(params["volts_div"]),
                    VOffset=float(params["offset"]),
                    coupling=params["coupling"],
                    probeAttenuation=float(params["probe_atten"]),
                )
            self.channel_params[channel] = params

        return func

    @pico_error_check
    def _get_timebase(self):
        return self.ps.sampleInterval * self.ps.noSamples

    def _set_timebase(self, value):
        timebase = max(float(value), 5e-6)
        if self._dummy:  # there is no scope
            self.timebase = timebase
            return
        sampling_interval = timebase / self.record_length
        self.ps.setSamplingInterval(sampling_interval, timebase)
        self.timebase = timebase
        # could not get normal readout mode to work, so using memory Segments and bulk readout
        self.ps.memorySegments(1)
        self.ps.setNoOfCaptures(1)

    def _get_timeoffset(self):
        return self.offset_position

    def _set_timeoffset(self, value):
        self.offset_position = float(value)

    def _trigger(self):
        self.ps.runBlock(pretrig=self.offset_position / self.timebase)
        self.ps.waitReady()

    def establish_connection(self):
        """Establish connection to Picoscope based on series."""
        try:
            if self.pico_series == "2000a":
                self.ps = open_scope(PS2000a)
            elif self.pico_series == "5000a":
                self.ps = open_scope(PS5000a)
            elif self.pico_series == "6000":
                self.ps = open_scope(PS6000)
            else:
                logger.error(
                    f"Unknown picoscope series: {self.pico_series}. "
                    f"Expected '2000a', '5000a', or '6000'."
                )
                return False
            return True
        except Exception as e:
            logger.error(
                f"({self.name}) ERROR connecting with picoscope: {e}.", exc_info=True
            )
            return False

    def close(self):
        """Close connection to the instrument."""
        if self._dummy:
            logger.debug(f"{self.name}: Dummy connection closed.")
            return

        if self.ps is None:
            logger.warning(f"{self.name}: Called close with no device defined.")
            return

        self.ps.stop()
        self.ps.close()

    def cleanup_connection(self) -> None:
        """Clean up connection resources.

        Called when connection is lost or before reconnecting.
        Override this for custom cleanup logic (e.g., custom device types).

        Default implementation calls self.ps.close() and sets device to None.
        """
        if self.ps is not None:
            try:
                self.ps.close()
                logger.debug(f"{self.name}: closed device connection")
            except Exception as e:
                logger.debug(f"{self.name}: error closing device: {e}")
            self.ps = None

    def _check_connection(self):
        """TODO: could use ps.ping() to test"""
        if not self._online:
            return False

        return True

    def _read_waveform(self, channel: str):
        """Reads a waveform from the oscilloscope.

        Returns
        -------
        waveform : numpy.ndarray
            The times and the voltages, with the shape (2, number of points)
        """

        try:
            data = self.ps.getDataV(channel)
            volts = np.asarray(data)

            # Get time values
            t = np.linspace(0, self.ps.sampleInterval * self.ps.noSamples, len(volts))
            t = t - t[-1] * self.offset_position / self.timebase
        except OSError as e:
            if "PICO_NO_SAMPLES_AVAILABLE" in e.args[0]:
                logger.error(
                    "Failed to read waveform data from scope: no data available"
                )
            else:
                logger.error("Failed to read waveform data from scope", exc_info=True)
            return
        except AttributeError as e:
            if "maxSamples" in e.args[0]:
                logger.error(
                    "Failed to read waveform data from scope: TIMEBASE not set"
                )
            elif "noSamples" in e.args[0]:
                logger.error(
                    "Failed to read waveform data from scope: TIMEBASE not set"
                )
            else:
                logger.error("Failed to read waveform data from scope", exc_info=True)
            return

        return np.array([t, volts])
