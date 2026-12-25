#!/usr/bin/env python3
"""Save every trace of an oscilloscope, and plot them at the same time.

The oscilloscope in this example is simulated. It sends 10 million points each second.
Every trace is saved in the background, and nothing is lost. The plot only shows the
newest one, with the smallest and largest value of each part.

Usage:
  save_traces.py [--dummy] [--debug] [--console] [--info]

Options:
  --dummy    no difference here, since the oscilloscope is always simulated
  --debug    allow debug print statements
  --info     allow info print statements
  --console  Print logger output to console
"""

import logging
import sys

from docopt import docopt
import numpy as np
from PyQt6.QtWidgets import QCheckBox, QLabel, QVBoxLayout, QWidget
import pyqtgraph as pg

import hardware_control as hc

commands = docopt(__doc__)

logger = logging.getLogger(__name__)
hc.setup_logging_docopt(logger, commands)

FOLDER = "traces"
POINTS = 10_000_000


class SimulatedScope(hc.Instrument):
    def __init__(self, name):
        super().__init__(name)
        self.amplitude = 1.0
        self.random = np.random.default_rng()
        self.time = np.linspace(0, 1, POINTS, dtype=np.float32)
        self.noise = self.random.normal(0, 0.05, POINTS).astype(np.float32)
        self.add_parameter(
            "AMPLITUDE",
            read_command=lambda: self.amplitude,
            set_command=self.set_amplitude,
            type=float,
            unit="V",
            minimum=0,
            maximum=5,
        )
        # asked for a new trace every second, while something uses them
        self.add_stream("TRACE", self.read_trace, interval=1)

    def set_amplitude(self, value):
        self.amplitude = value

    def read_trace(self):
        trace = np.sin(20 * self.time + self.random.uniform(0, 6))
        trace *= self.amplitude * np.exp(-3 * self.time)
        trace += self.noise
        # a short spike, which must not get lost in the plot
        trace[self.random.integers(POINTS)] = 2 * self.amplitude
        return trace

    def establish_connection(self):
        return True


def reduce(trace, parts=1000):
    """Return the smallest and largest value of each part."""
    table = trace.reshape(parts, -1)
    return np.column_stack([table.min(axis=1), table.max(axis=1)]).ravel()


class TraceDemo(hc.HCMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Save Traces")

        self.app.add_instrument(SimulatedScope("scope"))

        self.plot = pg.PlotWidget(background="w")
        self.plot.setLabel("bottom", "time", units="s")
        self.plot.setLabel("left", "voltage", units="V")
        self.curve = self.plot.plot(pen="#1f77b4")
        # The full trace is only needed in the other thread. The plot gets the newest one.
        self.app.on_data("scope", "TRACE", self.show_trace)

        self.saving = None
        self.saved = 0
        self.save_box = QCheckBox(
            f"Save all traces in the folder '{FOLDER}' ({4 * POINTS / 1e6:.0f} MB each)"
        )
        self.save_box.toggled.connect(self.save_traces)
        self.label = QLabel("No traces saved")

        layout = QVBoxLayout()
        layout.addWidget(
            hc.gui.HCDoubleSpinBox(self.app, "scope", "AMPLITUDE", "Amplitude")
        )
        layout.addWidget(self.plot)
        layout.addWidget(self.save_box)
        layout.addWidget(self.label)
        main_widget = QWidget()
        main_widget.setLayout(layout)
        self.setCentralWidget(main_widget)
        self.resize(800, 600)
        self.show()

    def show_trace(self, trace):
        points = reduce(trace)
        self.curve.setData(np.linspace(0, 1, len(points)), points)
        if self.saved:
            self.label.setText(f"{self.saved} traces saved")

    def save_traces(self, save):
        if not save:
            self.saving.stop()
            return
        save_trace = hc.save_every(FOLDER)

        def save_and_count(trace):
            # runs in its own thread, so it must not change the label
            save_trace(trace)
            self.saved += 1

        self.saving = self.app.on_data(
            "scope", "TRACE", save_and_count, mode="every", in_thread=True
        )


main_window = TraceDemo()
sys.exit(main_window.app.exec())
