"""
.. image:: /images/controls/MultiPowerSupply.png
   :width: 800
   :class: hc-shot
"""

import logging

from collections.abc import Callable

from PyQt6 import QtCore
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpacerItem,
    QWidget,
)

from ...base.gui_control import ValidatedControl
from ...base.hooks import format_float
from ..widgets import HCLabel, HCLineEdit, HCOnOffButton
from ..widgets.hc_widgets import icon_filename
from ..widgets.widget_state import format_value

logger = logging.getLogger(__name__)

LABEL_MIN_WIDTH = 15
DISP_DECIMAL_PLACES = 1

#: Ramping is shown by an arrow next to the voltage reading, not by an icon.
RAMP_ARROWS = {"RAMPING_UP": "\u2191", "RAMPING_DOWN": "\u2193"}
#: A reading at this part of its max, or above, is shown in red.
AT_THE_MAX = 0.995
RED = "color: red;"
ICON_SIZE = 18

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

    Each channel is a small box with the name as its title: the on/off button,
    the settings, the readings and their max values, the power, and the
    statuses that are on.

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
        list is given the channels are named according to their numbers. A
        channel whose name is None or empty is not shown.
    show_VI_limits : bool
        Option to show the maximum allowed voltage and current for each channel.
        Settings above these limits are refused in any case.
    show_status_panel : bool
        Option to show the statuses of the channels, e.g. ramping or tripped;
        this option only works with Caen power supply units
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
        if channel_names is None:
            channel_names = [f"Channel {channel}" for channel in channels]
        # only the channels with a name
        named = [(c, name) for c, name in zip(channels, channel_names) if name]
        self.channels = [channel for channel, _ in named]
        self.channel_names = [name for _, name in named]
        self.show_VI_limits = show_VI_limits
        self.show_status_panel = show_status_panel
        self.enable_power_buttons = enable_power_buttons
        # Default number of columns is number of channels
        if num_columns == -1:
            num_columns = max(len(self.channels), 1)

        # Create a widget for each channel and push them into a row
        self.channel_widgets = []
        self.channel_box = QWidget()
        self.channel_box_layout = QGridLayout()
        self.channel_box_layout.setContentsMargins(0, 0, 0, 0)
        for idx, (channel, name) in enumerate(named):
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
                channel_widget, idx // num_columns, idx % num_columns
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

        self.setLayout(self.master_layout)

        # Register parameters for automatic updates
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
        """Register the parameters of the channels for automatic updates.

        The max values are always read, since settings above them are refused.
        """
        for cw in self.channel_widgets:
            names = ["ENABLE", "I_SET", "V_SET", "V_OUT", "I_OUT", "V_MAX", "I_MAX"]
            if self.show_status_panel:
                names.extend(status_labels)
            for name in names:
                param = f"CH{cw.channel}_{name}"
                # not all power supplies have, for example, limits
                if self.app.is_parameter(self.instrument, param):
                    self.app.add_auto_update_instrument_parameter(
                        self.instrument, param
                    )

    def set_maxI(self, channel: int, maxI: float):
        """Set an internal limit for the current from channel 'X'."""
        self.app.set_instrument_parameter(self.instrument, f"CH{channel}_I_MAX", maxI)

    def set_maxV(self, channel: int, maxV: float):
        """Set an internal limit for the voltage from channel 'X'."""
        self.app.set_instrument_parameter(
            self.instrument, f"CH{channel}_V_MAX", str(maxV)
        )


def _is_on(value) -> bool:
    return value in (True, 1, "1", "True")


def _number(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _small(widget: QWidget) -> QWidget:
    """Gray and a bit smaller: for what one rarely needs."""
    font = widget.font()
    font.setPointSizeF(font.pointSizeF() * 0.85)
    widget.setFont(font)
    widget.setStyleSheet("color: palette(placeholder-text);")
    return widget


class SettingEdit(HCLineEdit):
    """A setting that refuses values above a max, and is red while it is above.

    A refused value stays in the field, until it is changed or Esc shows the
    setting of the instrument again.
    """

    def __init__(
        self,
        app,
        instrument: str,
        parameter: str,
        label: str,
        get_max: Callable[[], float | None],
    ) -> None:
        self.get_max = get_max
        super().__init__(app, instrument, parameter, label)
        self.textChanged.connect(self.check)

    def above_max(self) -> bool:
        """Whether the text is a number whose magnitude is above the max."""
        limit, value = self.get_max(), _number(self.text())
        return None not in (limit, value) and abs(value) > abs(limit)

    def check(self) -> None:
        """Show whether the text is above the max."""
        if self.above_max():
            self.setStyleSheet(RED)
            self.setToolTip(
                f"Above the max of {abs(self.get_max()):g}, so it is not sent;"
                " Esc shows the setting again"
            )
        else:
            self.setStyleSheet("")
            self.setToolTip("")

    def keyPressEvent(self, event) -> None:  # noqa: N802
        """Esc forgets what was typed and shows the setting of the instrument."""
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self.setModified(False)
            value = self.app.get_instrument_parameter(self.instrument, self.parameter)
            if value is not None:
                self.setText(str(value))
            return
        super().keyPressEvent(event)

    def value_change(self) -> None:
        """Send the value, unless it is above the max."""
        if self.isModified() and self.above_max():
            # stays an edit, so that the value read back does not replace it
            self.check()
            return
        super().value_change()


class StatusIcons(QWidget):
    """Room for a few status icons: only the statuses that are on are shown.

    With more statuses than slots, the last slot shows how many more there are.
    The tooltip lists all statuses that are on.
    """

    def __init__(
        self,
        app,
        instrument: str,
        channel: int,
        statuses: list[str],
        slots: int = 3,
    ) -> None:
        super().__init__()
        self.app = app
        self.instrument = instrument
        self.channel = channel
        self.statuses = statuses
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.slots = []
        for _ in range(slots):
            label = QLabel()
            label.setFixedSize(ICON_SIZE, ICON_SIZE)
            label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(label)
            self.slots.append(label)
        for status in statuses:
            parameter = f"CH{channel}_{status}"
            if app.is_parameter(instrument, parameter):
                self.app.add_widget(instrument, parameter, self)
        self.hc_update()

    def active(self) -> list[str]:
        """The statuses that are on."""
        return [
            status
            for status in self.statuses
            if _is_on(
                self.app.get_instrument_parameter(
                    self.instrument, f"CH{self.channel}_{status}"
                )
            )
        ]

    def hc_update(self) -> None:
        """Show the statuses that are on."""
        names = self.active()
        shown = names
        if len(names) > len(self.slots):
            shown = names[: len(self.slots) - 1]
        for index, label in enumerate(self.slots):
            label.clear()
            if index < len(shown):
                icon = icon_filename(status_labels[shown[index]][1])
                label.setPixmap(QPixmap(icon).scaled(ICON_SIZE, ICON_SIZE))
            elif index == len(shown) and len(names) > len(shown):
                label.setText(f"+{len(names) - len(shown)}")
        self.setToolTip("\n".join(status_labels[name][0] for name in names))


class RampArrow(QLabel):
    """A green arrow up or down while the voltage ramps, empty otherwise.

    It keeps its width, so that the reading next to it does not move.
    """

    def __init__(self, app, instrument: str, channel: int) -> None:
        super().__init__()
        self.app = app
        self.instrument = instrument
        self.channel = channel
        font = self.font()
        font.setBold(True)
        font.setPointSizeF(font.pointSizeF() * 1.3)
        self.setFont(font)
        # a green that can be read on light and on dark backgrounds
        self.setStyleSheet("color: #22a83a; background: transparent;")
        width = self.fontMetrics().horizontalAdvance(RAMP_ARROWS["RAMPING_UP"])
        self.setFixedWidth(width + 4)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        for status in RAMP_ARROWS:
            parameter = f"CH{channel}_{status}"
            if app.is_parameter(instrument, parameter):
                self.app.add_widget(instrument, parameter, self)
        self.hc_update()

    def hc_update(self) -> None:
        """Show the arrow of the ramp, if there is one."""
        for status, arrow in RAMP_ARROWS.items():
            value = self.app.get_instrument_parameter(
                self.instrument, f"CH{self.channel}_{status}"
            )
            if _is_on(value):
                self.setText(arrow)
                self.setToolTip(status_labels[status][0])
                return
        self.clear()
        self.setToolTip("")


class PowerSupplyChannel(QGroupBox):
    """A compact box for one channel of a power supply, with its name as title.

    The first column has the on/off button, below it the power, and below that
    the statuses that are on. The rows: the settings, the readings, and the max
    values. A
    reading at its max is red, and so is a setting above it, which is then not
    sent. While the voltage ramps, an arrow is shown next to its reading.
    """

    def __init__(
        self,
        app,
        instrument_name: str,
        channel: int,
        name: str,
        show_VI_limits: bool = False,
        show_status_panel: bool = False,
        power_button: str = "none",
    ) -> None:
        super().__init__(name)

        self.app = app
        self.instrument = instrument_name
        self.channel = channel
        self.parameter = f"CH{channel}_V_OUT"  # for the messages of the App
        self.show_VI_limits = show_VI_limits

        if power_button not in ["none", "individual", "both"]:
            logger.error(
                f"{self.instrument}: Received the following invalid value for"
                f" MultiPowerSupply power_button attribute: {power_button}."
            )
        prefix = f"CH{channel}_"

        self.enabled_but = None
        if power_button in ["individual", "both"]:
            self.enabled_but = HCOnOffButton(
                app,
                instrument_name,
                prefix + "ENABLE",
                show_icon=True,
            )
            self.enabled_but.setToolTip(f"Turn {name} on or off")

        self.Voltage = SettingEdit(
            app, instrument_name, prefix + "V_SET", "V", lambda: self._value("V_MAX")
        )
        self.Current = SettingEdit(
            app, instrument_name, prefix + "I_SET", "A", lambda: self._value("I_MAX")
        )
        self.app.add_hook(
            instrument_name, prefix + "I_SET", "post_read_hooks", format_float(".3e")
        )
        self.Voltage_out = HCLabel(
            app, instrument_name, prefix + "V_OUT", label="V Out", unit="V"
        )
        self.Current_out = HCLabel(
            app, instrument_name, prefix + "I_OUT", label="I Out", unit="A"
        )
        self.Power_out_value = QLabel("----")
        self.Power_out_value.setMinimumWidth(
            self.Power_out_value.fontMetrics().horizontalAdvance("888.8 mW")
        )

        self.status_icons = None
        self.ramp_arrow = None
        if show_status_panel:
            statuses = [s for s in status_labels if s not in RAMP_ARROWS]
            self.status_icons = StatusIcons(app, instrument_name, channel, statuses)
            self.ramp_arrow = RampArrow(app, instrument_name, channel)

        right = (
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        grid = QGridLayout(self)
        grid.setContentsMargins(6, 2, 6, 4)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(1)
        self.readout_grid = grid

        if self.enabled_but is not None:
            grid.addWidget(self.enabled_but, 0, 0)
        center = QtCore.Qt.AlignmentFlag.AlignCenter
        grid.addWidget(self.Power_out_value, 1, 0, center)
        if self.status_icons is not None:
            grid.addWidget(self.status_icons, 2, 0, center)

        grid.addWidget(QLabel("set"), 0, 1)
        for column, (edit, unit) in enumerate(
            [(self.Voltage, "V"), (self.Current, "A")]
        ):
            edit.setAlignment(right)
            edit.setMaximumWidth(80)
            grid.addWidget(edit, 0, 2 + 2 * column)
            grid.addWidget(QLabel(unit), 0, 3 + 2 * column)
        self.Power_out_value.setAlignment(center)

        grid.addWidget(QLabel("out"), 1, 1)
        voltage = QHBoxLayout()
        voltage.setSpacing(0)
        if self.ramp_arrow is not None:
            voltage.addWidget(self.ramp_arrow)
        voltage.addWidget(self.Voltage_out, 1)
        grid.addLayout(voltage, 1, 2, 1, 2)
        grid.addWidget(self.Current_out, 1, 4, 1, 2)

        readings = [self.Voltage_out, self.Current_out]
        if self.show_VI_limits:
            self.Voltage_max = HCLabel(
                app, instrument_name, prefix + "V_MAX", label="V Max", unit="V"
            )
            self.Current_max = HCLabel(
                app, instrument_name, prefix + "I_MAX", label="I Max", unit="A"
            )
            grid.addWidget(_small(QLabel("max")), 2, 1)
            grid.addWidget(_small(self.Voltage_max), 2, 2, 1, 2)
            grid.addWidget(_small(self.Current_max), 2, 4, 1, 2)
            readings += [self.Voltage_max, self.Current_max]
        for reading in readings:
            reading.setAlignment(right)
            reading.setMinimumWidth(70)

        # after the readings, so that they show the new values first
        for name in ["V_OUT", "I_OUT", "V_MAX", "I_MAX"]:
            if app.is_parameter(instrument_name, prefix + name):
                app.add_widget(instrument_name, prefix + name, self)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

    def _value(self, name: str) -> float | None:
        """The value of a parameter of the channel, None if it has none."""
        parameter = f"CH{self.channel}_{name}"
        if not self.app.is_parameter(self.instrument, parameter):
            return None
        return _number(self.app.get_instrument_parameter(self.instrument, parameter))

    def hc_update(self) -> None:
        """Show the power, the readings at their max, and settings above it."""
        v_out, i_out = self._value("V_OUT"), self._value("I_OUT")
        if None not in (v_out, i_out):
            self.Power_out_value.setText(format_value(v_out * i_out, "W", True))
        for reading, value, limit in [
            (self.Voltage_out, v_out, self._value("V_MAX")),
            (self.Current_out, i_out, self._value("I_MAX")),
        ]:
            at_max = (
                None not in (value, limit)
                and limit != 0
                and abs(value) >= AT_THE_MAX * abs(limit)
            )
            reading.setStyleSheet(RED if at_max else "")
        self.Voltage.check()
        self.Current.check()
