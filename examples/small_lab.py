#!/usr/bin/env python3
"""A complete program: a sample that is heated in a small vacuum chamber.

It has controls, plots, a camera, an alarm, a scan, saved data, and a Python tab. All
instruments are simulated: turn on the heater and watch the sample start to glow. Above
650 °C an alarm goes off.

Usage:
  small_lab.py [--dummy] [--debug] [--console] [--info]

Options:
  --dummy    no difference here, since the instruments are always simulated
  --debug    allow debug print statements
  --info     allow info print statements
  --console  Print logger output to console
"""

import logging
import math
import random
import sys
import threading
import time

import numpy as np
import pyqtgraph as pg
from docopt import docopt
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QGroupBox,
    QHBoxLayout,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import hardware_control as hc
from hardware_control.base.alarm import Alarm
from hardware_control.gui.widgets import (
    AlarmButton,
    AlarmPanel,
    HCDoubleSpinBox,
    HCGridLayout,
    HCLabel,
    HCOnOffButton,
    HealthButton,
    ImageWidget,
    InstrumentsButton,
    PlotTool,
    Qtconsole,
    SavingButton,
    ScanWidget,
    StatusValue,
)

logger = logging.getLogger(__name__)


# --- The simulated chamber. With real instruments, this part is not needed. ---


class Chamber:
    """The sample gets warmer with the power of the heater, and gives off gas."""

    room = 22.0

    def __init__(self):
        self.voltage = 0.0
        self.max_current = 5.0
        self.heating = False
        self._sample = self._shield = self.room
        self._last = time.monotonic()
        # every instrument has its own thread
        self._lock = threading.Lock()

    @property
    def current(self):
        return min(self.voltage / 4, self.max_current) if self.heating else 0.0

    @property
    def actual_voltage(self):
        return self.current * 4

    def temperatures(self):
        """Return the temperatures of the sample and of the shield in °C."""
        with self._lock:
            now = time.monotonic()
            power = self.actual_voltage * self.current
            passed = now - self._last
            self._last = now
            goal = self.room + 9 * power
            self._sample += (goal - self._sample) * (1 - math.exp(-passed / 12))
            goal = self.room + 0.25 * (self._sample - self.room)
            self._shield += (goal - self._shield) * (1 - math.exp(-passed / 30))
            return self._sample, self._shield

    @property
    def pressure(self):
        """The pressure in mbar."""
        return 2e-7 * math.exp((self.temperatures()[0] - self.room) / 250)


class PowerSupply(hc.Instrument):
    def __init__(self, name, chamber):
        super().__init__(name)
        self.chamber = chamber
        self.add_parameter(
            "V_SET",
            read_command=lambda: chamber.voltage,
            set_command=lambda value: setattr(chamber, "voltage", value),
            type=float,
            unit="V",
            minimum=0,
            maximum=20,
        )
        self.add_parameter(
            "I_MAX",
            read_command=lambda: chamber.max_current,
            set_command=lambda value: setattr(chamber, "max_current", value),
            type=float,
            unit="A",
            minimum=0,
            maximum=5,
        )
        self.add_parameter(
            "OUTPUT",
            read_command=lambda: chamber.heating,
            set_command=lambda value: setattr(chamber, "heating", value),
            type=bool,
        )
        self.add_parameter(
            "V_OUT",
            read_command=lambda: noisy(chamber.actual_voltage, 0.01),
            type=float,
            unit="V",
        )
        self.add_parameter(
            "I_OUT",
            read_command=lambda: noisy(chamber.current, 0.003),
            type=float,
            unit="A",
        )

    def establish_connection(self):
        return True


class Thermometer(hc.Instrument):
    def __init__(self, name, chamber):
        super().__init__(name)
        for number, parameter in enumerate(("T_SAMPLE", "T_SHIELD")):
            self.add_parameter(
                parameter,
                read_command=lambda n=number: round(
                    noisy(chamber.temperatures()[n], 0.3), 1
                ),
                type=float,
                unit="°C",
            )

    def establish_connection(self):
        return True


class PressureGauge(hc.Instrument):
    def __init__(self, name, chamber):
        super().__init__(name)
        self.add_parameter(
            "PRESSURE",
            read_command=lambda: float(f"{noisy(chamber.pressure, 3e-9):.3g}"),
            type=float,
            unit="mbar",
        )

    def establish_connection(self):
        return True


class ChamberCamera(hc.Instrument):
    """Looks at the sample, a disk that glows when it is hot."""

    def __init__(self, name, chamber):
        super().__init__(name)
        self.chamber = chamber
        y, x = np.mgrid[-1:1:240j, -1.33:1.33:320j]
        self.distance = np.hypot(x, y * 1.3)
        self.random = np.random.default_rng()
        self.add_stream("IMAGE", self.read_image, interval=0.2)

    def establish_connection(self):
        return True

    def read_image(self):
        glow = max(self.chamber.temperatures()[0] - 100, 0) / 600
        disk = 1 / (1 + np.exp((self.distance - 0.45) * 40))
        halo = np.exp(-(self.distance**2) / 0.5)
        picture = 14 + 12 * disk + glow * (150 * disk + 45 * halo)
        picture += self.random.normal(0, 3, picture.shape)
        return np.clip(picture, 0, 255).astype(np.uint8)


def noisy(value, noise):
    return value + random.gauss(0, noise)


# --- The program ---


class SmallLab(hc.HCMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Small lab")

        chamber = Chamber()
        self.app.add_instrument(PowerSupply("heater", chamber))
        self.app.add_instrument(Thermometer("thermometer", chamber))
        self.app.add_instrument(PressureGauge("gauge", chamber))
        self.app.add_instrument(ChamberCamera("camera", chamber))

        # These names are used everywhere: next to the controls, in plots, and in files
        for instrument, parameter, name in (
            ("heater", "V_SET", "Voltage setpoint"),
            ("heater", "I_MAX", "Current limit"),
            ("heater", "OUTPUT", "Heater"),
            ("heater", "V_OUT", "Voltage"),
            ("heater", "I_OUT", "Current"),
            ("thermometer", "T_SAMPLE", "Sample"),
            ("thermometer", "T_SHIELD", "Heat shield"),
            ("gauge", "PRESSURE", "Pressure"),
        ):
            self.app.set_name(instrument, parameter, name)

        self.app.on_online("heater", self.set_up_heater)
        self.app.alarm_manager.add_alarm(
            Alarm("thermometer", "T_SAMPLE", "Sample too hot", threshold=650)
        )

        self.add_datasets()

        tabs = QTabWidget()
        tabs.addTab(self.make_main_tab(), "Chamber")
        tabs.addTab(self.make_scan_tab(), "Scan")
        tabs.addTab(AlarmPanel(self.app), "Alarms")
        tabs.addTab(Qtconsole(self.app), "Python")
        self.setCentralWidget(tabs)

        self.add_to_status_bar(StatusValue(self.app, "thermometer", "T_SAMPLE"))
        self.add_to_status_bar(AlarmButton(self.app))
        self.add_to_status_bar(InstrumentsButton(self.app))
        self.add_to_status_bar(SavingButton(self.app))
        self.add_to_status_bar(HealthButton(self.app))

        self.resize(1280, 800)
        self.show()

    def set_up_heater(self):
        """Start with safe values. This runs every time the supply comes online."""
        self.app.set_instrument_parameter("heater", "OUTPUT", False)
        self.app.set_instrument_parameter("heater", "I_MAX", 5)
        self.app.set_instrument_parameter("heater", "V_SET", 12)

    def add_datasets(self):
        temperatures = hc.Dataset("temperatures", self.app)
        temperatures.track_instrument("thermometer", "T_SAMPLE")
        temperatures.track_instrument("thermometer", "T_SHIELD")
        vacuum = hc.Dataset("vacuum", self.app)
        vacuum.track_instrument("gauge", "PRESSURE")
        vacuum.track_instrument("heater", "I_OUT", plot_ax=2)
        for dataset in (temperatures, vacuum):
            self.app.add_dataset(dataset)
            dataset.start_updates(0.5)

    def make_main_tab(self):
        heater = QGroupBox("Heater")
        heater.setLayout(
            HCGridLayout(
                [
                    HCOnOffButton(self.app, "heater", "OUTPUT", show_icon=True),
                    HCDoubleSpinBox(self.app, "heater", "V_SET"),
                    HCDoubleSpinBox(self.app, "heater", "I_MAX"),
                    HCLabel(self.app, "heater", "V_OUT"),
                    HCLabel(self.app, "heater", "I_OUT"),
                ]
            )
        )
        readings = QGroupBox("Chamber")
        readings.setLayout(
            HCGridLayout(
                [
                    HCLabel(self.app, "thermometer", "T_SAMPLE"),
                    HCLabel(self.app, "thermometer", "T_SHIELD"),
                    HCLabel(self.app, "gauge", "PRESSURE"),
                ]
            )
        )
        camera = QGroupBox("Camera")
        QVBoxLayout(camera).addWidget(
            ImageWidget(self.app, "camera", colormap="inferno", autoscale=False)
        )

        left = QWidget()
        column = QVBoxLayout(left)
        column.addWidget(heater)
        column.addWidget(readings)
        column.addWidget(camera, 1)

        plots = QWidget()
        column = QVBoxLayout(plots)
        for name in ("temperatures", "vacuum"):
            plot = PlotTool(self.app)
            plot.set_dataset(name)
            column.addWidget(plot)

        splitter = QSplitter()
        splitter.addWidget(left)
        splitter.addWidget(plots)
        splitter.setSizes([420, 860])
        return splitter

    def make_scan_tab(self):
        """Measure the temperature for different voltages."""
        self.voltages = []
        self.measured = []
        self.scan = ScanWidget(
            self.app,
            "Scan",
            actions={"Measure the sample": self.measure},
            scan_parameters={"heater": ["V_SET", "I_MAX"]},
            get_measured_values_fxn=lambda: self.measured,
        )
        self.result = pg.PlotWidget(background="w")
        self.result.setLabel("bottom", "Value of the scan")
        self.result.setLabel("left", "Sample temperature (°C)")
        self.scan.pause_edit_before.setText("5")
        self.scan.pause_edit_after.setText("0")
        tab = QWidget()
        row = QHBoxLayout(tab)
        row.addWidget(self.scan, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.result, 1)
        return tab

    def measure(self):
        """Called by the scan at each value."""
        if self.scan.count == 0:
            self.voltages, self.measured = [], []
        self.voltages.append(float(self.scan.val_list[self.scan.count]))
        self.measured.append(
            self.app.get_instrument_parameter("thermometer", "T_SAMPLE")
        )
        self.result.plot(
            self.voltages, self.measured, clear=True, pen="b", symbol="o", symbolSize=7
        )


if __name__ == "__main__":
    commands = docopt(__doc__)
    hc.setup_logging_docopt(logger, commands)
    main_window = SmallLab()
    sys.exit(main_window.app.exec())
