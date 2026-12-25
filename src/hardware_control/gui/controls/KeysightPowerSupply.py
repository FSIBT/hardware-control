"""
.. image:: /images/controls/KeysightPowerSupply.png
   :width: 678
   :class: hc-shot
"""

import logging

from PyQt6.QtWidgets import QGroupBox, QVBoxLayout, QPushButton, QGridLayout

from ...base.gui_control import ValidatedControl
from ..widgets import (
    HCFixedLabel,
    HCLineEdit,
    HCOnOffButton,
    HCGridLayout,
)


logger = logging.getLogger(__name__)


class ChannelDisplay(QVBoxLayout):
    """Widget for individual Keysight Power Supply channels."""

    def __init__(
        self,
        app,
        instrument_name: str,
        channel: int,
        color: str,
        set_voltage_option: bool = False,
        set_current_option: bool = False,
        persona: str = "3631A",
    ):
        super().__init__()

        self.app = app
        self.instrument = instrument_name
        self.color = color
        self.channel = channel
        self.set_voltage_option = set_voltage_option
        self.set_current_option = set_current_option

        if self.set_current_option or self.set_voltage_option:
            init_label = "+000.000000000 xX"
        else:
            init_label = "+000.0000 xX"

        if persona != "3631A":
            # in 3631A mode, you can only turn all channels on/off at the same time.
            # see p71 in Keysight 3600 Series Programming Guide
            self.on_off = HCOnOffButton(
                self.app,
                self.instrument,
                f"CH{channel}_ENABLE",
                label="",
                show_icon=True,
            )
            self.addWidget(self.on_off)

        # Channel voltage readout
        self.voltage = HCFixedLabel(
            self.app,
            self.instrument,
            f"CH{channel}_V_OUT",
            init_label=init_label,
            unit="V",
            color=self.color,
            label_align="right",
        )
        self.addWidget(self.voltage)

        # Channel current readout
        self.current = HCFixedLabel(
            self.app,
            self.instrument,
            f"CH{channel}_I_OUT",
            init_label=init_label,
            unit="A",
            color=self.color,
            label_align="right",
        )
        self.addWidget(self.current)

        # OPTIONAL: Channel voltage setter
        if set_voltage_option:
            self.set_voltage = HCLineEdit(
                self.app,
                self.instrument,
                f"CH{channel}_V_SET",
                "Set Voltage",
            )
            self.set_voltage_layout = HCGridLayout([self.set_voltage])
            self.addLayout(self.set_voltage_layout)

        # OPTIONAL: Channel current setter
        if set_current_option:
            self.set_current = HCLineEdit(
                self.app,
                self.instrument,
                f"CH{channel}_I_SET",
                "Set Current",
            )
            self.set_current_layout = HCGridLayout([self.set_current])
            self.addLayout(self.set_current_layout)

        self.addStretch(1)


class KeysightPowerSupply(ValidatedControl, QGroupBox):
    """Control program for a Keysight Power Supply.

    With the default ``persona`` "3631A" the power supply turns all channels on
    or off together, so there is one button. With any other value each channel has
    its own button. The power supply has to be in the same mode, see below. An
    error is logged if there is one button, but the supply is in another mode, since
    the button then only switches channel 1.

    The control does not change any setting when it is created. To set voltages,
    limits, or the mode of the power supply each time it comes online, use
    :meth:`~hardware_control.base.App.on_online`:

    .. code-block:: python

        def setup():
            app.call_instrument_command("supply", "ALLOW_NEG_OUTPUT")
            app.set_instrument_parameter("supply", "CH2_V_PROT", 6)


        app.on_online("supply", setup)

    See Also
    --------
    hardware_control.instruments.keysight.Keysight_36300
    """

    # Required instrument parameters (validated automatically in __init__)
    _required_parameters = [
        "CH1_ENABLE",
        "CH1_V_SET",
        "CH2_ENABLE",
        "CH2_V_SET",
        "CH2_I_SET",
        "CH3_ENABLE",
        "CH3_V_SET",
        "CH3_I_SET",
    ]
    _required_read_only = [
        "CH1_V_OUT",
        "CH1_I_OUT",
        "CH2_V_OUT",
        "CH2_I_OUT",
        "CH3_V_OUT",
        "CH3_I_OUT",
    ]

    def __init__(
        self,
        app,
        instrument_name: str,
        channels: list,
        channel_colors: list,
        set_voltage_channels: list | None = None,
        set_current_channels: list | None = None,
        widget_name: str = "Keysight Power Supply",
        persona: str = "3631A",
    ):
        # Validation happens automatically in super().__init__
        super().__init__(app, instrument_name, widget_name)
        self.app = app
        self.instrument = instrument_name
        self.channels = channels
        self.channel_colors = channel_colors
        self.set_voltage_channels = (
            set_voltage_channels if set_voltage_channels is not None else []
        )
        self.set_current_channels = (
            set_current_channels if set_current_channels is not None else []
        )

        # Create a channel widgets for all channels
        self.channel_widgets = []
        for idx, channel in enumerate(channels):
            self.channel_widgets.append(
                ChannelDisplay(
                    self.app,
                    self.instrument,
                    channel,
                    self.channel_colors[idx],
                    set_voltage_option=channel in self.set_voltage_channels,
                    set_current_option=channel in self.set_current_channels,
                    persona=persona,
                )
            )

        # Create "Enable All" and "Disable All" buttons
        if persona != "3631A":
            self.all_enable_but = QPushButton("Enable All")
            self.all_enable_but.clicked.connect(self.enable_all)
            self.all_disable_but = QPushButton("Disable All")
            self.all_disable_but.clicked.connect(self.disable_all)
        else:
            self.all_enable_but = HCOnOffButton(
                self.app,
                self.instrument,
                "CH1_ENABLE",  # one channel will enable/disable all channels in this mode
                label="",
                show_icon=True,
            )

        self.hbox = QVBoxLayout()

        # Add "Enable All" and "Disable All" buttons to the control program
        self.hbox.addWidget(self.all_enable_but)
        if persona != "3631A":
            self.hbox.addWidget(self.all_disable_but)

        # Add channel widgets to the control program
        self.channeldisplay = QGridLayout()
        for i, cw in enumerate(self.channel_widgets):
            self.channeldisplay.addLayout(cw, 1, i)
        self.hbox.addLayout(self.channeldisplay)

        self.setLayout(self.hbox)

        self.default_update_readout()
        if persona == "3631A" and app.is_parameter(instrument_name, "PERSONA"):
            app.on_change(instrument_name, "PERSONA", self.check_persona)

    def check_persona(self, persona):
        """Log an error if the button for all channels only switches channel 1."""
        if persona and "3631A" not in persona:
            logger.error(
                f"{self.instrument} is in the mode {persona}, so the button of the"
                " control only switches channel 1. Call the command"
                " ALLOW_NEG_OUTPUT when the supply comes online, or create the"
                f' control with persona="{persona}"'
            )

    def enable_all(self):
        """Enable all channels."""
        for channel in self.channels:
            self.app.set_instrument_parameter(
                self.instrument, f"CH{channel}_ENABLE", True
            )

    def disable_all(self):
        """Disable all channels."""
        for channel in self.channels:
            self.app.set_instrument_parameter(
                self.instrument, f"CH{channel}_ENABLE", False
            )

    def default_update_readout(self):
        """Register values for automatic updates."""
        for channel, widget in zip(self.channels, self.channel_widgets, strict=True):
            tmp = [f"CH{channel}_ENABLE", f"CH{channel}_I_OUT", f"CH{channel}_V_OUT"]
            if widget.set_voltage_option:
                tmp.append(f"CH{channel}_V_SET")
            if widget.set_current_option:
                tmp.append(f"CH{channel}_I_SET")

            for parameter in tmp:
                self.app.add_auto_update_instrument_parameter(
                    self.instrument, parameter
                )
