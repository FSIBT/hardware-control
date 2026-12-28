"""
.. image:: /images/controls/MicrowaveController.png
   :width: 556
   :class: hc-shot
"""

import logging

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIntValidator
from PyQt6.QtWidgets import QGridLayout, QGroupBox, QLabel

from ...base.gui_control import ValidatedControl
from ..widgets import HCComboBox, HCLabel, HCLineEdit, HCOnOffButton

logger = logging.getLogger(__name__)

#: The text and color of each online state
ONLINE_STATES = {
    True: ("online", "green"),
    False: ("offline", "red"),
    None: ("unknown", "gray"),
}


class OnlineLabel(QLabel):
    """A green "online" or a red "offline" for an instrument.

    Unlike the HC widgets it is not grayed out while the instrument is offline.
    """

    def __init__(self, app, instrument: str) -> None:
        super().__init__()
        self.app = app
        self.instrument = instrument
        self.parameter = "ONLINE"
        app.add_widget(instrument, "ONLINE", self)
        self.hc_update()

    def hc_update(self) -> None:
        """Show the online state of the instrument."""
        value = self.app.get_instrument_parameter(self.instrument, "ONLINE")
        text, color = ONLINE_STATES[None if value is None else bool(value)]
        self.setText(text)
        self.setStyleSheet(f"color: {color}; font-weight: bold;")


class MicrowaveController(ValidatedControl, QGroupBox):
    """A GUI for microwave controllers.

    Implements setting the frequency, the power level and on/off, shows the
    values that the instrument reads back, and whether it is online.

    One can customize the power levels that are available. This can be useful,
    if the TPI is used together with an amplifier to generate higher output
    power and one wants these to be shown.

    See Also
    --------
    hardware_control.instruments.trinity_power.TPI
    """

    # Required instrument parameters (validated automatically in __init__)
    _required_parameters = ["FREQUENCY", "OUTPUT_LEVEL", "OUTPUT_ON_OFF"]
    _required_read_only = ["ONLINE"]

    def __init__(
        self,
        app,
        instrument_name: str,
        name: str = "Microwave Controller",
        power_levels: dict | None = None,
    ):
        # Validation happens automatically in super().__init__
        super().__init__(app, instrument_name, name)

        self.app = app
        self.instrument = instrument_name
        self.name = name

        self.online_ind = OnlineLabel(self.app, self.instrument)

        freq_val = QIntValidator(35_000, 4_400_000)
        self.frequency = HCLineEdit(
            self.app,
            self.instrument,
            "FREQUENCY",
            label="Frequency set (kHz)",
            label_align="right",
            validator=freq_val,
        )
        # in full: with the unit, the label would show 2.45e+06 kHz
        self.frequency.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.frequency_read = HCLabel(
            self.app,
            self.instrument,
            "FREQUENCY",
            label="Frequency out (kHz)",
            label_align="right",
            unit="",
        )

        if power_levels is None:
            power_levels = {
                "9 dBm": "9",
                "8 dBm": "8",
                "7 dBm": "7",
                "6 dBm": "6",
                "5 dBm": "5",
                "4 dBm": "4",
                "3 dBm": "3",
                "2 dBm": "2",
                "1 dBm": "1",
                "0 dBm": "0",
                "-1 dBm": "-1",
                "-2 dBm": "-2",
                "-3 dBm": "-3",
                "-4 dBm": "-4",
                "-5 dBm": "-5",
                "-6 dBm": "-6",
                "-7 dBm": "-7",
                "-8 dBm": "-8",
                "-9 dBm": "-9",
            }
        self.power = HCComboBox(
            self.app,
            self.instrument,
            parameter="OUTPUT_LEVEL",
            label="Power set",
            items=list(power_levels.keys()),
            lookuptable=power_levels,
            label_align="right",
        )
        self.power_read = HCLabel(
            self.app,
            self.instrument,
            parameter="OUTPUT_LEVEL",
            label="Power out",
            label_align="right",
            unit="",
        )
        # the names of the levels, e.g. "200 W (2 dBm)", as in the list to set them
        names = {str(level): name for name, level in power_levels.items()}

        def power_out(value):
            on = self.app.get_instrument_parameter(self.instrument, "OUTPUT_ON_OFF")
            if on is not None and not on:
                return "0 W"
            return names.get(str(value), f"{value} dBm")

        self.power_read.add_widget_hook(power_out)
        # also shown again when the output is turned on or off
        self.app.add_widget(self.instrument, "OUTPUT_ON_OFF", self.power_read)

        self.on_off = HCOnOffButton(
            self.app,
            self.instrument,
            parameter="OUTPUT_ON_OFF",
            label="",
            show_icon=True,
            text_pretext="MW",
        )

        # All parameters auto-registered through HC widgets

        # the online state where the other rows have their label
        self.layout = QGridLayout()
        self.layout.addWidget(self.online_ind, 0, 0)
        self.layout.addWidget(self.on_off, 0, 1)
        rows = [self.power, self.power_read, self.frequency, self.frequency_read]
        for row, widget in enumerate(rows, start=1):
            self.layout.addWidget(widget.label, row, 0)
            self.layout.addWidget(widget, row, 1)
        # free space goes below the widgets, not between them
        self.layout.setRowStretch(self.layout.rowCount(), 1)
        self.setLayout(self.layout)
