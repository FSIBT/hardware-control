"""
.. image:: /images/controls/RGA.png
   :width: 396
   :class: hc-shot

"""

import logging

from PyQt6.QtWidgets import (
    QGroupBox,
    QGridLayout,
)

from ...base.gui_control import ValidatedControl
from ..widgets import (
    HCComboBox,
    HCSpinBox,
)

logger = logging.getLogger(__name__)


class RGA(ValidatedControl, QGroupBox):
    """A control program for residual gas analyzers (RGAs).

    This implements all front panel functions of a SRS CIS200 and
    also has some elements that are probably unique to this
    instrument.

    See Also
    --------
    hardware_control.instruments.srs.SRS_CIS200
    """

    # Required instrument parameters (validated automatically in __init__)
    _required_parameters = [
        "FILAMENT_EMISSION",
        "EXTRACT_VOLTAGE",
        "ELECTRON_ENERGY",
        "ION_ENERGY",
        "EM_VOLTAGE",
    ]

    def __init__(
        self,
        app,
        instrument_name: str,
    ):
        # Validation happens automatically in super().__init__
        super().__init__(app, instrument_name, instrument_name)

        self.app = app
        self.instrument = instrument_name

        # Create GUI
        ## Ionizer Settings

        self.filament_emission = HCComboBox(
            self.app,
            self.instrument,
            parameter="FILAMENT_EMISSION",
            label="Filament Current",
            label_align="right",
            items=["0.5", "0.1", "0.05"],
        )

        self.extraction_voltage = HCComboBox(
            self.app,
            self.instrument,
            parameter="EXTRACT_VOLTAGE",
            label="Extraction Voltage",
            label_align="right",
            items=["40", "50"],
        )

        self.electron_energy = HCComboBox(
            self.app,
            self.instrument,
            parameter="ELECTRON_ENERGY",
            label="Electron Energy",
            label_align="right",
            items=["70", "105"],
        )

        self.ion_energy = HCComboBox(
            self.app,
            self.instrument,
            parameter="ION_ENERGY",
            label="Ion Energy",
            label_align="right",
            items=["8eV", "4eV"],
        )

        # Scan Settings
        ## set the bias for CEM
        self.bias = HCSpinBox(
            self.app,
            self.instrument,
            "EM_VOLTAGE",
            label="CEM Bias",
            label_align="right",
        )
        self.bias.setSingleStep(10)
        self.bias.setMinimum(0)
        self.bias.setMaximum(2490)

        self.master_layout = QGridLayout()
        self.master_layout.addWidget(self.filament_emission.label, 0, 0)
        self.master_layout.addWidget(self.filament_emission, 0, 1)
        self.master_layout.addWidget(self.extraction_voltage.label, 0, 2)
        self.master_layout.addWidget(self.extraction_voltage, 0, 3)

        self.master_layout.addWidget(self.ion_energy.label, 1, 0)
        self.master_layout.addWidget(self.ion_energy, 1, 1)
        self.master_layout.addWidget(self.electron_energy.label, 1, 2)
        self.master_layout.addWidget(self.electron_energy, 1, 3)

        self.master_layout.addWidget(self.bias.label, 3, 0)
        self.master_layout.addWidget(self.bias, 3, 1)

        # All parameters auto-registered through HC widgets

        self.setLayout(self.master_layout)
