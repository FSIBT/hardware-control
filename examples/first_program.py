from PyQt6.QtWidgets import QVBoxLayout, QWidget

import hardware_control as hc
from hardware_control.gui.widgets import (
    HCDoubleSpinBox,
    HCGridLayout,
    HCLabel,
    PlotTool,
)

# without dummy=True it uses the real instruments
window = hc.HCMainWindow(dummy=True)
app = window.app

app.add_instrument(hc.instruments.Keysight_36300("supply", "192.168.0.3:5025"))
app.add_instrument(hc.instruments.Lakeshore_224("sensor", "192.168.0.4:7777"))
app.set_name("supply", "CH1_V_SET", "Heater voltage")
app.set_name("sensor", "CHA_READ_TEMP", "Sample")

# everything in a dataset is saved to disk
data = hc.Dataset("temperature", app)
data.track_instrument("sensor", "CHA_READ_TEMP")
data.start_updates(1)
app.add_dataset(data)

voltage = HCDoubleSpinBox(app, "supply", "CH1_V_SET")
temperature = HCLabel(app, "sensor", "CHA_READ_TEMP")

page = QWidget()
layout = QVBoxLayout(page)
layout.addLayout(HCGridLayout([voltage, temperature]))
layout.addWidget(PlotTool(app))
window.setCentralWidget(page)
window.show()
app.exec()
