"""A submodule that contains several Qt widgets."""

import sys

from hardware_control._lazy import lazy_imports

# Python 3.15+ imports these when they are first used (PEP 810). Older versions
# ignore __lazy_modules__ and use lazy_imports, which reads the imports below.
__lazy_modules__ = [
    "hardware_control.gui.widgets.connection_status",
    "hardware_control.gui.widgets.data_widget",
    "hardware_control.gui.widgets.function_runner",
    "hardware_control.gui.widgets.health",
    "hardware_control.gui.widgets.image",
    "hardware_control.gui.widgets.plot",
    "hardware_control.gui.widgets.qtconsole",
    "hardware_control.gui.widgets.scan_widget",
    "hardware_control.gui.widgets.simulation",
    "hardware_control.gui.widgets.status_bar",
    "hardware_control.gui.widgets.trace_plotter",
    "hardware_control.gui.widgets.alarm_widgets",
    "hardware_control.gui.widgets.hc_widgets",
]

if sys.version_info >= (3, 15):
    from .connection_status import StatusTool
    from .data_widget import DataWidget
    from .function_runner import FunctionRunnerTool
    from .health import HealthWidget
    from .image import ImageWidget
    from .plot import PlotTool, MiniPlotTool
    from .qtconsole import Qtconsole
    from .scan_widget import ScanWidget
    from .simulation import SimulationWidget
    from .status_bar import (
        AlarmButton,
        HealthButton,
        InstrumentsButton,
        SavingButton,
        ScanButton,
        StatusButton,
        StatusValue,
    )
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
else:
    __getattr__, __dir__, __all__ = lazy_imports(__name__, __file__)
