# Python 3.15+ imports these when they are first used (PEP 810); older
# versions ignore __lazy_modules__. Star imports are never lazy, so the
# names of the widgets and controls are listed one by one.
__lazy_modules__ = [
    "hardware_control.gui.widgets",
    "hardware_control.gui.controls",
]

import hardware_control.gui.widgets as widgets
from hardware_control.gui.widgets import (
    AlarmPanel,
    DataWidget,
    FunctionRunnerTool,
    HCComboBox,
    HCDoubleSpinBox,
    HCDoubleSpinComboBox,
    HCFixedLabel,
    HCGridLayout,
    HCHeader,
    HCLabel,
    HCLineEdit,
    HCOnOffButton,
    HCOnOffIndicator,
    HCPushButton,
    HCSpinBox,
    LED_Widget,
    MiniPlotTool,
    PlotTool,
    Qtconsole,
    ScanWidget,
    StatusTool,
    TracePlotter,
    alarm_widgets,
    connection_status,
    data_widget,
    function_runner,
    hc_widgets,
    icon_filename,
    load_icon,
    load_pixmap,
    plot,
    qtconsole,
    scan_widget,
    trace_plotter,
)
import hardware_control.gui.controls as controls
from hardware_control.gui.controls import (
    DelayGenerator,
    FlowController,
    FunctionGenerator,
    IOModule,
    KeysightPowerSupply,
    MicrowaveControl,
    MicrowaveController,
    MultiPowerSupply,
    Oscilloscope,
    RGA,
    TempMonitor,
    TempMonitor_Adam,
)
