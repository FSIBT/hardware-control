#!/usr/bin/env python3
"""Keysight Power Supply demo

Usage:
  KeysightPowerSupply_demo.py [--conn_addr=CONN_ADD] [--dummy] [--debug] [--console] [--info]

Options:
  --conn_addr=CONN_ADD  Connection address of physical instrument [default: None].
                        Required if not in dummy mode.
  --dummy               Use dummy connection for instruments that return semi-random data
                        so that one can run the program away from the test stand.
  --debug               Allow debug print statements.
  --info                Allow info print statements.
  --console             Print logger output to console.
"""

import logging
import sys

from docopt import docopt

from PyQt6.QtWidgets import QWidget, QGridLayout
from PyQt6.QtGui import QDoubleValidator

import hardware_control as hc

commands = docopt(__doc__)
dummy = commands["--dummy"]
conn_addr = commands["--conn_addr"]

logger = logging.getLogger(__name__)
hc.setup_logging_docopt(logger, commands)


class Demo(hc.HCMainWindow):
    def __init__(self, dummy):
        super().__init__(dummy=dummy)

        self.setWindowTitle("KeysightPowerSupply Demo")

        # This is the main widget, actual device widgets are added to it
        self.main_widget = QWidget(self)

        # Create an Keysight_36300 instrument backend and add it to the app
        self.app.add_instrument(
            hc.instruments.Keysight_36300("Keysight_36300", conn_addr)
        )

        # Set up the power supply each time it comes online
        self.app.on_online("Keysight_36300", self.setup_supply)

        # Create a keysight powersupply control with channels 1, 2, and 3
        # with color gold, green, and blue, and the option to set voltage
        # and current for each channel
        self.keysight_ctrl = hc.gui.KeysightPowerSupply(
            self.app,
            "Keysight_36300",
            [1, 2, 3],
            ["gold", "green", "blue"],
            set_voltage_channels=[1, 2, 3],
            set_current_channels=[1, 2, 3],
        )
        # Validator for current on channel 1
        self.keysight_ctrl.channel_widgets[0].set_current.setValidator(
            QDoubleValidator(0, 10.0, 3)
        )

        # Add the control to the main widget
        self.grid = QGridLayout()
        self.grid.addWidget(self.keysight_ctrl, 1, 1)
        self.main_widget.setLayout(self.grid)

        self.setCentralWidget(self.main_widget)
        self.show()

    def setup_supply(self):
        """Set the mode, the protection, and the start values."""
        name = "Keysight_36300"
        # Channel 3 is negative and all channels are switched together
        self.app.call_instrument_command(name, "ALLOW_NEG_OUTPUT")
        # An output switches off if its voltage is above this
        self.app.set_instrument_parameter(name, "CH2_V_PROT", 6)
        self.app.set_instrument_parameter(name, "CH3_V_PROT", -6)
        self.app.set_instrument_parameter(name, "CH1_V_SET", 5)
        self.app.set_instrument_parameter(name, "CH2_V_SET", 5)
        self.app.set_instrument_parameter(name, "CH2_I_SET", 0.5)
        self.app.set_instrument_parameter(name, "CH3_V_SET", -5)
        self.app.set_instrument_parameter(name, "CH3_I_SET", 0.5)


if __name__ == "__main__":
    main_window = Demo(dummy=dummy)
    sys.exit(main_window.app.exec_())
