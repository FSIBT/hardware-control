#!/usr/bin/env python3
"""Set up an instrument each time it comes online, and react to a lost connection.

The power supply in this example is simulated, so that you can try this without any
hardware: remove the check mark of "Plugged in" and set it again.

Usage:
  online_hook.py [--dummy] [--debug] [--console] [--info]

Options:
  --dummy    no difference here, since the instrument is always simulated
  --debug    allow debug print statements
  --info     allow info print statements
  --console  Print logger output to console
"""

import logging
import sys
from datetime import datetime

from docopt import docopt

from PyQt6.QtWidgets import (
    QCheckBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

import hardware_control as hc

commands = docopt(__doc__)

logger = logging.getLogger(__name__)
hc.setup_logging_docopt(logger, commands)


class SimulatedSupply(hc.Instrument):
    """A power supply that forgets its settings when it is unplugged."""

    def __init__(self, name):
        super().__init__(name)
        self.plugged_in = True
        self.voltage = 0.0
        self.add_parameter(
            "V_SET",
            read_command=lambda: self.voltage,
            set_command=self.set_voltage,
            type=float,
            unit="V",
            minimum=0,
            maximum=60,
        )

    def set_voltage(self, value):
        self.voltage = value

    def establish_connection(self):
        return self.plugged_in

    def check_connection(self):
        if not self.plugged_in:
            self.voltage = 0.0
        return self.plugged_in


class Demo(hc.HCMainWindow):
    def __init__(self):
        super().__init__(dummy=False)

        self.setWindowTitle("Instrument Comes Online")

        self.supply = SimulatedSupply("supply")
        self.app.add_instrument(self.supply)

        # "Supply voltage" is used by all widgets, plots, and files
        self.app.set_name("supply", "V_SET", "Supply voltage")

        plugged_in = QCheckBox("Plugged in (the App notices a change after up to 5 s)")
        plugged_in.setChecked(True)
        plugged_in.toggled.connect(self.plug_in)

        self.event_log = QPlainTextEdit()
        self.event_log.setReadOnly(True)

        # without a label of their own, widgets use the name of the parameter
        widgets = [
            hc.gui.HCLabel(self.app, "supply", "ONLINE", "Online"),
            hc.gui.HCDoubleSpinBox(self.app, "supply", "V_SET"),
        ]

        layout = QVBoxLayout()
        layout.addWidget(plugged_in)
        layout.addLayout(hc.gui.widgets.hc_widgets.HCGridLayout(widgets))
        layout.addWidget(self.event_log)
        main_widget = QWidget()
        main_widget.setLayout(layout)
        self.setCentralWidget(main_widget)

        # these functions are called each time
        self.app.on_online("supply", self.set_up_supply)
        self.app.on_offline("supply", lambda: self.log("offline"))
        # and this one for each new voltage
        self.app.on_change("supply", "V_SET", lambda v: self.log(f"voltage is {v} V"))

        self.show()

    def plug_in(self, state):
        self.supply.plugged_in = state

    def set_up_supply(self):
        """Send the settings that the supply forgot."""
        self.log("online, setting the voltage to 5 V")
        self.app.set_instrument_parameter("supply", "V_SET", 5)

    def log(self, text):
        self.event_log.appendPlainText(f"{datetime.now():%H:%M:%S}  {text}")


main_window = Demo()
sys.exit(main_window.app.exec_())
