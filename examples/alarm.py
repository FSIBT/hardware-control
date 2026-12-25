#!/usr/bin/env python3
"""Create custom alarms and play a sound.
Based on hooks.py example. The sound files are in the public domain taken from https://soundbible.com



Usage:
  alarm.py [--dummy] [--debug] [--console] [--info]

Options:
  --dummy    use dummy connection for instruments that return semi-random data
             so that one run the program away from the test stand
  --debug    allow debug print statements
  --info     allow info print statements
  --console  Print logger output to console
"""

import logging
import sys
from pathlib import Path

from docopt import docopt

from PyQt6.QtWidgets import QGridLayout, QVBoxLayout, QWidget, QHBoxLayout

import hardware_control as hc

commands = docopt(__doc__)
dummy = commands["--dummy"]

logger = logging.getLogger(__name__)
hc.setup_logging_docopt(logger, commands)


class Demo(hc.HCMainWindow):
    def __init__(self, dummy):
        super().__init__(dummy=dummy)

        self.setWindowTitle("Alarm Demo")

        instr1 = hc.instruments.Alicat_M_Series("alicat1", "192.168.0.15")
        instr2 = hc.instruments.Alicat_M_Series("alicat2", "192.168.0.16")

        # one could add hooks also directly at the instrument driver
        # here by using for example: instr1.add_post_hook or
        # instr1.add_pre_hook however, these don't get triggered in
        # "dummy" mode and therefore are not that useful here since
        # examples are probably mostly run directly in dummy mode

        # add both instruments ot the app
        self.app.add_instrument(instr1)
        self.app.add_instrument(instr2)

        self.instr_ctrl1 = hc.gui.FlowController(
            self.app, "alicat1", "Flow Controller A"
        )
        self.instr_ctrl2 = hc.gui.FlowController(
            self.app, "alicat2", "Flow Controller B"
        )

        # A hook changes a value before the App uses it. This one scales the
        # RATE of alicat1 by a factor of 100
        self.app.add_hook("alicat1", "RATE", "post_read_hooks", lambda x: 100 * x)

        # To react to a new value without changing it, use on_change. Here we
        # enable the RATE input of alicat1 only if the PRESSURE of alicat2 is low
        def pressure_changed(pressure):
            is_low = pressure is not None and pressure <= 5
            self.instr_ctrl1.rate.setEnabled(is_low)

        self.app.on_change("alicat2", "PRESSURE", pressure_changed)

        # instead of using custom functions, there are also some
        # pre-defined hooks available in hc.hooks

        # now we define 2 alarms that will play a sound
        sounds = Path(__file__).parent
        self.app.alarm_manager.add_alarm(
            hc.Alarm(
                "alicat1",
                "RATE",
                "rate alarm 1",
                ">",
                800,
                0,
                action=sounds / "alarm_clock.wav",
            )
        )
        self.app.alarm_manager.add_alarm(
            hc.Alarm(
                "alicat2",
                "RATE",
                "rate alarm 2",
                ">",
                8,
                0,
                action=sounds / "siren.wav",
            )
        )

        # create QT elements to show both GUIs in the main window
        self.main_widget = QWidget()

        self.container = QVBoxLayout()
        self.container_inst = QHBoxLayout()
        self.container_inst.addWidget(self.instr_ctrl1)
        self.container_inst.addWidget(self.instr_ctrl2)

        self.container.addLayout(self.container_inst)
        self.container.addWidget(hc.gui.widgets.AlarmPanel(self.app))

        self.main_widget.setLayout(self.container)
        self.setCentralWidget(self.main_widget)
        self.show()


main_window = Demo(dummy=dummy)
sys.exit(main_window.app.exec_())
