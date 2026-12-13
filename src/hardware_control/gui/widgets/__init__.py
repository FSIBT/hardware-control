"""A submodule that contains several Qt widgets."""

# Python 3.15+ imports these when they are first used (PEP 810); older
# versions ignore __lazy_modules__.
__lazy_modules__ = [
    "hardware_control.gui.widgets.connection_status",
    "hardware_control.gui.widgets.data_widget",
    "hardware_control.gui.widgets.function_runner",
    "hardware_control.gui.widgets.plot",
    "hardware_control.gui.widgets.qtconsole",
    "hardware_control.gui.widgets.scan_widget",
    "hardware_control.gui.widgets.trace_plotter",
    "hardware_control.gui.widgets.alarm_widgets",
    "hardware_control.gui.widgets.hc_widgets",
]

from .connection_status import StatusTool
from .data_widget import DataWidget
from .function_runner import FunctionRunnerTool
from .plot import PlotTool, MiniPlotTool
from .qtconsole import Qtconsole
from .scan_widget import ScanWidget
from .trace_plotter import TracePlotter
from .alarm_widgets import AlarmPanel, LED_Widget
from .hc_widgets import (
    load_icon,
    load_pixmap,
    icon_filename,
    HCGridLayout,
    HCLineEdit,
    HCComboBox,
    HCPushButton,
    HCOnOffButton,
    HCOnOffIndicator,
    HCDoubleSpinBox,
    HCSpinBox,
    HCLabel,
    HCHeader,
    HCDoubleSpinComboBox,
    HCFixedLabel,
)
