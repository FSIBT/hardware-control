import sys

from hardware_control._lazy import lazy_imports

# Python 3.15+ imports these when they are first used (PEP 810). Older versions
# ignore __lazy_modules__ and use lazy_imports, which reads the imports below.
__lazy_modules__ = [
    "hardware_control.gui.widgets",
    "hardware_control.gui.controls",
]

if sys.version_info >= (3, 15):
    import hardware_control.gui.widgets as widgets
    from hardware_control.gui.widgets import (
        AlarmPanel,
        DataWidget,
        FunctionRunnerTool,
        HealthWidget,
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
        ImageWidget,
        LED_Widget,
        MiniPlotTool,
        PlotTool,
        Qtconsole,
        ScanWidget,
        SimulationWidget,
        StatusTool,
        TracePlotter,
        alarm_widgets,
        connection_status,
        data_widget,
        function_runner,
        health,
        hc_widgets,
        image,
        icon_filename,
        load_icon,
        load_pixmap,
        plot,
        qtconsole,
        scan_widget,
        simulation,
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
else:
    __getattr__, __dir__, __all__ = lazy_imports(__name__, __file__)
