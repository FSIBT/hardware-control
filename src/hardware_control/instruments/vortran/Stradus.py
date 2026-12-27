"""
Control class to handle vortran Stradus lasers.

.. image:: /images/Vortran_laser.jpg
  :height: 200
"""

from collections.abc import Callable
import logging
import random
import vortran_lbl as vortran

from ...base import Instrument

logger = logging.getLogger(__name__)


class Stradus(Instrument):
    """Stradus laser diode module class.

    Instrument home page: https://vortranlaser.com/product/stradus-laser-diode-modules/stradus-laser-diode-modules-blue/
    The instrument uses USB-A and is controlled using the pyusb library.

    """

    def __init__(
        self,
        instrument_name: str = "Stradus",
        connection_addr: str = "None",  # Communicate over USB
        laser_id: int = 0,
    ) -> None:
        super().__init__(
            instrument_name=instrument_name,
            connection_addr=connection_addr,
        )
        self.manufacturer = "Vortran"
        self.laser_id = laser_id

        # What about commands like ?C or on/off?

        self.add_command(
            command_name="ENABLE_POWER_CONTROL_MODE",
            command=lambda: self.device.enable_power_control_mode(),
        )

        self.add_command(
            command_name="ENABLE_CURRENT_CONTROL_MODE",
            command=lambda: self.device.enable_current_control_mode(),
        )

        self.add_parameter(
            parameter="CONTROL_MODE",
            read_command=lambda: getattr(self.device, "control_mode"),
            dummy_return="0",
            type=bool,
        )

        self.add_command(
            command_name="ENABLE_DELAY",
            command=lambda: self.device.enable_delay(),
        )

        self.add_command(
            command_name="DISABLE_DELAY",
            command=lambda: self.device.disable_delay(),
        )

        self.add_parameter(
            parameter="CURRENT",
            read_command=lambda: getattr(self.device, "current"),
            set_command=self._setter("current"),
            dummy_return=lambda: str(random.randint(0, 1000)),
            type=float,
            unit="mA",
        )

        self.add_parameter(
            parameter="ON_OFF",
            read_command=lambda: getattr(self.device, "on_off"),
            dummy_return="0",
            type=bool,
        )

        self.add_command(
            command_name="ON",
            command=lambda: self.device.on(),
        )

        self.add_command(
            command_name="OFF",
            command=lambda: self.device.off(),
        )

        self.add_parameter(
            parameter="POWER",
            read_command=lambda: getattr(self.device, "power"),
            set_command=self._setter("power"),
            dummy_return="0",
            type=float,
            unit="mW",
        )

        self.add_parameter(
            parameter="PULSE_POWER",
            read_command=lambda: getattr(self.device, "pulse_power"),
            set_command=self._setter("pulse_power"),
            dummy_return="0",
            type=float,
            unit="mW",
        )

        self.add_parameter(
            parameter="PULSED_POWER",
            read_command=lambda: getattr(self.device, "pulsed_power"),
            dummy_return="0",
            type=bool,
        )

        self.add_command(
            command_name="DISABLE_PULSED_POWER",
            command=lambda: self.device.disable_pulsed_power(),
        )

        self.add_command(
            command_name="ENABLE_PULSED_POWER",
            command=lambda: self.device.enable_pulsed_power(),
        )

        self.add_parameter(
            parameter="BASE_PLATE_TEMPERATURE",
            read_command=lambda: getattr(self.device, "base_plate_temperature"),
            dummy_return="0",
            type=float,
            unit="°C",
        )

        self.add_parameter(
            parameter="COMPUTER_CONTROL",
            read_command=lambda: getattr(self.device, "computer_control")[0],
            dummy_return="1",
            type=bool,
        )

        self.add_parameter(
            parameter="FAULT_CODE",
            read_command=lambda: str(sum(self.device.fault_code)),
            dummy_return="0",
            type=str,
        )

        self.add_parameter(
            parameter="FAULT_TEXT",
            read_command=lambda: " ".join(getattr(self.device, "fault_text")),
            dummy_return="DUMMY",
            type=str,
        )

        self.add_parameter(
            parameter="FIRMWARE_PROTOCAL",
            read_command=lambda: getattr(self.device, "firmware_protocol")[0],
            dummy_return="0.00.00",
            type=str,
        )

        self.add_parameter(
            parameter="FIRMWARE_VERSION",
            read_command=lambda: getattr(self.device, "firmware_version")[0],
            dummy_return="0.00.00",
            type=str,
        )

        self.add_parameter(
            parameter="INTERLOCK_STATUS",
            read_command=lambda: getattr(self.device, "interlock_status")[0],
            dummy_return="1",
            type=bool,
        )

        self.add_parameter(
            parameter="LASER_HOURS",
            read_command=lambda: getattr(self.device, "laser_hours"),
            dummy_return="0",
            type=float,
            unit="h",
        )

        self.add_parameter(
            parameter="LASER_ID",
            read_command=lambda: " ".join(getattr(self.device, "laser_id")),
            dummy_return="",
            type=str,
        )

        self.add_parameter(
            parameter="LASER_POWER_SETTING",
            read_command=lambda: getattr(self.device, "laser_power_setting"),
            dummy_return="0",
            type=float,
            unit="mW",
        )

        self.add_parameter(
            parameter="LASER_STATUS",
            read_command=lambda: " ".join(getattr(self.device, "laser_status")),
            dummy_return="",
            type=str,
        )

        self.add_parameter(
            parameter="LASER_WAVELENGTH",
            read_command=lambda: getattr(self.device, "laser_wavelength"),
            dummy_return="000",
            type=float,
            unit="nm",
        )

        self.add_parameter(
            parameter="LASER_MAX_POWER",
            read_command=lambda: getattr(self.device, "laser_max_power"),
            dummy_return="0.0",
            type=float,
            unit="mW",
        )

        self.add_parameter(
            parameter="OPTICAL_BLOCK_TEMPERATURE",
            read_command=lambda: getattr(self.device, "optical_block_temperature")[0],
            dummy_return="0.0",
            type=float,
            unit="°C",
        )

        self.add_parameter(
            parameter="RATED_POWER",
            read_command=lambda: getattr(self.device, "rated_power"),
            dummy_return="000",
            type=float,
            unit="mW",
        )

    def establish_connection(self):
        """Establish connection to Vortran Stradus laser via USB."""
        self.device = vortran.get_lasers()[self.laser_id]

        if self.device is None:
            raise ValueError(f"Laser at ID {self.laser_id} is not available")

        connection_result = self.device.open_connection()

        if connection_result:
            logger.info(
                f"Connection to Vortran Stradus ID {self.laser_id} was successful"
            )
        else:
            logger.error(
                f"Connection to Vortran Stradus ID {self.laser_id} was unsuccessful"
            )

        return connection_result

    def _setter(self, name: str) -> Callable[[float], None]:
        """Return a function that sets an attribute of the laser.

        In dummy mode there is no laser, and the value is only read back.
        """

        def set_value(value: float) -> None:
            if not self._dummy:
                setattr(self.device, name, float(value))

        return set_value
