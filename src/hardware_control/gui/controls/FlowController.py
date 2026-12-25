"""
.. image:: /images/controls/FlowController.png
   :width: 556
   :class: hc-shot
"""

import logging

from PyQt6.QtWidgets import QGroupBox

from ...base.gui_control import ValidatedControl
from ..widgets import HCLabel, HCLineEdit, HCGridLayout

logger = logging.getLogger(__name__)


class FlowController(ValidatedControl, QGroupBox):
    """A GUI for gas flow controllers.

    Implements setting the gas flow and the type of gas used. The GUI also reads
    out the current flow and pressure at the flow meter.

    See Also
    --------
    hardware_control.instruments.alicat.Alicat_M_Series
    """

    # Required instrument parameters (validated automatically in __init__)
    _required_parameters = ["RATE"]
    _required_read_only = ["PRESSURE"]

    def __init__(
        self,
        app,
        instrument_name: str,
        name: str = "Flow Controller",
    ):
        # Validation happens automatically in super().__init__
        super().__init__(app, instrument_name, name)

        self.app = app
        self.instrument = instrument_name
        self.name = name

        self.rate = HCLineEdit(
            self.app, self.instrument, "RATE", label="Flow rate (sccm)"
        )

        # TODO: gas selection not implemented
        # self.gas = HCComboBox(
        #    self.app,
        #    self.instrument,
        #    parameter="GAS",
        #    label="Gas",
        #    items=["Argon", "Helium", "Hydrogen", "Air"],
        #    label_align="right",
        # )

        self.pressure = HCLabel(
            self.app,
            self.instrument,
            parameter="PRESSURE",
            label="Pressure",
            unit="Torr",
            use_prefix=False,
            label_align="right",
        )
        self.flow = HCLabel(
            self.app,
            self.instrument,
            parameter="RATE",
            label="Flow",
            unit="sccm",
            use_prefix=False,
            label_align="right",
        )

        self.layout = HCGridLayout([self.rate, self.pressure, self.flow])
        self.setLayout(self.layout)
