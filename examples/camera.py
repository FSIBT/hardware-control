#!/usr/bin/env python3
"""Show the live picture of a camera and save one every few seconds.

A real camera needs OpenCV: pip install hardware-control[camera]

Usage:
  camera.py [--camera=<address>] [--dummy] [--debug] [--console] [--info]

Options:
  --camera=<address>  number of the camera, or the address of a network camera
                      [default: 0]
  --dummy             use a simulated camera
  --debug             allow debug print statements
  --info              allow info print statements
  --console           Print logger output to console
"""

import logging
import sys

from docopt import docopt
from PyQt6.QtWidgets import QCheckBox, QVBoxLayout, QWidget

import hardware_control as hc

commands = docopt(__doc__)

logger = logging.getLogger(__name__)
hc.setup_logging_docopt(logger, commands)

FOLDER = "pictures"
SECONDS = 10


class CameraDemo(hc.HCMainWindow):
    def __init__(self, address):
        super().__init__(dummy=commands["--dummy"])
        self.setWindowTitle("Camera")

        self.app.add_instrument(hc.instruments.Camera("camera", address))

        self.save_box = QCheckBox(
            f"Save a picture every {SECONDS} s in the folder '{FOLDER}'"
        )
        self.save_box.toggled.connect(self.save_pictures)
        self.saving = None

        layout = QVBoxLayout()
        layout.addWidget(hc.gui.ImageWidget(self.app, "camera"))
        layout.addWidget(self.save_box)
        main_widget = QWidget()
        main_widget.setLayout(layout)
        self.setCentralWidget(main_widget)
        self.resize(800, 700)
        self.show()

    def save_pictures(self, save):
        if save:
            self.saving = self.app.on_data(
                "camera", "IMAGE", hc.save_every(FOLDER, SECONDS), in_thread=True
            )
        else:
            self.saving.stop()


camera = commands["--camera"]
main_window = CameraDemo(int(camera) if camera.isdigit() else camera)
sys.exit(main_window.app.exec())
