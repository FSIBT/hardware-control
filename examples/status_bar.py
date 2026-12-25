#!/usr/bin/env python3
"""Show in the status bar how the program and its instruments are doing.

Click on the buttons in the status bar for more. The power supplies in this example
are simulated: raise the voltage of the first one above 8 V for an alarm, or unplug the
second one.

Usage:
  status_bar.py [--dummy] [--debug] [--console] [--info]

Options:
  --dummy    no difference here, since the instruments are always simulated
  --debug    allow debug print statements
  --info     allow info print statements
  --console  Print logger output to console
"""

import logging
import random
import sys

from docopt import docopt
from PyQt6.QtWidgets import QCheckBox, QVBoxLayout, QWidget

import hardware_control as hc
from hardware_control.base.alarm import Alarm
from hardware_control.gui.widgets import (
    AlarmButton,
    HCDoubleSpinBox,
    HCGridLayout,
    HCLabel,
    HealthButton,
    InstrumentsButton,
    PlotTool,
    SavingButton,
    StatusButton,
    StatusValue,
)

commands = docopt(__doc__)

logger = logging.getLogger(__name__)
hc.setup_logging_docopt(logger, commands)


class SimulatedSupply(hc.Instrument):
    def __init__(self, name):
        super().__init__(name)
        self.plugged_in = True
        self.voltage = 5.0
        self.add_parameter(
            "V_SET",
            read_command=lambda: self.voltage,
            set_command=self.set_voltage,
            type=float,
            unit="V",
            minimum=0,
            maximum=10,
        )
        self.add_parameter(
            "V_OUT",
            read_command=lambda: self.voltage + random.gauss(0, 0.02),
            type=float,
            unit="V",
        )

    def set_voltage(self, value):
        self.voltage = value

    def establish_connection(self):
        return self.plugged_in

    def check_connection(self):
        return self.plugged_in


class Demo(hc.HCMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Status Bar")

        self.heater = SimulatedSupply("heater")
        self.magnet = SimulatedSupply("magnet")
        for supply in (self.heater, self.magnet):
            self.app.add_instrument(supply)
        self.app.set_name("heater", "V_SET", "Heater setpoint")
        self.app.set_name("heater", "V_OUT", "Heater voltage")
        self.app.set_name("magnet", "V_OUT", "Magnet voltage")

        self.app.alarm_manager.add_alarm(Alarm("heater", "V_OUT", threshold=8))

        data = hc.Dataset("voltages", self.app)
        self.app.add_dataset(data)
        data.track_instrument("heater", "V_OUT")
        data.track_instrument("magnet", "V_OUT")
        data.start_updates(1)

        plugged_in = QCheckBox(
            "Magnet supply is plugged in (the App notices a change after up to 5 s)"
        )
        plugged_in.setChecked(True)

        layout = QVBoxLayout()
        layout.addLayout(
            HCGridLayout(
                [
                    HCDoubleSpinBox(self.app, "heater", "V_SET"),
                    HCLabel(self.app, "heater", "V_OUT"),
                    HCLabel(self.app, "magnet", "V_OUT"),
                ]
            )
        )
        layout.addWidget(plugged_in)
        layout.addWidget(PlotTool(self.app, "voltages"))
        main_widget = QWidget()
        main_widget.setLayout(layout)
        self.setCentralWidget(main_widget)

        # the ones that exist
        self.add_to_status_bar(StatusValue(self.app, "heater", "V_OUT"))
        self.add_to_status_bar(AlarmButton(self.app))
        self.add_to_status_bar(InstrumentsButton(self.app))
        self.add_to_status_bar(SavingButton(self.app))
        self.add_to_status_bar(HealthButton(self.app))

        # and one of our own
        self.plug = StatusButton("Magnet")
        self.add_to_status_bar(self.plug)
        plugged_in.toggled.connect(self.plug_in)
        self.plug_in(True)

        self.resize(1000, 650)
        self.show()

    def plug_in(self, state):
        self.magnet.plugged_in = state
        if state:
            self.plug.set_state("ok", "Plugged in")
        else:
            self.plug.set_state("warning", "Unplugged", "The magnet has no power")


main_window = Demo()
sys.exit(main_window.app.exec_())
