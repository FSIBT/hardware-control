"""
.. image:: /images/controls/MultiPowerSupply.png
   :width: 800
   :class: hc-shot
"""

import logging

from PyQt6 import QtCore
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QPushButton,
    QLabel,
    QWidget,
    QGridLayout,
    QGroupBox,
    QSpacerItem,
    QSizePolicy,
)

from ...base.gui_control import ValidatedControl
from ..widgets import (
    HCLineEdit,
    HCLabel,
    HCOnOffButton,
    HCOnOffIndicator,
)

from ...base.hooks import format_float

logger = logging.getLogger(__name__)

LABEL_MIN_WIDTH = 15
DISP_DECIMAL_PLACES = 1

status_labels = {
    "RAMPING_UP": ["Ramping Up", "ramping-up.svg"],
    "RAMPING_DOWN": ["Ramping Down", "ramping-down.svg"],
    "OVER_CURRENT": ["Over Current", "over-current.svg"],
    "OVER_VOLTAGE": ["Over Voltage", "over-voltage.svg"],
    "UNDER_VOLTAGE": ["Under Voltage", "under-voltage.svg"],
    "MAX_VOLTAGE": ["Max Voltage", "max-voltage.svg"],
    "TRIPPED": ["Tripped", "tripped.svg"],
    "OVER_POWER": ["Over Power", "over-power.svg"],
    "OVER_TEMPERATURE": ["Over Temperature", "over-temperature.svg"],
    "DISABLED": ["Disabled", "disabled.svg"],
    "KILL": ["Kill", "kill.svg"],
    "INTERLOCKED": ["Interlocked", "interlocked.svg"],
    "CALIBRATION_ERROR": ["Calibration Error", "calibration-error.svg"],
}


class MultiPowerSupply(ValidatedControl, QGroupBox):
    """A generic control program for a multi-channel power supply.

    Parameters
    ----------
    app : hardware_control.App
        The main app instance
    instrument_name: str
        The name of the power supply instrument
    channels : list
        A list of channels to be shown in the control program
    widget_name : str
        Name shown on the control program; default is 'Multi_Channel_PSU'
    channel_names : list
        An optional list of strings to be used as the channel names; if no
        list is given the channels are named according to their numbers
    show_VI_limits : bool
        Option to show the maximum allowed voltage and current for each channel
    show_status_panel : bool
        Option to show the status panel; this option only works with Caen
        power supply units
    enable_power_buttons : str
        Power buttons option; 'individual' creates one enable button per
        channel), 'both' creates individual channel enable buttons
        and an enable button for all channels, and 'none' will not create any
    num_columns : int
        Number of columns to place the power supply channel widgets in

    See Also
    --------
    hardware_control.instruments.caen.Caen_RSeries
    hardware_control.instruments.rigol.Rigol_DP832
    hardware_control.instruments.tdkl.TDKL_GenH
    hardware_control.instruments.keysight.Keysight_36300
    """

    # No class-level required parameters - they're dynamically determined from channels

    def __init__(
        self,
        app,
        instrument_name: str,
        channels: list,
        widget_name: str = "Multi_Channel_PSU",
        channel_names: list | None = None,
        show_VI_limits: bool = False,
        show_status_panel: bool = False,
        enable_power_buttons: str = "none",
        num_columns: int = -1,
    ):
        # Validation happens automatically in super().__init__
        super().__init__(app, instrument_name, widget_name)

        self.app = app
        self.instrument = instrument_name
        self.channels = channels
        self.channel_names = channel_names
        self.show_VI_limits = show_VI_limits
        self.show_status_panel = show_status_panel
        self.enable_power_buttons = enable_power_buttons
        # Default number of columns is number of channels
        if num_columns == -1:
            num_columns = len(channels)

        # Create a widget for each channel and push them into a row
        self.channel_widgets = []
        self.channel_box = QGroupBox()
        self.channel_box_layout = QGridLayout()
        for idx, channel in enumerate(self.channels):
            if channel_names is not None:
                name = channel_names[idx]
            else:
                name = f"Channel {channel}"
            channel_widget = PowerSupplyChannel(
                self.app,
                self.instrument,
                channel,
                name,
                self.show_VI_limits,
                self.show_status_panel,
                self.enable_power_buttons,
            )
            self.channel_widgets.append(channel_widget)
            self.channel_box_layout.addWidget(
                self.channel_widgets[-1],
                int(idx / num_columns),
                idx % num_columns,
            )
        self.channel_box.setLayout(self.channel_box_layout)

        self.master_layout = QGridLayout()
        self.master_layout.addWidget(self.channel_box, 0, 0, 1, 3)

        # Potentially add buttons that can enable/disable all channels
        # These buttons are placed below the row of channel widgets
        if self.enable_power_buttons == "both":
            self.all_enable_but = QPushButton("Enable All")
            self.all_enable_but.clicked.connect(self.enable_all)
            self.all_enable_but.setCheckable(False)
            self.all_disable_but = QPushButton("Disable All")
            self.all_disable_but.clicked.connect(self.disable_all)
            self.all_disable_but.setCheckable(False)

            self.all_spacer = QSpacerItem(
                10, 10, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding
            )
            self.master_layout.addItem(self.all_spacer, 1, 0, 1, 1)
            self.master_layout.addWidget(self.all_enable_but, 1, 1)
            self.master_layout.addWidget(self.all_disable_but, 1, 2)

        # All parameters auto-registered through HC widgets

        self.setLayout(self.master_layout)

        # Register parameters for automatic updates and set up power calculation hooks
        self.default_update_readout()

    def enable_all(self):
        """Enable all channels."""
        self._set_all(True)

    def disable_all(self):
        """Disable all channels."""
        self._set_all(False)

    def _set_all(self, value: bool):
        """Enable or disable all channels, a failing one does not stop the others.

        The buttons change once the new state is read back.
        """
        for channel in self.channels:
            try:
                self.app.set_instrument_parameter(
                    self.instrument, f"CH{channel}_ENABLE", value
                )
            except Exception:
                logger.error(
                    f"{self.instrument}: could not set CH{channel}_ENABLE to {value}",
                    exc_info=True,
                )

    def default_update_readout(self):
        """Register parameters for automatic updates and set up power calculation hooks."""
        # Register parameters for each channel
        for cw in self.channel_widgets:
            # Core parameters
            params = [
                f"CH{cw.channel}_ENABLE",
                f"CH{cw.channel}_I_SET",
                f"CH{cw.channel}_V_SET",
                f"CH{cw.channel}_V_OUT",
                f"CH{cw.channel}_I_OUT",
            ]

            # Add VI limit parameters if enabled
            if self.show_VI_limits:
                params.extend(
                    [
                        f"CH{cw.channel}_V_MAX",
                        f"CH{cw.channel}_I_MAX",
                    ]
                )

            # Register all parameters for auto-update
            for param in params:
                # not all power supplies have, for example, limits
                if self.app.is_parameter(self.instrument, param):
                    self.app.add_auto_update_instrument_parameter(
                        self.instrument, param
                    )

            # Add widget hooks to calculate power when V_OUT or I_OUT updates
            # The hook is called after the widget updates, so both values should be available
            def make_power_calculator(channel_widget):
                """Create a power calculation hook for a specific channel."""

                def calculate_power(value):
                    """Calculate and display power from V_OUT and I_OUT."""
                    v_out = self.app.get_instrument_parameter(
                        self.instrument, f"CH{channel_widget.channel}_V_OUT"
                    )
                    i_out = self.app.get_instrument_parameter(
                        self.instrument, f"CH{channel_widget.channel}_I_OUT"
                    )
                    if None not in [v_out, i_out]:
                        power = round(float(v_out) * float(i_out), 3)
                        channel_widget.Power_out_value.setText(f"{power} W")
                    return value  # Pass through the original value

                return calculate_power

            # Add the hook to both V_OUT and I_OUT widgets
            # This ensures power is recalculated whenever either value changes
            cw.Voltage_out.add_widget_hook(make_power_calculator(cw))
            cw.Current_out.add_widget_hook(make_power_calculator(cw))

            # Status parameters
            if self.show_status_panel:
                for bit_name in status_labels:
                    self.app.add_auto_update_instrument_parameter(
                        self.instrument,
                        f"CH{cw.channel}_{bit_name}",
                    )

    def set_maxI(self, channel: int, maxI: float):
        """Set an internal limit for the current from channel 'X'."""
        self.app.set_instrument_parameter(self.instrument, f"CH{channel}_I_MAX", maxI)

    def set_maxV(self, channel: int, maxV: float):
        """Set an internal limit for the voltage from channel 'X'."""
        self.app.set_instrument_parameter(
            self.instrument, f"CH{channel}_V_MAX", str(maxV)
        )


class PowerSupplyChannel(QWidget):
    """A Qt-widget that implements controls for a single channel of a power supply."""

    def __init__(
        self,
        app,
        instrument_name: str,
        channel: int,
        name: str,
        show_VI_limits: bool = False,
        show_status_panel: bool = False,
        power_button: bool = False,
    ) -> None:
        super().__init__()

        self.app = app
        self.instrument = instrument_name
        self.channel = channel

        # Style options
        self.show_VI_limits = show_VI_limits

        self.power_button = False
        if power_button in ["individual", "both"]:
            self.power_button = True
        elif power_button != "none":
            logger.error(
                f"{self.instrument}: Received the following invalid value for MultiPowerSupply power_button attribute: {power_button}."
            )

        # Create readout and update parameters for the channel widget

        self.Voltage_out = HCLabel(
            self.app,
            self.instrument,
            f"CH{self.channel}_V_OUT",
            label="V Out",
            unit="V",
        )
        self.Current_out = HCLabel(
            self.app,
            self.instrument,
            f"CH{self.channel}_I_OUT",
            label="I Out",
            unit="A",
        )

        # Power out is calculated from V_out and I_out. See MultiPowerSupply.update_readout() above.
        self.Power_out_label = QLabel("P Out:")
        self.Power_out_value = QLabel("----")
        self.Power_out_value.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)

        # Potentially set limits on how high to set voltage and current
        if self.show_VI_limits:
            self.Voltage_max = HCLabel(
                self.app,
                self.instrument,
                f"CH{self.channel}_V_MAX",
                label="V Max",
                unit="V",
            )
            self.Current_max = HCLabel(
                self.app,
                self.instrument,
                f"CH{self.channel}_I_MAX",
                label="I Max",
                unit="A",
            )

        self.Voltage = HCLineEdit(
            self.app,
            self.instrument,
            f"CH{self.channel}_V_SET",
            "Voltage (V)",
        )

        self.Current = HCLineEdit(
            self.app,
            self.instrument,
            f"CH{self.channel}_I_SET",
            "Current (A)",
        )
        self.app.add_hook(
            self.instrument,
            f"CH{self.channel}_I_SET",
            "post_read_hooks",
            format_float(".3e"),
        )

        if self.power_button:
            self.enabled_but = HCOnOffButton(
                self.app,
                self.instrument,
                f"CH{self.channel}_ENABLE",
                label=name,
                text_pretext=name,
                show_icon=True,
            )
        else:
            self.enabled_but = QLabel(name)

        # Qt Layout for a readout and update parameters of the channel widget
        self.readout_grid = QGridLayout()

        self.readout_grid.addWidget(self.Voltage.label, 0, 0)
        self.readout_grid.addWidget(self.Voltage, 0, 1)
        self.readout_grid.addWidget(self.Voltage_out.label, 1, 0)
        self.readout_grid.addWidget(self.Voltage_out, 1, 1)

        self.readout_grid.addWidget(self.Current.label, 0, 2)
        self.readout_grid.addWidget(self.Current, 0, 3)
        self.readout_grid.addWidget(self.Current_out.label, 1, 2)
        self.readout_grid.addWidget(self.Current_out, 1, 3)

        if self.show_VI_limits:
            self.readout_grid.addWidget(self.Voltage_max.label, 3, 0)
            self.readout_grid.addWidget(self.Voltage_max, 3, 1)
            self.readout_grid.addWidget(self.Current_max.label, 3, 2)
            self.readout_grid.addWidget(self.Current_max, 3, 3)
            added_row = 1
        else:
            added_row = 0

        self.readout_grid.addWidget(self.Power_out_label, 3 + added_row, 2)
        self.readout_grid.addWidget(self.Power_out_value, 3 + added_row, 3)

        # Combine channel header and readout/update parameters in a master channel layout
        self.channel_layout = QGridLayout()
        self.channel_layout.addWidget(self.enabled_but, 0, 0, 1, 1)
        self.channel_layout.addLayout(self.readout_grid, 0, 1, 2, 5)

        # Potentially add a status panel to the master channel layout
        if show_status_panel:
            self.status_panel = QGroupBox()
            self.status_box = QHBoxLayout()
            for parameter, [status_label, status_icon] in status_labels.items():
                indicator = HCOnOffIndicator(
                    self.app,
                    self.instrument,
                    f"CH{self.channel}_{parameter}",
                    status_label,
                    label_align="right",
                    show_icon=True,
                    icon_checked=status_icon,
                    icon_unchecked="empty.svg",
                    tooltip=status_label,
                )
                indicator.setToolTip(status_label)
                self.status_box.addWidget(indicator)
            self.status_panel.setLayout(self.status_box)

            self.channel_layout.addWidget(self.status_panel, 1, 0, 1, 1)

        self.channel_layout.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignTop
        )
        self.setLayout(self.channel_layout)
