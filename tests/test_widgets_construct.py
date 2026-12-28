"""Every public widget can be created in an App.

qtpy, which Qtconsole uses, adds old names to PyQt6. This can hide errors, so it
must not be loaded here. The controls are created in
test_controls_with_drivers.py.
"""

import os
import subprocess
import sys

PROGRAM = """
import sys

import hardware_control as hc
from hardware_control.base.alarm import Alarm
from hardware_control.gui import widgets
from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtWidgets import QWidget

app = hc.App(dummy=True)
app.zmq_timer.stop()
app.update_instrument_timer.stop()
app._data["psu"] = {"IGNORE": False}
app.register_parameters_and_commands(
    "psu", ["V", "ON", "ONLINE"], ["V", "ON"], ["RESET"]
)
app.add_dataset(hc.Dataset("data", app))
app.data_sets["data"].track_instrument("psu", "V")
app.alarm_manager.add_alarm(Alarm("psu", "V", "HV", ">", 10, duration=3))

V, ON = (app, "psu", "V"), (app, "psu", "ON")
arguments = {
    "StatusTool": (app,),
    "DataWidget": (app,),
    "HealthWidget": (app,),
    "SimulationWidget": (app,),
    "FunctionRunnerTool": ("name", "label", print),
    "PlotTool": (app,),
    "MiniPlotTool": (app,),
    "ScanWidget": (app, "Scan", {"none": print}),
    "AlarmPanel": (app,),
    "LED_Widget": (),
    "AlarmButton": (app,),
    "HealthButton": (app,),
    "InstrumentsButton": (app,),
    "SavingButton": (app,),
    "ScanButton": (widgets.ScanWidget(app, "Scan", {"none": print}),),
    "StatusButton": ("Pump",),
    "StatusValue": V,
    "HCLineEdit": (*V, "V"),
    "HCComboBox": (*V, "V", ["1", "2"]),
    "HCPushButton": (app, "psu", "RESET"),
    "HCOnOffButton": ON,
    "HCOnOffIndicator": ON,
    "HCDoubleSpinBox": (*V, "V"),
    "HCSpinBox": (*V, "V"),
    "HCLabel": (*V, "V"),
    "HCDoubleSpinComboBox": (*V, "V", {"V": 1, "mV": 1000}),
    "ImageWidget": (),
    "HCFixedLabel": (*V, "0.0"),
    "TracePlotter": (app, "psu", "Traces", [1], ["CH1"], ["V"]),
}
skipped = {
    "Qtconsole",  # starts an IPython kernel
    "HCHeader",  # needs an image
}


class WindowsShown(QObject):
    # notes each widget that is shown as a window of its own

    def __init__(self):
        super().__init__()
        self.names = []

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget):
            if obj.isWindow():
                self.names.append(type(obj).__name__)
        return False


created = {}
for name in dir(widgets):
    if name in skipped or name == "qtconsole":  # its module
        continue
    cls = getattr(widgets, name)
    if isinstance(cls, type) and issubclass(cls, (QWidget, widgets.HCDoubleSpinComboBox)):
        print("creating", name, flush=True)
        # on macOS, a window that is shown takes the activation of the program
        shown = WindowsShown()
        app.installEventFilter(shown)
        created[name] = cls(*arguments[name])
        app.removeEventFilter(shown)
        assert shown.names == [], f"{name} showed a window: {shown.names}"
        if isinstance(created[name], QWidget):
            created[name].grab()  # paints it
assert set(created) == set(arguments), set(arguments) ^ set(created)
widgets.HCGridLayout([created["HCLineEdit"], created["HCDoubleSpinComboBox"]])
assert "qtpy" not in sys.modules
print("done")
"""


def test_every_widget():
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "done" in result.stdout
    assert "Traceback" not in result.stderr, result.stderr
