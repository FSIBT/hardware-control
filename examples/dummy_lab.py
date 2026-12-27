#!/usr/bin/env python3
"""Real drivers in dummy mode, coupled by a world: try out faults without hardware.

A high voltage supply (CAEN) drives a detector, a getter heater (TDK-Lambda) gives
off gas, an ADAM 6024 reads a vacuum gauge and the rate of the detector, and a
Picoscope shows breakdowns, which happen more often at high voltage and high
pressure. Open the Simulation tab and trigger a vacuum leak, an over current of the
supply, or a breakdown, and see how the program reacts.

Usage:
  dummy_lab.py --dummy [--debug] [--console] [--info]

Options:
  --dummy    simulate the instruments; this example runs only in dummy mode
  --debug    allow debug print statements
  --info     allow info print statements
  --console  Print logger output to console
"""

import logging
import math
import sys

from docopt import docopt
from PyQt6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)
import pyqtgraph as pg

import hardware_control as hc
from hardware_control.gui.widgets import (
    HCDoubleSpinBox,
    HCGridLayout,
    HCLabel,
    HCOnOffButton,
    PlotTool,
    SimulationWidget,
)
from hardware_control.simulation import Fault, Lag, World

logger = logging.getLogger(__name__)

GETTER_OHM = 2.0
"""The resistance of the getter heater."""


def instruments() -> list[hc.Instrument]:
    """The instruments of the lab, with the addresses they would have."""
    return [
        hc.instruments.Caen_RSeries("hv", "192.168.0.10:1470", num_channels=4),
        hc.instruments.TDKL_GenH("heater", "192.168.0.11:8003"),
        hc.instruments.Adam_6024("adam", "192.168.0.12:1025"),
        hc.instruments.Picoscope("scope", "2000a", [0]),
    ]


def pressure_from_current(current: float) -> float:
    """The pressure in mbar while the getter is heated with ``current`` A."""
    return 1e-8 * (1 + 50 * current**2)


def gauge_voltage(pressure: float) -> float:
    """The output of the gauge in V for ``pressure`` in mbar, 1 V per decade."""
    return 10 + math.log10(max(pressure, 1e-10))


def gauge_pressure(voltage: float) -> float:
    """The pressure in mbar for the output of the gauge in V."""
    return 10 ** (voltage - 10)


class LabWorld(World):
    """How the instruments of the lab are coupled."""

    faults = {"vacuum_leak": Fault("air leaks into the vacuum", mbar=float)}

    def __init__(self, app):
        super().__init__(app)
        self.leak = 0.0
        # the getter is heated with a constant current
        self.compute(
            ("heater", "CH1_I_OUT"),
            lambda on, i: i if on else 0.0,
            inputs=[("heater", "CH1_ENABLE"), ("heater", "CH1_I_SET")],
        )
        self.compute(
            ("heater", "CH1_V_OUT"),
            lambda on, i: i * GETTER_OHM if on else 0.0,
            inputs=[("heater", "CH1_ENABLE"), ("heater", "CH1_I_SET")],
        )
        # the getter warms up slowly; a leak adds to the pressure at once
        self.follow(
            ("heater", "CH1_I_OUT"),
            ("adam", "CH1_READ_VOLTAGE"),
            Lag(30),
            scale=lambda current: gauge_voltage(
                pressure_from_current(current) + self.leak
            ),
        )
        # the detector counts more at high voltage, and less in bad vacuum
        self.compute(
            ("adam", "CH0_READ_VOLTAGE"),
            self.detector_voltage,
            inputs=[("hv", "CH0_V_OUT"), ("adam", "CH1_READ_VOLTAGE")],
        )
        self.events(
            ("scope", "breakdown"),
            rate=self.breakdown_rate,
            inputs=[("hv", "CH0_V_OUT"), ("adam", "CH1_READ_VOLTAGE")],
            parameters={"channel": 0},
        )

    @staticmethod
    def detector_voltage(hv: float, gauge: float) -> float:
        """The rate of the detector as 0 to 10 V, from the voltage and the vacuum."""
        rate = (hv / 1000) ** 2 / (1 + gauge_pressure(gauge) / 1e-6)
        return min(rate, 10.0)

    @staticmethod
    def breakdown_rate(hv: float, gauge: float) -> float:
        """Breakdowns per second, above 1 kV and more in bad vacuum."""
        if hv < 1000:
            return 0.0
        return 0.01 * (hv / 1000) ** 4 * (1 + gauge_pressure(gauge) / 1e-6)

    def start_vacuum_leak(self, fault_id, now, mbar):
        self.leak += mbar

    def stop_vacuum_leak(self, fault_id, now, mbar):
        self.leak -= mbar

    def state(self):
        return {"leak (mbar)": self.leak}


class DummyLab(hc.HCMainWindow):
    def __init__(self, dummy):
        super().__init__(dummy=dummy)
        self.setWindowTitle("Dummy Lab")
        for instrument in instruments():
            self.app.add_instrument(instrument)
        for instrument, parameter, name in [
            ("hv", "CH0_ENABLE", "High voltage"),
            ("hv", "CH0_V_SET", "Voltage setpoint"),
            ("hv", "CH0_RAMP_UP", "Ramp up"),
            ("hv", "CH0_V_OUT", "Voltage"),
            ("hv", "CH0_I_OUT", "Current"),
            ("heater", "CH1_ENABLE", "Getter heater"),
            ("heater", "CH1_I_SET", "Heater current limit"),
            ("heater", "CH1_I_OUT", "Heater current"),
            ("adam", "CH1_READ_VOLTAGE", "Gauge"),
            ("adam", "CH0_READ_VOLTAGE", "Detector"),
        ]:
            self.app.set_name(instrument, parameter, name)
        self.app.simulation.world = LabWorld(self.app)

        data = hc.Dataset("lab", self.app)
        self.app.add_dataset(data)
        for instrument, parameter in [
            ("heater", "CH1_I_OUT"),
            ("adam", "CH1_READ_VOLTAGE"),
            ("adam", "CH0_READ_VOLTAGE"),
        ]:
            data.track_instrument(instrument, parameter)
        data.start_updates(1)

        self.trace = pg.PlotWidget(background="w", title="Scope channel 0")
        self.trace.setLabel("bottom", "time", "s")
        self.curve = self.trace.plot(pen="b")
        self.app.on_change("scope", "CH0_WAVEFORM", self.show_trace)

        high_voltage = QGroupBox("High voltage")
        high_voltage.setLayout(
            HCGridLayout(
                [
                    HCOnOffButton(self.app, "hv", "CH0_ENABLE", show_icon=True),
                    HCDoubleSpinBox(self.app, "hv", "CH0_V_SET"),
                    HCDoubleSpinBox(self.app, "hv", "CH0_RAMP_UP"),
                    HCLabel(self.app, "hv", "CH0_V_OUT"),
                    HCLabel(self.app, "hv", "CH0_I_OUT"),
                ]
            )
        )
        vacuum = QGroupBox("Getter and vacuum")
        vacuum.setLayout(
            HCGridLayout(
                [
                    HCOnOffButton(self.app, "heater", "CH1_ENABLE", show_icon=True),
                    HCDoubleSpinBox(self.app, "heater", "CH1_I_SET"),
                    HCLabel(self.app, "heater", "CH1_I_OUT"),
                    HCLabel(self.app, "adam", "CH1_READ_VOLTAGE"),
                    HCLabel(self.app, "adam", "CH0_READ_VOLTAGE"),
                ]
            )
        )
        controls = QWidget()
        layout = QVBoxLayout(controls)
        boxes = QHBoxLayout()
        boxes.addWidget(high_voltage)
        boxes.addWidget(vacuum)
        layout.addLayout(boxes)
        layout.addWidget(PlotTool(self.app, "lab"))
        layout.addWidget(self.trace)

        tabs = QTabWidget()
        tabs.addTab(controls, "Lab")
        tabs.addTab(SimulationWidget(self.app), "Simulation")
        self.setCentralWidget(tabs)
        self.resize(1100, 820)
        self.show()

    def show_trace(self, waveform):
        if waveform is not None:
            self.curve.setData(waveform[0], waveform[1])


if __name__ == "__main__":
    commands = docopt(__doc__)
    hc.setup_logging_docopt(logger, commands)
    main_window = DummyLab(commands["--dummy"])
    sys.exit(main_window.app.exec())
