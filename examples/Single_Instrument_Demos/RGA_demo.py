"""Residual gas analyzer demo

Usage:
  RGA_demo.py [--conn_addr=CONN_ADD] [--dummy] [--debug] [--console] [--info]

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

from PyQt6.QtWidgets import QWidget, QGridLayout
from docopt import docopt

import hardware_control as hc

commands = docopt(__doc__)
dummy = commands["--dummy"]
conn_addr = commands["--conn_addr"]

logger = logging.getLogger(__name__)
hc.setup_logging_docopt(logger, commands)


class RGA_CIS(hc.HCMainWindow):
    def __init__(self, dummy):
        super().__init__(dummy=dummy)

        # set title of window
        self.setWindowTitle("Residual Gas Analyzer")

        # This is the main widget, actual device widgets are added to it
        self.main_widget = QWidget(self)

        # Create an SRS_CIS200 instrument backend and add it to the app
        self.app.add_instrument(hc.instruments.SRS_CIS200("CIS200", conn_addr))

        # Create an RGA GUI control that connects to the instrument backend
        self.rga_wdgt = hc.gui.RGA(self.app, "CIS200")

        # Add control to the main Widget
        self.grid = QGridLayout()
        self.grid.addWidget(self.rga_wdgt, 1, 0)
        self.main_widget.setLayout(self.grid)

        self.setCentralWidget(self.main_widget)
        self.show()


if __name__ == "__main__":
    main_window = RGA_CIS(dummy=dummy)
    sys.exit(main_window.app.exec_())
