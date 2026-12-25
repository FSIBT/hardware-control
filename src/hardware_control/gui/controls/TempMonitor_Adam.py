"""
.. image:: /images/controls/TempMonitor_Adam.png
   :width: 460
   :class: hc-shot
"""

import logging

from PyQt6.QtWidgets import QGroupBox

from ...base.gui_control import ValidatedControl
from ..widgets import HCLabel, HCGridLayout

logger = logging.getLogger(__name__)


class TempMonitor_Adam(ValidatedControl, QGroupBox):
    """
    A control program for temperature monitors.

    Parameters
    ----------
    app : hardware_control.App
        The main app instance
    instrument_name: str
        The name of the temperature monitor instrument
    channels : list
        A list of channels to be shown in the control program
    label_list : list
        Names to be displayed next to the channels

    See Also
    --------
    hardware_control.instruments.advantech.Adam_6015
    """

    # No class-level required parameters - they're dynamically determined from channel_list

    def __init__(
        self,
        app,
        instrument: str,
        channel_list: list[int],
        label_list: list[str] | None = None,
        columns=2,
    ):
        # Validation happens automatically in super().__init__
        super().__init__(app, instrument, instrument)

        self.app = app
        self.instrument = instrument

        self.channel_list = channel_list
        if label_list is None:
            self.label_list = [f"{channel} temperature" for channel in channel_list]
        else:
            self.label_list = label_list

        self.widgets = []
        for channel, label in zip(self.channel_list, self.label_list):
            temperature = HCLabel(
                self.app,
                self.instrument,
                parameter=f"CH{channel}_READ_TEMPERATURE",
                label=label,
                unit="C",
                use_prefix=False,
                label_align="right",
            )
            self.widgets.append(temperature)

        # All parameters auto-registered through HC widgets

        self.grid = HCGridLayout(self.widgets, columns=columns)
        self.setLayout(self.grid)

        logger.debug("Initalized TempMonitor_Adam")
