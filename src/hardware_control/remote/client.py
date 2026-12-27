"""Client library for communicating with hardware-control Apps via IPC."""

import json
import os

import zmq

from .discovery import is_app_alive

# milliseconds that an App waits for the result of an instrument, see App.REPLY_TIMEOUT
RESULT_TIMEOUT = 5000


class HardwareControlClient:
    """Client for communicating with a hardware-control App via ZMQ IPC.

    Example:
        >>> from hardware_control.remote import HardwareControlClient, discover_app
        >>> app_info = discover_app(app_name="BeamLineControl")
        >>> client = HardwareControlClient(
        ...     ipc_address=app_info["ipc_address"], pid=app_info["pid"]
        ... )
        >>> result = client.get_parameters([{"instrument": "PSU1", "parameter": "VOLTAGE"}])
        >>> client.close()
    """

    def __init__(
        self,
        ipc_address: str,
        pid: int,
        timeout: int = 5000,
        app_name: str = "",
        token: str | None = None,
    ):
        """Initialize client connection to App.

        Args:
            ipc_address: ZMQ IPC address (e.g., "ipc:///tmp/hc_12345.sock")
            pid: Process ID of the App
            timeout: Timeout in milliseconds for send/receive operations
            app_name: Name of the App (for error messages)
            token: Token for Apps that require one (default: HC_TOKEN from
                the environment)
        """
        self.ipc_address = ipc_address
        self.pid = pid
        self.timeout = timeout
        self.app_name = app_name or f"app_{pid}"
        self.token = token if token is not None else os.environ.get("HC_TOKEN")

        # Create ZMQ context and REQ socket
        self.context = zmq.Context()
        self._connect()

    def _connect(self) -> None:
        """Create the REQ socket and connect it to the App."""
        self.socket = self.context.socket(zmq.REQ)
        self.socket.setsockopt(zmq.RCVTIMEO, self.timeout)
        self.socket.setsockopt(zmq.SNDTIMEO, self.timeout)
        self.socket.setsockopt(zmq.LINGER, 0)
        self.socket.connect(self.ipc_address)

    def is_alive(self) -> bool:
        """Check if the App process is still running.

        Returns:
            True if App process exists, False otherwise
        """
        return is_app_alive(self.pid)

    def _send_request(self, request: dict, extra_timeout: int = 0) -> dict:
        """Send a request to the App and receive response.

        Args:
            request: Request dictionary with version and command
            extra_timeout: Milliseconds that the App may need in addition

        Returns:
            Response dictionary

        Raises:
            RuntimeError: If App is not alive, communication fails, or timeout occurs
        """
        if not self.is_alive():
            raise RuntimeError(
                f"App '{self.app_name}' (pid: {self.pid}) is no longer running"
            )

        if self.token:
            request = {**request, "token": self.token}

        try:
            # Send request
            request_json = json.dumps(request)
            self.socket.send_string(request_json)

            # Receive response
            self.socket.setsockopt(zmq.RCVTIMEO, self.timeout + extra_timeout)
            response_json = self.socket.recv_string()
            response = json.loads(response_json)

            return response

        except zmq.error.Again:
            # a REQ socket cannot send again without receiving a reply, so
            # we need a new socket for the next request
            self.socket.close()
            self._connect()
            raise RuntimeError(
                f"Timeout waiting for response from App '{self.app_name}' "
                f"after {self.timeout + extra_timeout}ms"
            )
        except zmq.error.ZMQError as e:
            self.socket.close()
            self._connect()
            raise RuntimeError(
                f"ZMQ communication error with App '{self.app_name}': {e}"
            )
        except json.JSONDecodeError as e:
            raise RuntimeError(f"Invalid JSON response from App '{self.app_name}': {e}")

    def get_parameters(self, queries: list[dict]) -> dict:
        """Query multiple parameters from instruments.

        Args:
            queries: List of dicts with keys: instrument, parameter
                    Example: [{"instrument": "PSU1", "parameter": "VOLTAGE"}]

        Returns:
            Response dict with status, timestamp, app_name, and data array

        Example:
            >>> client.get_parameters(
            ...     [
            ...         {"instrument": "PSU1", "parameter": "VOLTAGE"},
            ...         {"instrument": "PSU2", "parameter": "CURRENT"},
            ...     ]
            ... )
            {
                "status": "success",
                "timestamp": "2026-02-05T10:30:15.123456Z",
                "app_name": "BeamLineControl",
                "data": [
                    {"instrument": "PSU1", "parameter": "VOLTAGE", "value": 42.5},
                    {"instrument": "PSU2", "parameter": "CURRENT", "value": 1.2}
                ]
            }
        """
        request = {"version": "1.0", "command": "get_parameters", "queries": queries}
        return self._send_request(request)

    def set_parameters(self, updates: list[dict]) -> dict:
        """Set multiple parameters on instruments and wait for the result.

        Args:
            updates: List of dicts with keys: instrument, parameter, value
                    Example: [{"instrument": "PSU1", "parameter": "VOLTAGE", "value": 42.5}]

        Returns:
            Response dict with status, timestamp, app_name, and data array

        Example:
            >>> client.set_parameters(
            ...     [{"instrument": "PSU1", "parameter": "VOLTAGE", "value": 42.5}]
            ... )
            {
                "status": "success",
                "timestamp": "2026-02-05T10:30:15.123456Z",
                "app_name": "BeamLineControl",
                "data": [
                    {
                        "instrument": "PSU1",
                        "parameter": "VOLTAGE",
                        "status": "success",
                        "result": "done"
                    }
                ]
            }
        """
        request = {"version": "1.0", "command": "set_parameters", "updates": updates}
        return self._send_request(request, RESULT_TIMEOUT)

    def call_commands(self, commands: list[dict]) -> dict:
        """Call multiple instrument commands and wait for the result.

        Args:
            commands: List of dicts with keys: instrument, command, and args for a
                    command that has arguments
                    Example: [{"instrument": "MOTOR", "command": "MOVE", "args": [2.5]}]

        Returns:
            Response dict with status, timestamp, app_name, and data array
        """
        request = {"version": "1.0", "command": "call_commands", "commands": commands}
        return self._send_request(request, RESULT_TIMEOUT)

    def list_instruments(self) -> dict:
        """Get list of all instruments in the App.

        Returns:
            Response dict with status, timestamp, app_name, and data array

        Example:
            >>> client.list_instruments()
            {
                "status": "success",
                "timestamp": "2026-02-05T10:30:15.123456Z",
                "app_name": "BeamLineControl",
                "data": ["PSU1", "PSU2", "Oscilloscope"]
            }
        """
        request = {"version": "1.0", "command": "list_instruments"}
        return self._send_request(request)

    def list_parameters(self, instrument: str) -> dict:
        """Get list of all parameters for a specific instrument.

        The response also has ``parameters`` and ``commands`` with the types, units,
        limits and choices.

        Args:
            instrument: Name of the instrument

        Returns:
            Response dict with status, timestamp, app_name, and data array

        Example:
            >>> client.list_parameters("PSU1")
            {
                "status": "success",
                "timestamp": "2026-02-05T10:30:15.123456Z",
                "app_name": "BeamLineControl",
                "data": ["VOLTAGE", "CURRENT", "POWER", "ENABLE"]
            }
        """
        request = {
            "version": "1.0",
            "command": "list_parameters",
            "instrument": instrument,
        }
        return self._send_request(request)

    def get_app_info(self) -> dict:
        """Get metadata about the App.

        Returns:
            Response dict with status, timestamp, and data dict containing:
            - app_name: Name of the App
            - pid: Process ID
            - birth_time: When the App started (ISO format)
            - uptime_seconds: How long the App has been running
            - instrument_count: Number of instruments
            - instruments: List of instrument names

        Example:
            >>> client.get_app_info()
            {
                "status": "success",
                "timestamp": "2026-02-05T10:30:15.123456Z",
                "app_name": "BeamLineControl",
                "data": {
                    "app_name": "BeamLineControl",
                    "pid": 12345,
                    "birth_time": "2026-02-05T10:00:00.000000Z",
                    "uptime_seconds": 1815.123,
                    "instrument_count": 3,
                    "instruments": ["PSU1", "PSU2", "Oscilloscope"]
                }
            }
        """
        request = {"version": "1.0", "command": "app_info"}
        return self._send_request(request)

    def get_access_info(self) -> dict:
        """Get the access mode of the App.

        This is the only request that works when remote access is off.

        Returns:
            Response dict whose data dict contains access_mode, token_required
            and token_valid. access_mode is None if the token is not valid.
        """
        return self._send_request({"version": "1.0", "command": "access_info"})

    def list_faults(self) -> dict:
        """List the faults that can be triggered; dummy mode and full access only.

        Returns:
            Response dict whose data is a list of dicts with instrument, fault,
            parameters (name to the choices or the type) and description
        """
        return self._send_request({"version": "1.0", "command": "list_faults"})

    def trigger_fault(
        self, instrument: str, fault: str, parameters: dict | None = None
    ) -> dict:
        """Trigger a fault; dummy mode and full access only.

        Example:
            >>> client.trigger_fault("caen", "over_current", {"channel": 0})
            {"status": "success", ..., "data": {"id": 1}}
        """
        request = {
            "version": "1.0",
            "command": "trigger_fault",
            "instrument": instrument,
            "fault": fault,
            "parameters": parameters or {},
        }
        return self._send_request(request)

    def clear_faults(self, fault_id: int | str | None = None) -> dict:
        """Clear a fault by its id, or all faults; dummy mode and full access only."""
        request: dict = {"version": "1.0", "command": "clear_faults"}
        if fault_id is not None:
            request["id"] = fault_id
        return self._send_request(request)

    def get_simulation(self, instrument: str) -> dict:
        """Get the settings, state and active faults of the simulation of an instrument.

        Dummy mode and full access only. settings is None for an instrument
        without a simulator.
        """
        request = {
            "version": "1.0",
            "command": "get_simulation",
            "instrument": instrument,
        }
        return self._send_request(request)

    def set_simulation(self, instrument: str, settings: dict) -> dict:
        """Change settings of the simulator of an instrument.

        Dummy mode and full access only. A value given as text for a setting that
        is no text is read as a Python value, e.g. ``{"load": "{0: 5e6}"}``.
        """
        request = {
            "version": "1.0",
            "command": "set_simulation",
            "instrument": instrument,
            "settings": settings,
        }
        return self._send_request(request)

    def close(self):
        """Clean up resources and close connection."""
        if hasattr(self, "socket"):
            self.socket.close()
        if hasattr(self, "context"):
            self.context.term()
