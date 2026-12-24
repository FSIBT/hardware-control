"""Every public widget can be created in an App, also without pyqtgraph.

pyqtgraph changes PyQt6 when it is imported, which can hide errors, so it is
replaced by an empty module here. The controls are created in
test_controls_with_drivers.py.
"""

import os
import subprocess
import sys

PROGRAM = """
import sys, types
sys.modules["pyqtgraph"] = types.ModuleType("pyqtgraph")

import hardware_control as hc
from hardware_control.base.alarm import Alarm
from hardware_control.gui import widgets
from PyQt6.QtWidgets import QWidget

app = hc.App(dummy=True)
app.zmq_timer.stop()
app.update_instrument_timer.stop()
app._data["psu"] = {}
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
    "FunctionRunnerTool": ("name", "label", print),
    "PlotTool": (app,),
    "MiniPlotTool": (app,),
    "ScanWidget": (app, "Scan", {"none": print}),
    "AlarmPanel": (app,),
    "LED_Widget": (),
    "HCLineEdit": (*V, "V"),
    "HCComboBox": (*V, "V", ["1", "2"]),
    "HCPushButton": (app, "psu", "RESET"),
    "HCOnOffButton": ON,
    "HCOnOffIndicator": ON,
    "HCDoubleSpinBox": (*V, "V"),
    "HCSpinBox": (*V, "V"),
    "HCLabel": (*V, "V"),
    "HCDoubleSpinComboBox": (*V, "V", {"V": 1, "mV": 1000}),
    "HCFixedLabel": (*V, "0.0"),
}
skipped = {
    "TracePlotter",  # needs pyqtgraph
    "Qtconsole",  # starts an IPython kernel
    "HCHeader",  # needs an image
}

created = {}
for name in dir(widgets):
    cls = getattr(widgets, name)
    if isinstance(cls, type) and issubclass(cls, (QWidget, widgets.HCDoubleSpinComboBox)):
        if name not in skipped:
            print("creating", name, flush=True)
            created[name] = cls(*arguments[name])
            if isinstance(created[name], QWidget):
                created[name].grab()  # paints it
assert set(created) == set(arguments), set(arguments) ^ set(created)
widgets.HCGridLayout([created["HCLineEdit"], created["HCDoubleSpinComboBox"]])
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
