"""
Instrument driver for TPI from Trinity Power

.. image:: /images/TPI.jpg
  :height: 200

"""

from dataclasses import dataclass
import logging
import time

import numpy as np

from ...base import Instrument, StopBits
from ...base.hooks import call_hooks
from ...base.result import Status

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Command:
    command: bytes
    parameter_length: int = 0
    parameter_type: np.dtype = int
    respond_length: int = 0


class TPI(Instrument):
    """TPI Signal Generator

    .. image:: /images/TPI.jpg
      :height: 200

    TPI-1001, TPI-1002, & TPI-1005.

    Implements its own binary driver.

    """

    def __init__(self, instrument_name: str, connection_addr: str):
        super().__init__(instrument_name, connection_addr)

        self.manufacturer = "Trinity Power"
        self.model = "TDI Signal Generator"

        self.add_parameter(
            "FREQUENCY",
            read_command=Command(b"\x07\x09", 4, np.dtype("<i4")),
            set_command=Command(b"\x08\x09", 4, np.dtype("<i4")),
            dummy_return=1_000_000,
            type=int,
            unit="kHz",
            minimum=35_000,
            maximum=4_400_000,
            restore=True,
        )
        self.add_parameter(
            "OUTPUT_LEVEL",
            read_command=Command(b"\x07\x0a", 1, np.dtype("i1")),
            set_command=Command(b"\x08\x0a", 1, np.dtype("i1")),
            dummy_return=0,
            type=int,
            unit="dBm",
            restore=True,
        )

        self.add_parameter(
            "OUTPUT_ON_OFF",
            read_command=Command(b"\x07\x0b", 1, np.dtype(bool)),
            set_command=Command(b"\x08\x0b", 1, np.dtype(bool)),
            dummy_return=False,
            type=bool,
        )

        text = np.dtype("S16")
        # command, type, unit, simulated value
        read_only = {
            "USER_CONTROL_STATUS": (
                Command(b"\x07\x01", 1, np.dtype(bool)),
                bool,
                "",
                True,
            ),
            "READ_MODEL_NUMBER": (Command(b"\x07\x02", 16, text), str, "", b"TPI"),
            "READ_SERIAL_NUMBER": (Command(b"\x07\x03", 16, text), str, "", b"0"),
            "READ_HARDWARE_VERSION": (Command(b"\x07\x04", 16, text), str, "", b"0"),
            "READ_FIRMWARE_VERSION": (Command(b"\x07\x05", 16, text), str, "", b"0"),
            "READ_TPI_LINK_VERSION": (
                Command(b"\x07\x06", 8, np.dtype("<i2")),
                int,
                "",
                0,
            ),
            "READ_SUPPLY_VOLTAGE": (
                Command(b"\x07\x07", 24, np.dtype("<f4")),
                float,
                "V",
                5.0,
            ),
            "READ_CURRENT_STATE": (
                Command(b"\x07\x08", 2, np.dtype("u1")),
                int,
                "",
                0,
            ),
        }
        for name, (command, value_type, unit, dummy) in read_only.items():
            self.add_parameter(
                name,
                command,
                post_hooks=[bytes.decode] if value_type is str else None,
                dummy_return=dummy,
                type=value_type,
                unit=unit,
            )

        COMMANDS = {
            "USER_CONTROL": Command(b"\x08\x01"),
            "SCAN_STOP": Command(b"\x08\x08\x04\x00"),
            "SCAN_START": Command(b"\x08\x08\x04\x01"),
            "SCAN_PAUSE": Command(b"\x08\x08\x04\x02"),
            "SCRIPT_STOP": Command(b"\x08\x08\x05\x00"),
            "SCRIPT_START": Command(b"\x08\x08\x05\x01"),
            "SCRIPT_CONTINUE": Command(b"\x08\x08\x05\x02"),
        }
        for k, v in COMMANDS.items():
            self.add_command(k, v)

        self.add_command("OUTPUT_ON", self.output_on)
        self.add_command("OUTPUT_OFF", self.output_off)

    def output_on(self):
        self["OUTPUT_ON_OFF"] = 1

    def output_off(self):
        self["OUTPUT_ON_OFF"] = 0

    def config(self):
        """Needs to be called when coming online."""
        self.config_serial(
            baud_rate=3_000_000,
            stop_bits=StopBits.one,
            data_bits=8,
            parity=None,
        )
        self.device.write_termination = None
        self.device.read_termination = None
        self.device.end_input = False
        self.device.end_output = False
        self.delay = 0.01

    def on_connect(self):
        """Initialize TPI after connection - configure and enable user control."""
        self.config()
        self.command("USER_CONTROL")

    def read_package(self):
        """Read a full package from the instrument.

        Reads a package and checks the checksum.
        A package consists of
        0xAA, 0x55, L1, L2, body bytes, checksum with

        - L1: the high order bytes of a 16 bit integer
        - L2: the low order bytes, so that L = 256*L1 + L2
        - body bytes: L bytes
        - checksum: 0xFF - sum(all bytes except the first two)

        Raises a ConnectionError for a damaged package. The start of the next
        one is then not known, so the connection needs to be opened again.
        """
        header = self.device.read_bytes(2)
        if header != b"\xaa\x55":
            raise ConnectionError(f"wrong start of a reply: {header}")

        length = self.device.read_bytes(2)
        L = length[0] * 256 + length[1]

        body = self.device.read_bytes(L)
        checksum = self.device.read_bytes(1)

        # calculate package checksum
        tmp = 0xFF - (sum(length + body) % 256)

        if checksum != tmp.to_bytes(1, byteorder="little"):
            raise ConnectionError(
                f"wrong checksum: got {checksum}, expected {tmp}, bytes: {length + body}"
            )

        return body

    def write_package(self, command: bytes):
        """Low level write binary data to the instrument.

        Builds a package and sends it. A package consists of
        0xAA, 0x55, L1, L2, body bytes, checksum with

        - L1: the high order bytes of a 16 bit integer
        - L2: the low order bytes, so that L = 256*L1 + L2
        - body bytes: L bytes
        - checksum: 0xFF - sum(all bytes except the first two)
        """

        L = len(command)
        L1 = L // 256
        L2 = L % 256

        out = (
            L1.to_bytes(1, byteorder="little")
            + L2.to_bytes(1, byteorder="little")
            + command
        )

        checksum = 0xFF - (sum(out) % 256)

        package = (
            0xAA.to_bytes(1, byteorder="little")
            + 0x55.to_bytes(1, byteorder="little")
            + out
            + checksum.to_bytes(1, byteorder="little")
        )

        self.device.write_raw(package)

    def _check_reply(self, command: bytes, reply: bytes) -> bool:
        """A reply starts with the two bytes of the command."""
        if reply[:2] == command[:2]:
            return True
        self.report_problem(f"unexpected reply {reply} to {command}")
        return False

    def query_serial(self, command, delay):
        self.write_package(command.command)
        time.sleep(delay)
        reply = self.read_package()
        if not self._check_reply(command.command, reply):
            return None
        return np.frombuffer(reply[2:], dtype=command.parameter_type)[0]

    def _send(self, message: bytes) -> None:
        """Send a message and read the reply; an error marks the TPI as offline."""
        if self._dummy or not self._online:
            return
        try:
            self.write_package(message)
            reply = self.read_package()
        except Exception:
            logger.error(f"{self.name}: sending {message} failed", exc_info=True)
            self._online = False
            return
        self._check_reply(message, reply)

    def write(self, command):
        self._send(command.command)

    def set_value(self, parameter: str, value) -> None:
        if parameter in self.set_commands:
            try:
                value = self.descriptions[parameter].check(value)
            except ValueError as e:
                self.report_problem(
                    f"{parameter} was not set: {e}", status=Status.REJECTED
                )
                return
            checked = value
            if parameter in self.pre_hooks:
                converted = call_hooks(self.pre_hooks[parameter], value)
                if converted is None:
                    self.report_problem(
                        f"{parameter} was not set: the driver does not allow {value}",
                        status=Status.REJECTED,
                    )
                value = converted
            if value is None:
                return

            sent = value
            value = np.array(value, dtype=self.set_commands[parameter].parameter_type)
            msg = self.set_commands[parameter].command + value.tobytes()
            self._send(msg)
            if self._dummy:
                # read this value from now on, as with a real TPI
                self._dummy_send(parameter, sent, checked)
            return
        self.report_problem(
            f"When calling 'Instrument.set_value': '{parameter}' not available in instrument '{self.name}'",
            status=Status.REJECTED,
        )
