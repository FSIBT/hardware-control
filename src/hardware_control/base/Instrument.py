"""The base class of all instrument drivers."""

from collections.abc import Callable, Iterable
from dataclasses import replace
from functools import wraps
import json
import logging
import socket
import threading
import time
from typing import Any
import warnings

import numpy as np
import pyvisa
from pyvisa.constants import StopBits
from pymodbus.client import ModbusTcpClient as ModbusClient

from .hooks import create_converter, call_hooks, call_hooks_traced
from ..simulation.blocks import Block
from ..simulation.clock import Clock
from ..simulation.faults import GENERIC_FAULTS, apply_value_faults
from ..simulation.simulator import NOT_SIMULATED, Fault, Simulator
from .parameter import check_arguments, Parameter
from .result import Status
from .stream import Stream, UserFunction
from .error_handling import (
    handle_connection_error,
    handle_communication_error,
    log_error,
)

logger = logging.getLogger(__name__)


def ensure_online(f):
    """Proceed only if the instrument is online.

    This decorator assumes that the first argument of the decorated function
    is an instrument class object.
    """

    @wraps(f)
    def wrapped(*args, **kwargs):
        self = args[0]

        if not self._online:
            return None

        return f(*args, **kwargs)

    return wrapped


class Instrument:
    """Base class and helper functions for all physical instrument drivers.

    Instrument drivers implement the actual communications between the
    user and the instrument. The class supports several connection
    modes out of the box: pyvisa, sockets, and modbus. For other types
    of communication protocols, the try_connect function must be
    overwritten.

    An instrument driver should be very basic, such that one can use
    it in a terminal. A driver should neither have any GUI elements
    nor any references to Qt.

    When initializing an instrument, the user inherits from this base
    class and then calls add_parameter and/or add_command several
    times. These define 'read only' commands (e.g. to start collecting
    data) and/or 'read and write' parameters (e.g. to read or set a
    voltage), which are linked to the actual message that needs to be
    sent to the physical instrument. We also overwrite __getitem__,
    __getattr__, and the corresponding set functions to allow for a
    more pythonic way of reading and writing these parameters.

    An instrument can also be used in `dummy` mode. In this mode,
    python will not try to connect to the physical instrument; it will
    instead return pre-defined data or call a user-defined function to
    generate the return value. A value that was set is returned from then on, unless
    there is a function for it. This can be handy for creating and
    debugging an app when one does not have access to the hardware.

    When creating an instrument one can pick the pyvisa driver to be
    either the pure python pyvisa one (default or `pyvisa_backend=
    "@py"` or use the National Instrument one by setting
    `pyvisa_backend = ""`.

    Attributes
    ----------
    online : bool
         Online/Offline status of the instrument
    dummy : bool
         Whether instrument is in dummy mode (no commands are sent to the instrument) or normal mode;
         this parameter is set for all an app's instruments when an app is initialized

    """

    simulator: type[Simulator] | None = None
    """The :class:`~hardware_control.simulation.Simulator` used in dummy mode."""

    VISA = "visa"
    """Class variable that can be used to specify a pyvisa connection."""
    SOCKET = "socket"
    """Class variable that can be used to specify a socket connection."""
    MODBUS = "modbus"
    """Class variable that can be used to specify a modbus connection."""

    def __init_subclass__(cls, **kwargs):
        """Called when a subclass is created. Warns if try_connect is overridden."""
        super().__init_subclass__(**kwargs)

        # Check if try_connect was overridden in this class
        if "try_connect" in cls.__dict__:
            warnings.warn(
                f"\n{cls.__module__}.{cls.__name__} overrides try_connect() which is deprecated.\n"
                f"Please override establish_connection() and cleanup_connection() instead.\n"
                f"\n"
                f"Quick migration:\n"
                f"  1. Rename your try_connect() to establish_connection()\n"
                f"  2. Remove self._online checks and setting (now handled automatically)\n"
                f"  3. Remove connection state management (now handled automatically)\n"
                f"  4. Just focus on creating self.device and return True/False\n"
                f"  5. Add cleanup_connection() if you need custom cleanup logic\n"
                f"  6. Add on_connect() if you need to send initialization commands after connection\n"
                f"\n"
                f"The old try_connect() will continue to work for now but will be removed in a future version.\n",
                DeprecationWarning,
                stacklevel=2,
            )

    def __init__(
        self,
        instrument_name: str,
        connection_addr: str | None = "None",
        default_port: int = None,
        pyvisa_backend: str = "@py",
    ) -> None:
        self.name = instrument_name
        self._online: bool = False
        self.pyvisa_backend = pyvisa_backend

        # can be set when defining the instrument
        self.manufacturer: str | None = None
        self.model: str | None = None

        self.device: None | socket.socket | pyvisa.resources.Resource | ModbusClient = (
            None  # This is the physical instrument to write to
        )
        self._dummy: bool = False

        self.connection_addr = connection_addr
        self.connection_type: str | None = None

        self.ip_addr = None
        self.port_no = default_port
        self._termination: str = "\n"
        self._encoding: str = "utf-8"
        self.write_termination = None
        self.read_termination = None
        self.startup_delay = 0.0
        self.delay = None
        # seconds between two commands, for devices that miss one that comes too soon
        self.command_delay = 0.0
        self._next_command = 0.0
        self.timeout = None

        # We save all possible commands and settings in several dictionaries
        self.set_commands = {}  # e.g. a voltage that can be set
        self.read_commands = {}  # e.g. a voltage that can be read and return a value
        self.commands = {}  # e.g. a trigger command that does not return a value
        # names and types of the arguments of all commands
        self.command_arguments: dict[str, dict[str, Parameter]] = {}

        self.dummy_returns = {}
        # values set in dummy mode, in the units of the program; they are read
        # back without the post hooks, since the read command may differ from
        # the set command (e.g. set ON, read a status bitmask)
        self._dummy_set_values: dict[str, Any] = {}
        # parameters whose post hooks failed on the dummy_return, to log this once
        self._bad_dummy_return: set[str] = set()
        # values set in dummy mode, in the units of the instrument (after the pre
        # hooks), for blocks such as Ramp and for simulators
        self._dummy_sent: dict[str, Any] = {}
        # how a number from a block becomes the reply of the instrument
        self.dummy_replies: dict[str, str | Callable] = {}
        # the time of the simulation; the App replaces it in dummy mode
        self._clock: Clock = Clock()
        # what makes the instrument behave in dummy mode, see start_simulation
        self._simulator: Simulator | None = None
        # parameters on which the simulator or a block failed, to log this once
        self._bad_simulator: set[str] = set()
        # parameters whose blocks were checked for what they follow
        self._checked_blocks: set[str] = set()
        # generic faults in dummy mode: id -> (name, parameters, start time)
        self._generic_faults: dict[int, tuple[str, dict, float]] = {}
        # the values that frozen faults keep, by fault id
        self._frozen_values: dict[int, Any] = {}
        self._simulation_lock = threading.RLock()
        # values that a world of the App pushes, in the units of the instrument
        self._world_values: dict[str, Any] = {}

        # type, unit, limits, and choices of all parameters
        self.descriptions: dict[str, Parameter] = {}
        # parameters with arrays that the App gets without a copy
        self.shared_arrays: set[str] = set()
        # what went wrong with the last value or command from the App
        self.problem: tuple[Status, str] | None = None
        # parameters with a value of the wrong type, to log this only once
        self._wrong_type = set()

        # pictures and traces that are sent without a request
        self.streams: dict[str, Stream] = {}

        self.pre_hooks = {}
        self.post_hooks = {}

        # This can be set to a single command or list of commands
        # which will enable automatic checks using these commands to
        # see if the instrument is still online. For more complicated
        # checks, the user can also overwite check_connections()
        self.check_connection_commands: None | str | Iterable[str] = None

        self.parse_connection_addr()

    def parse_connection_addr(self) -> None:
        """Determine the connection protocol to be used.

        Currently pyvisa addresses are automatically recognised;
        everything else is assumed to be in the form of either an
        IP address or an IP address and a port number seperated by a
        ":". For these cases, sockets are automatically assumed. If
        modbus should be used, the user needs to overwrite this in the
        init function of the instrument driver.
        """
        if self.connection_addr == "None":
            return
        elif (
            self.connection_addr.startswith("ASRL")
            or self.connection_addr.startswith("GPIB")
            or self.connection_addr.startswith("PXI")
            or self.connection_addr.startswith("VISA")
            or self.connection_addr.startswith("TCPIP")
            or self.connection_addr.startswith("USB")
            or self.connection_addr.startswith("VXI")
        ):
            self.connection_type = Instrument.VISA
        else:
            self.connection_type = Instrument.SOCKET
            values = self.connection_addr.rsplit(":", 1)
            if len(values) == 1:
                self.ip_addr = values[0]
            elif len(values) == 2:
                self.ip_addr, self.port_no = values
            if self.port_no is None:
                raise ValueError(
                    f"{self.name}: the address '{self.connection_addr}' has no port, use "
                    "'<address>:<port>'"
                )
            self.port_no = int(self.port_no)

    def check_connection(self) -> bool:
        """Check if the instrument is reachable.

        The function runs the commands in `self.check_connection_commands`.

        Returns
        -------
        bool
           True if the instrument is reachable or no test have been done, False if not.
        """
        if not self._online:
            return False

        if self.check_connection_commands is None:
            return True
        if isinstance(self.check_connection_commands, str):
            self.query(self.check_connection_commands)
            return self._online
        if isinstance(self.check_connection_commands, list | tuple):
            for cmd in self.check_connection_commands:
                self.query(cmd)
            return self._online

    def add_parameter(
        self,
        parameter: str,
        read_command: str | Callable | None = None,
        set_command: str | Callable | None = None,
        pre_hooks: list | None = None,
        post_hooks: list | None = None,
        dummy_return: Any | None = None,
        dummy_reply: str | Callable | None = None,
        type: Any = None,  # noqa: A002
        unit: str = "",
        minimum: float | None = None,
        maximum: float | None = None,
        choices: Iterable | None = None,
        restore: bool = False,
        copy: bool = True,
    ) -> None:
        """Add a new parameter to the instrument.

        One has the option of initializing parameters without either a
        read_command or a set_command, but at least one must be specified. For
        reading and setting capability, one must specify both a read_command
        and a set_command.

        Parameters
        ----------
        parameter
           This parameter name must be unique and will be used within hardware control to
           access this setting.
        read_command
           The control characters that need to be sent to the instrument to read the parameter
        set_command
           The control characters that need to be sent to the instrument to set
           the parameter. This string can include '{}' to indicate where the set_value should
           be place in the control command.
        dummy_return
           What the instrument replies to the read command, or a function that
           returns it, used in dummy mode. The post hooks run on it as on a real
           reply. A value that is set in dummy mode is read back instead,
           without the post hooks. A block from ``hardware_control.simulation``,
           e.g. ``Ramp(follow="V_SET", rate=13) + Noise(0.1)``, computes a number
           in the units of the instrument from the values that were set.
        dummy_reply
           How the number of a block becomes the reply of the instrument: a
           format string such as ``"VAL:{}"``, or a function of the number.
           Without it the number is passed to the post hooks as it is.
        type
           The type of the value: float, int, bool, str, dict, or numpy.ndarray.
           A value that was read is converted to it after the post hooks. A
           value to set is converted before the pre hooks. Without a type the
           value is passed on as it is.
        unit
           The unit of the value, e.g. "V"
        minimum, maximum
           The smallest and the largest value that can be set, in the unit of
           this driver. Other values are rejected with an error in the log.
        choices
           The values that can be set, others are rejected
        restore
           If the App can set the last value again after a crash of the
           program. Don't use this for parameters that turn something on.
        copy
           If False, the App gets the memory of an array that was read, not a
           copy. This is faster for large arrays, but the driver must then
           create a new array for every read, and never change an old one.
        """
        if parameter in ["ONLINE", "IGNORE"]:
            logger.error(
                f"Parameter '{parameter}' is a special command and cannot be used in instrument {self.name}."
            )
            return

        if " " in parameter:
            logger.error(
                f"Parameter '{parameter}' uses a whitespace in its name. This is not allowed."
            )
            return

        if read_command is None and set_command is None:
            logger.error(
                f"Parameter '{parameter}' in instrument {self.name} must have at least one of read_command or set_command defined."
            )
            return

        if read_command is not None:
            if parameter in self.read_commands:
                logger.error(
                    f"A read command already exists for parameter '{parameter}' in instrument {self.name}."
                )
                return
            self.read_commands[parameter] = read_command

        try:
            description = Parameter(type, unit, minimum, maximum, choices, restore)
        except ValueError as e:
            logger.error(f"Parameter '{parameter}' in instrument {self.name}: {e}")
            description = Parameter()
        self.descriptions[parameter] = description
        if not copy:
            self.shared_arrays.add(parameter)

        if set_command is not None:
            if parameter in self.set_commands:
                logger.error(
                    f"A set command already exists for parameter '{parameter}' in instrument {self.name}."
                )
                return
            self.set_commands[parameter] = set_command

        if pre_hooks is not None:
            if parameter in self.pre_hooks:
                logger.error(
                    f"You have specified multiple pre-hooks for parameter '{parameter}' in instrument {self.name}. Please combine all pre-hooks for parameter '{parameter}' into a list."
                )
                return
            for hook in pre_hooks:
                self.add_pre_hook(parameter, hook)

        if post_hooks is not None:
            if parameter in self.post_hooks:
                logger.error(
                    f"You have specified multiple post-hooks for parameter '{parameter}' in instrument {self.name}. Please combine all post-hooks for parameter '{parameter}' into a list."
                )
                return
            for hook in post_hooks:
                self.add_post_hook(parameter, hook)

        if dummy_return is not None:
            if parameter in self.dummy_returns:
                logger.error(
                    f"Dummy return for parameter '{parameter}' already exists in instrument {self.name}."
                )
                return

            self.dummy_returns[parameter] = dummy_return
        if dummy_reply is not None:
            self.dummy_replies[parameter] = dummy_reply

    def add_command(
        self,
        command_name: str,
        command: str | Callable,
        arguments: dict[str, Any] | None = None,
    ) -> None:
        """Add a command to an instrument.

        Parameters
        ----------
        command_name
           The name to call it with
        command
           The text to send to the instrument, or a function
        arguments
           The names of the arguments and their types, for example
           ``{"channel": int, "voltage": Parameter(float, "V", maximum=5)}``. The
           arguments are checked before they are passed to the function in this
           order, or placed in the text at every ``{}``.
        """
        if command_name in self.commands:
            logger.error(
                f"Command {command_name} already exists in instrument {self.name}."
            )
            return
        self.commands[command_name] = command
        self.command_arguments[command_name] = {
            name: kind if isinstance(kind, Parameter) else Parameter(kind)
            for name, kind in (arguments or {}).items()
        }

    def add_stream(
        self,
        name: str,
        read: Callable[[], Any] | None = None,
        interval: float = 0.01,
        dummy_return: Any | None = None,
    ) -> None:
        """Add a stream for large data, such as pictures or traces.

        The data goes directly to the functions of
        :meth:`~hardware_control.base.App.App.on_data` and is not stored anywhere.

        Parameters
        ----------
        name
           The name of the stream
        read
           A function that returns the next array, or None if there is none yet. It is
           called again and again while the instrument is online and something uses the
           stream. Other requests are handled in between, so it must not wait for
           long. Leave it out if the driver calls :meth:`send_stream` itself, for
           example in a command or in its own thread.
        interval
           The shortest time between two calls of ``read`` in seconds. With 0 it is called
           as often as possible. If it then returns without waiting for the instrument,
           this keeps the computer busy and slows the program down.
        dummy_return
           An array, or a function that returns one, to send in dummy mode every
           ``interval``. A driver without ``read`` sends it every second.
        """
        if name in self.streams:
            logger.error(f"Stream '{name}' already exists in instrument {self.name}.")
            return
        self.streams[name] = Stream(name, read, interval, dummy_return)

    def _get_stream(self, name: str) -> Stream:
        if name not in self.streams:
            raise ValueError(f"'{self.name}' has no stream '{name}'")
        return self.streams[name]

    def is_stream_used(self, name: str) -> bool:
        """Return False if nothing needs the data, so that it need not be read."""
        return self._get_stream(name).is_used

    def send_stream(self, name: str, data: Any) -> None:
        """Send an array to all functions that use the stream.

        This can be called from any thread. It waits if a function wants every array and
        has not finished with the last ones.

        The array is not copied: create a new one each time, or send a copy.
        """
        stream = self._get_stream(name)
        for function in stream.functions:
            data = function(data)
            if data is None:
                return
        if isinstance(data, np.ndarray):
            # several functions get the same memory
            data = data.view()
            data.flags.writeable = False
        for receiver in stream.receivers:
            receiver.put(data)

    def on_data(self, stream: str, function: Callable[[Any], Any]) -> None:
        """Change or save the data of a stream before it is sent.

        The function runs in the program of the instrument, also if this is on another
        computer. So it can save the full data there, and only send a small part.

        Parameters
        ----------
        stream
           The name of the stream
        function
           A function that takes an array and returns what to send instead: a smaller
           array, another value such as the name of a file, or None for nothing. If there
           are several functions, each gets what the one before returned. It runs in the
           thread that sends the data, which is usually the one of the instrument.
        """
        used = self._get_stream(stream)
        where = f"stream '{stream}' of '{self.name}'"
        used.functions = (*used.functions, UserFunction(function, where))

    def report_problem(self, message: str, status: Status = Status.FAILED) -> None:
        """Log why a value was not set, or a command did not work.

        If the App asked for it, it gets this as the result. A driver can also raise
        an exception in the function for the parameter or command.
        """
        logger.error(f"{self.name}: {message}")
        if self.problem is None:
            self.problem = (status, message)

    def add_pre_hook(self, parameter: str, function: Callable) -> None:
        """Add a 'hook function' to be exectued prior to the setting of a parameter."""
        if parameter in self.pre_hooks:
            self.pre_hooks[parameter].append(function)
        else:
            self.pre_hooks[parameter] = [function]

    def add_post_hook(self, parameter: str, function: Callable) -> None:
        """Add a 'hook function' to be exectued after reading a parameter."""
        if parameter in self.post_hooks:
            self.post_hooks[parameter].append(function)
        else:
            self.post_hooks[parameter] = [function]

    def add_lookup(self, parameter: str, lookuptable: dict) -> None:
        """Add a pre- and a post-hook to convert values according to a lookup table.

        The lookup table will be used in the pre-hook, and an inverse of the
        lookup table will be created for the post-hook.
        """
        self.add_pre_hook(parameter, create_converter(lookuptable))

        inverse_lookuptable = {b: a for a, b in lookuptable.items()}
        self.add_post_hook(parameter, create_converter(inverse_lookuptable))

        # the lookup table knows what can be set
        description = self.descriptions.get(parameter)
        if description and description.type is str and not description.choices:
            self.descriptions[parameter] = replace(
                description, choices=tuple(lookuptable)
            )

    def list_parameters(self) -> tuple[list[str], list[str], list[str]]:
        """List all instrument commands, parameter read_commands, and parameter set_commands.

        This is mostly used so that the main app can know what commands are available.
        """
        return (
            list(self.read_commands.keys()) + ["ONLINE"],
            list(self.set_commands.keys()),
            list(self.commands.keys()),
        )

    def get_value(self, parameter: str):
        """Get the value of a parameter from the physical instrument.

        This function also handles the special cases of querying the
        _online and _dummy variable values.

        Note: User-defined functions in dummy mode should not return
        None, since None indicates that a parameter does not exist.
        """

        if parameter == "ONLINE":
            return self._online

        if self._dummy:
            return self._dummy_value(parameter)
        # talk to the instrument
        value = None
        if parameter in self.read_commands:
            if callable(self.read_commands[parameter]):
                value = self.read_commands[parameter]()
            else:
                value = self.query(self.read_commands[parameter])
        if parameter in self.post_hooks:
            hooks = self.post_hooks[parameter]
            value = call_hooks(hooks, value)

        return self._convert(parameter, value)

    def _dummy_value(self, parameter: str) -> Any:
        """The value of a parameter in dummy mode, with the active faults."""
        with self._simulation_lock:
            faults = list(self._generic_faults.items())
        if any(name == "not_responding" for _, (name, _, _) in faults):
            return None
        mine = [
            (fault_id, fault)
            for fault_id, fault in faults
            if fault[1].get("parameter") == parameter
        ]
        frozen = [fault_id for fault_id, fault in mine if fault[0] == "frozen"]
        with self._simulation_lock:
            for fault_id in frozen:
                if fault_id in self._frozen_values:
                    return self._frozen_values[fault_id]
        value = apply_value_faults(
            self._dummy_get(parameter),
            [fault for _, fault in mine],
            self._clock.now(),
        )
        with self._simulation_lock:
            for fault_id in frozen:
                # only while the fault is active; another thread may have cleared it
                if fault_id in self._generic_faults:
                    self._frozen_values[fault_id] = value
        return value

    def _dummy_get(self, parameter: str) -> Any:
        """The value of a parameter in dummy mode, without faults."""
        value = None
        with self._simulation_lock:
            world = self._world_values.get(parameter, NOT_SIMULATED)
        if world is not NOT_SIMULATED:
            return self._dummy_number(parameter, world)
        if self._simulator is not None:
            try:
                value = self._simulator.get(parameter, self._clock.now())
            except Exception as e:
                if parameter not in self._bad_simulator:
                    self._bad_simulator.add(parameter)
                    logger.exception(
                        f"{self.name}: the simulator failed on '{parameter}': {e}"
                    )
                return None
            if value is not NOT_SIMULATED:
                return self._dummy_number(parameter, value)
            value = None
        if parameter in self._dummy_set_values:
            return self._convert(parameter, self._dummy_set_values[parameter])
        if parameter in self.dummy_returns:
            value = self.dummy_returns[parameter]
            if isinstance(value, Block):
                value = self._block_value(parameter, value)
                if value is None:
                    return None
            elif callable(value):
                value = value()
                if value is None:
                    logger.error("User-defined function for dummy mode returned None.")
        else:
            logger.error(
                f"When calling 'Instrument.get_value': User requested parameter '{parameter}' in instrument '{self.name}' in dummy mode, but no dummy return was defined."
            )
        if value is not None and parameter in self.post_hooks:
            value = self._dummy_post_hooks(parameter, value)
        return self._convert(parameter, value)

    def _dummy_number(self, parameter: str, value: Any) -> Any:
        """A value of a simulator or a world through dummy_reply and the post hooks."""
        value = self._dummy_reply(parameter, value)
        if value is not None and parameter in self.post_hooks:
            value = self._dummy_post_hooks(parameter, value)
        return self._convert(parameter, value)

    def set_world_values(self, values: dict[str, Any], replace: bool = False) -> None:
        """Read these values in dummy mode, in the units of the instrument.

        A world of the App pushes them. They come before the simulator, and
        they go through ``dummy_reply``, the post hooks, and the faults like
        a value of the simulator. Other parameters keep their values, or, with
        ``replace``, go back to their own values.
        """
        with self._simulation_lock:
            if replace:
                self._world_values.clear()
            self._world_values.update(values)

    def clear_world_values(self) -> None:
        """Forget the values of :meth:`set_world_values`."""
        with self._simulation_lock:
            self._world_values.clear()

    def start_simulation(
        self,
        clock: Clock,
        simulator: type[Simulator] | None = None,
        **settings: Any,
    ) -> None:
        """Use ``clock`` and start the simulator of the instrument; dummy mode only.

        ``simulator`` replaces the class attribute :attr:`simulator`, and
        ``settings`` change the settings of the simulator.
        """
        if not self._dummy:
            raise RuntimeError(f"{self.name}: a simulation runs only in dummy mode")
        self._clock = clock
        simulator = simulator or self.simulator
        if simulator is not None:
            clash = set(simulator.faults) & set(GENERIC_FAULTS)
            if clash:
                raise ValueError(
                    f"{simulator.__name__}: the fault {sorted(clash)[0]!r} is one "
                    "that every instrument has"
                )
        self._simulator = simulator(self, **settings) if simulator else None
        self._bad_simulator.clear()

    def simulation_faults(self) -> dict[str, Fault]:
        """The faults this instrument offers in dummy mode, generic ones first."""
        read = sorted(set(self.read_commands) | set(self.dummy_returns))
        settable = sorted(self.set_commands)
        faults = {}
        for name, fault in GENERIC_FAULTS.items():
            if "parameter" in fault.parameters:
                choices = settable if name == "refuse_set" else read
                fault = Fault(
                    fault.description, **{**fault.parameters, "parameter": choices}
                )
            faults[name] = fault
        if self._simulator is not None:
            faults.update(self._simulator.faults)
        return faults

    def trigger_fault(
        self, fault_id: int, name: str, params: dict[str, Any], now: float
    ) -> None:
        """Start a fault in dummy mode; ValueError if it or its parameters are wrong."""
        if not self._dummy:
            raise RuntimeError(f"{self.name}: faults exist only in dummy mode")
        faults = self.simulation_faults()
        if name not in faults:
            raise ValueError(
                f"{self.name} has no fault {name!r}; it has {list(faults)}"
            )
        if name in GENERIC_FAULTS:
            params = faults[name].check(params)
            with self._simulation_lock:
                self._generic_faults[fault_id] = (name, params, now)
            return
        self._simulator.trigger(fault_id, name, params, now)

    def clear_fault(self, fault_id: int, now: float) -> None:
        """Stop a fault that :meth:`trigger_fault` started."""
        with self._simulation_lock:
            self._frozen_values.pop(fault_id, None)
            if self._generic_faults.pop(fault_id, None) is not None:
                return
        if self._simulator is not None:
            self._simulator.clear(fault_id, now)

    def active_faults(self) -> dict[int, tuple[str, dict]]:
        """The faults that are active now, by id: (name, parameters)."""
        with self._simulation_lock:
            active = {
                fault_id: (name, params)
                for fault_id, (name, params, _start) in self._generic_faults.items()
            }
        if self._simulator is not None:
            with self._simulator.lock:
                active.update(self._simulator.active)
        return active

    def _has_fault(self, name: str, parameter: str | None = None) -> bool:
        """Whether a generic fault is active, for ``parameter`` if given."""
        with self._simulation_lock:
            return any(
                fault == name
                and (parameter is None or params.get("parameter") == parameter)
                for fault, params, _start in self._generic_faults.values()
            )

    def _block_value(self, parameter: str, block: Block) -> Any:
        """The reply from the block of a parameter, or None if the block fails."""
        if parameter not in self._checked_blocks:
            self._checked_blocks.add(parameter)
            unknown = sorted(block.follows() - set(self.set_commands))
            if unknown:
                logger.error(
                    f"{self.name}: the dummy_return of '{parameter}' follows "
                    f"'{unknown[0]}', which cannot be set"
                )
        try:
            return self._dummy_reply(parameter, block.value(self, self._clock.now()))
        except Exception as e:
            self._report_bad_block(parameter, e)
            return None

    def _report_bad_block(self, parameter: str, error: Exception) -> None:
        """Log once that the block of a parameter failed."""
        if parameter in self._bad_simulator:
            return
        self._bad_simulator.add(parameter)
        logger.error(
            f"{self.name}: the dummy_return of '{parameter}' failed: "
            f"{type(error).__name__}: {error}"
        )

    def _dummy_reply(self, parameter: str, value: float) -> Any:
        """Turn the number of a block into the reply of the instrument."""
        reply = self.dummy_replies.get(parameter)
        if reply is None:
            return value
        if callable(reply):
            return reply(value)
        return reply.format(value)

    def _dummy_post_hooks(self, parameter: str, reply: Any) -> Any:
        """Run the post hooks on a dummy_return, as on a reply of the instrument.

        A dummy_return that the hooks cannot handle, e.g. a value that was
        already parsed, gives None and an error in the log, once. A hook can
        refuse it by raising or by returning None, e.g. a lookup table.
        """
        try:
            value, stopped_by = call_hooks_traced(self.post_hooks[parameter], reply)
        except Exception as e:
            self._report_bad_dummy_return(parameter, reply, str(e))
            return None
        if value is None:
            name = getattr(stopped_by, "__qualname__", repr(stopped_by))
            self._report_bad_dummy_return(parameter, reply, f"{name} returned None")
            return None
        self._bad_dummy_return.discard(parameter)
        return value

    def _report_bad_dummy_return(self, parameter: str, reply: Any, why: str) -> None:
        """Log once that the post hooks of a parameter refused its dummy_return."""
        if parameter in self._bad_dummy_return:
            return
        logger.error(
            f"{self.name}: the post hooks of '{parameter}' failed on its "
            f"dummy_return {reply!r}: {why}. dummy_return must be what the "
            "instrument replies."
        )
        self._bad_dummy_return.add(parameter)

    def _convert(self, parameter: str, value: Any) -> Any:
        """Convert a value to the type of the parameter.

        If this is not possible the value is None, which means unknown. This is
        logged once, until there is a correct value again.
        """
        if value is None or parameter not in self.descriptions:
            return value
        description = self.descriptions[parameter]
        try:
            if isinstance(value, str):
                # e.g. the end of a line
                value = value.strip()
                if not value and description.type is None:
                    raise ValueError("it is empty")
            value = description.convert(value)
        except (ValueError, TypeError) as e:
            if parameter not in self._wrong_type:
                logger.error(f"{self.name}: wrong value for {parameter}: {e}")
                self._wrong_type.add(parameter)
            return None
        self._wrong_type.discard(parameter)
        return value

    def is_unknown(self, parameter: str) -> bool:
        """Return True if the last value that was read had the wrong type."""
        return parameter in self._wrong_type

    def __getitem__(self, parameter: str):
        """Allow values to be easily accessed.

        Example Usage:
        b = certain_instrument()
        volts = b['voltage']
        """

        if parameter == "_dummy":
            print("User program potentially did not call super().__init__()")

        val = self.get_value(parameter)
        if val is not None:
            return val
        logger.error(
            f"When calling 'Instrument.__getitem__': '{parameter}' not available in instrument '{self.name}'"
        )

    def __getattr__(self, parameter: str):
        """Allow values to be easily accessed.

        Example Usage:
        b = certain_instrument()
        volts = b.voltage

        Note: __getattr__ is only called when normal attribute lookup fails.
        Because it calls get_value(), which accesses self._dummy and
        self.read_commands, be careful not to trigger attribute access on
        those names before super().__init__() has been called in a subclass,
        or this will recurse. The _dummy sentinel check below is a guard for
        that case.
        """
        val = self.get_value(parameter)
        if val is not None:
            return val

        logger.error(
            f"When calling 'Instrument.__getattr__': '{parameter}' not available in instrument '{self.name}'"
        )

    def set_value(self, parameter: str, value) -> None:
        """Set a parameter.

        The value is converted to the type of the parameter and compared with
        its limits and choices. Then all pre-hooks of the parameter are called.
        """
        if parameter in self.set_commands:
            if self._dummy and self._generic_faults:
                if self._has_fault("not_responding"):
                    self.report_problem(
                        f"{parameter} was not set: the instrument does not answer "
                        "(simulated fault)"
                    )
                    return
                if self._has_fault("refuse_set", parameter):
                    self.report_problem(
                        f"{parameter} was not set: refused (simulated fault)",
                        status=Status.REJECTED,
                    )
                    return
            try:
                value = self.descriptions[parameter].check(value)
            except ValueError as e:
                self.report_problem(
                    f"{parameter} was not set: {e}", status=Status.REJECTED
                )
                return
            checked = value
            if parameter in self.pre_hooks:
                hooks = self.pre_hooks[parameter]
                converted = call_hooks(hooks, value)
                if converted is None:
                    self.report_problem(
                        f"{parameter} was not set: the driver does not allow {value}",
                        status=Status.REJECTED,
                    )
                value = converted
            if value is None:
                return
            if callable(self.set_commands[parameter]):
                self.set_commands[parameter](value)
            else:
                self.write(self.set_commands[parameter].format(value))
            if self._dummy:
                self._dummy_send(parameter, value, checked)
            return
        self.report_problem(
            f"When calling 'Instrument.set_value': '{parameter}' not available in instrument '{self.name}'",
            status=Status.REJECTED,
        )

    def _dummy_send(self, parameter: str, sent: Any, checked: Any) -> None:
        """Keep a value that was set in dummy mode, as the instrument would."""
        now = self._clock.now()
        for name, block in self.dummy_returns.items():
            if isinstance(block, Block):
                # blocks catch up with the old value before they follow the new one
                try:
                    block.advance(self, now)
                except Exception as e:
                    self._report_bad_block(name, e)
        self._dummy_sent[parameter] = sent
        if self._simulator is not None:
            try:
                if self._simulator.set(parameter, sent, now):
                    return
            except Exception as e:
                logger.exception(
                    f"{self.name}: the simulator failed on setting '{parameter}': {e}"
                )
        own = self.dummy_returns.get(parameter)
        if not callable(own) and not isinstance(own, Block):
            # read this value from now on, as with a real instrument
            self._dummy_set_values[parameter] = checked

    def warn_if_above_limit(self, parameter: str, limit: float) -> None:
        """Log a warning if the present value of ``parameter`` is above a new limit.

        For drivers that keep a limit in software: a new limit only applies
        to later sets and does not change the output.
        """
        if self._dummy or not self._online:
            return
        try:
            present = float(self.get_value(parameter))
        except (TypeError, ValueError):
            return
        if abs(present) > abs(limit):
            logger.warning(
                f"{self.name}: {parameter} is {present}, above the new limit of {limit}. The output is not changed."
            )

    def __setitem__(self, parameter, value) -> None:
        """Allow values to be easily set.

        Example Usage:
        b = certain_instrument()
        b['voltage'] = 10
        """
        self.set_value(parameter, value)

    def __setattr__(self, parameter: str, value) -> None:
        """Allow values to be easily set.

        Example Usage:
        b = certain_instrument()
        b.voltage = 10
        """
        # Need to check if 'set_commands' is in self.__dict__ to avoid an infinite loop
        if (
            "set_commands" in self.__dict__
            and "pre_hooks" in self.__dict__
            and "post_hooks" in self.__dict__
            and parameter in self.set_commands
        ):
            # don't also store the value here, a later read would return it
            # instead of asking the instrument
            self.set_value(parameter, value)
            return
        super().__setattr__(parameter, value)

    def command(self, command_name: str, *arguments) -> None:
        """Execute an instrument command.

        Example Usage:
        b = certain_instrument()
        b.command('trigger')
        b.command('move', 10.5)
        """
        if command_name in self.commands:
            try:
                arguments = check_arguments(
                    self.command_arguments.get(command_name, {}), arguments
                )
            except ValueError as e:
                self.report_problem(
                    f"{command_name} was not called: {e}", status=Status.REJECTED
                )
                return
            if self._dummy:
                if self._generic_faults and self._has_fault("not_responding"):
                    self.report_problem(
                        f"{command_name} was not called: the instrument does not "
                        "answer (simulated fault)"
                    )
                    return
                if self._simulator is not None:
                    try:
                        self._simulator.call(
                            command_name, tuple(arguments), self._clock.now()
                        )
                    except Exception as e:
                        logger.exception(
                            f"{self.name}: the simulator failed on '{command_name}': {e}"
                        )
                logger.debug(
                    f"{self.name}: Would call {command_name} -> {self.commands[command_name]}"
                )
                return
            command = self.commands[command_name]
            if callable(command):
                command(*arguments)
            else:
                # without arguments the text can have { and } in it
                self.write(command.format(*arguments) if arguments else command)
            return

        self.report_problem(
            f"When calling 'command': {command_name} not available in instrument {self.name}",
            status=Status.REJECTED,
        )

    def close(self) -> None:
        """Close connection to the instrument."""
        if self._dummy:
            logger.debug(f"{self.name}: Dummy connection closed.")
            return

        if self.device is None:
            logger.debug(f"{self.name}: Called close with no device defined.")
            return

        self.device.close()

    def cleanup_connection(self) -> None:
        """Clean up connection resources.

        Called when connection is lost or before reconnecting.
        Override this for custom cleanup logic (e.g., custom device types).

        Default implementation calls self.device.close() and sets device to None.
        """
        if self.device is not None:
            try:
                self.device.close()
                logger.debug(f"{self.name}: closed device connection")
            except Exception as e:
                logger.debug(f"{self.name}: error closing device: {e}")
            self.device = None

    def establish_connection(self) -> bool:
        """Establish connection to the instrument.

        Override this method for custom connection logic.

        This method should:
        - Create self.device
        - Configure the connection (termination, timeout, etc.)
        - Return True on success, False on failure

        This method does NOT need to:
        - Check if already online (handled by try_connect)
        - Set self._online (handled by try_connect)
        - Close old connections (handled by cleanup_connection)
        - Send initialization commands (use on_connect for that)

        Note: always call try_connect to establish a connection to the
        instrument and do not call this function directly.

        Returns
        -------
        bool
            True if connection established successfully, False otherwise
        """
        if self.connection_type == Instrument.VISA:
            try:
                self.rm = pyvisa.ResourceManager(self.pyvisa_backend)
                self.device = self.rm.open_resource(self.connection_addr)
                self.device.read_termination = (
                    self._termination
                    if not self.read_termination
                    else self.read_termination
                )
                self.device.write_termination = (
                    self._termination
                    if not self.write_termination
                    else self.write_termination
                )
                if self.timeout:
                    self.device.timeout = self.timeout
                logger.debug(
                    f"opened pyvisa connection to {self.name} at {self.connection_addr}"
                )
                return True
            except Exception as e:
                logger.error(
                    f"\t({self.name}) received the following error connecting with visa: {e}."
                )
                return False

        elif self.connection_type == Instrument.SOCKET:
            try:
                self.device = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self.device.settimeout(2)
                self.device.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 0)
                self.device.connect((self.ip_addr, int(self.port_no)))
                logger.debug(
                    f"opened socket connection to {self.name} at {self.ip_addr}:{self.port_no}"
                )
                return True
            except Exception as e:
                logger.error(
                    f"\t({self.name}) received the following error connecting with sockets: {e}."
                )
                return False

        elif self.connection_type == Instrument.MODBUS:
            try:
                self.device = ModbusClient(host=self.connection_addr)
                if self.device.connect():
                    logger.debug(
                        f"opened modbus connection to {self.name} at {self.connection_addr}"
                    )
                    return True
                return False
            except Exception as e:
                logger.error(
                    f"\t({self.name}) received the following error connecting with modbus: {e}."
                )
                return False

        return False

    def on_connect(self) -> None:
        """Called after successful connection and verification.

        Override this method to send initialization commands to the instrument
        after the connection has been established and verified.

        This is called AFTER establish_connection() succeeds and AFTER
        check_connection() verifies the connection works, but BEFORE
        try_connect() returns True.

        Use this to:
        - Send initialization commands to the instrument
        - Configure instrument settings
        - Query instrument state
        - Set up instrument modes

        This method does NOT need to:
        - Create self.device (done in establish_connection)
        - Set self._online (handled by try_connect)
        - Handle connection errors (handled by try_connect)

        Example
        -------
        >>> def on_connect(self):
        >>> # Configure laser after connection
        >>>     self.device.enable_power_control_mode()
        >>>     self.device.set_startup_mode("safe")
        """
        pass  # Default: do nothing

    @handle_connection_error
    def try_connect(self) -> bool:
        """Try to connect to the instrument using the template method pattern.

        DEPRECATED: Do not override this method. Override establish_connection()
        and cleanup_connection() instead.

        This method manages the connection lifecycle:
        - Handles dummy mode
        - Checks if already online and verifies connection
        - Cleans up lost connections
        - Calls establish_connection() to create new connections
        - Verifies successful connections
        - Calls on_connect() after successful connection

        Returns
        -------
        bool
            True if instrument is online, False otherwise
        """
        if self._dummy and self._generic_faults and self._has_fault("offline"):
            self._online = False
            return False

        # Check if this method has been overridden in a subclass
        # If so, call the overridden version for backward compatibility
        if type(self).try_connect is not Instrument.try_connect:
            # Get the actual method from the subclass (may or may not be decorated)
            subclass_method = type(self).try_connect
            # Try to get the unwrapped version to avoid double error handling
            # If not available (not decorated), just call it directly
            unwrapped = getattr(subclass_method, "__wrapped__", subclass_method)
            return unwrapped(self)

        # === New template method implementation ===

        # Handle dummy mode
        if self._dummy:
            if self._online:
                return True
            logger.debug(f"{self.name}: creating dummy connection.")
            self._online = True
            return True

        # Already online? Verify connection still works
        if self._online:
            if self.check_connection():
                return True
            # Connection lost - cleanup before retrying
            logger.debug(f"{self.name}: connection lost, cleaning up")
            self.cleanup_connection()
            self._online = False

        # Try to establish new connection
        logger.debug(f"{self.name}: trying to connect")

        try:
            success = self.establish_connection()
        except Exception as e:
            logger.error(f"{self.name}: connection attempt failed: {e}")
            self.cleanup_connection()
            self._online = False
            return False

        if not success:
            logger.debug(f"{self.name} is offline")
            self.cleanup_connection()
            self._online = False
            return False

        # Connection established, set online flag
        self._online = True

        # Wait for instrument to be ready
        time.sleep(self.startup_delay)

        # Verify connection actually works
        if not self.check_connection():
            logger.debug(f"{self.name}: connection check failed after establishing")
            self.cleanup_connection()
            self._online = False
            return False

        # Call post-connection hook for initialization
        try:
            self.on_connect()
        except Exception as e:
            logger.error(f"{self.name}: on_connect() failed: {e}")
            self.cleanup_connection()
            self._online = False
            return False

        return True

    def config_serial(
        self,
        baud_rate: int | None = None,
        stop_bits: StopBits | None = None,
        data_bits: int | None = None,
        parity: int | None = None,
    ) -> None:
        """Configure a serial port."""
        if self.device is None:
            logger.error(f"No visa device for '{self.name}'")
            self._online = False
            return
        if self.connection_type == Instrument.VISA:
            self.device.encoding = "ascii"
            if baud_rate:
                self.device.baud_rate = baud_rate
            if stop_bits:
                self.device.stop_bits = stop_bits
            if data_bits:
                self.device.data_bits = data_bits
            if parity:
                self.device.parity = parity

    @ensure_online
    @handle_communication_error
    def write(self, command: str) -> None:
        """Write a command directly to the insturment."""
        if self._dummy:
            logger.debug(f"{self.name} sending write command {command}")
            return

        try:
            logger.debug(f"write: '{command}' to '{self.name}'")
            self._wait_for_device()
            if self.connection_type == Instrument.VISA:
                self.device.write(command)
                return
            if self.connection_type == Instrument.SOCKET:
                self.device.sendall(bytes(command + self._termination, self._encoding))
                return
            if self.connection_type == Instrument.MODBUS:
                # modbus commands must be formatted in the following way:
                # command:address:value:unit, e.g. 4 colon separated values
                # since we are getting a string, we will parse the 'value' using json
                # back into a python object
                command, address, value, unit = command.split(":")

                address = int(address)
                value = json.loads(value)
                unit = int(unit)

                if command == "write_coil":
                    reply = self.device.write_coil(
                        address=address, value=value, device_id=unit
                    )
                elif command == "write_registers":
                    reply = self.device.write_registers(
                        address=address, values=value, device_id=unit
                    )
                else:
                    self.report_problem(
                        f"modbus command for {command} currently not implemented for instrument '{self.name}'"
                    )
                    return
                if reply.isError():
                    self.report_problem(f"'{self.name}' rejected {command}: {reply}")
        except Exception:
            logger.error(f"Write {command} failed in {self.name}", exc_info=True)
            self._online = False
            return

    @staticmethod
    def _recvall(sock):
        BUFF_SIZE = 4096  # 4 KiB
        data = b""
        while True:
            part = sock.recv(BUFF_SIZE)
            if not part:
                raise ConnectionError("the instrument closed the connection")
            data += part
            if part.endswith(b"\n"):
                break
        return data

    def _wait_for_device(self) -> None:
        """Wait until ``command_delay`` has passed since the last command."""
        if self.command_delay > 0:
            time.sleep(max(0.0, self._next_command - time.monotonic()))
            self._next_command = time.monotonic() + self.command_delay

    def query_serial(self, command, delay):
        self.device.write(command)
        time.sleep(delay)
        reply = self.device.read(
            termination=(self.read_termination or self._termination)
        )
        return reply

    @ensure_online
    @handle_communication_error
    def query(self, command: str, delay: float | None = None):
        """Query the insturment directly."""
        if self._dummy:
            logger.debug(f"'{self.name}' sending query command '{command}'")
            return

        try:
            logger.debug(f"'{self.name}' sending query command '{command}'")
            self._wait_for_device()
            if self.connection_type == Instrument.VISA:
                if self.delay is not None:
                    inst_delay = self.delay
                else:
                    inst_delay = 0.0

                if delay is not None:
                    inst_delay = delay
                reply = self.query_serial(command, inst_delay)

            elif self.connection_type == Instrument.SOCKET:
                self.device.sendall(bytes(command + self._termination, self._encoding))
                reply_bytes = Instrument._recvall(self.device)
                reply = str(reply_bytes)
                reply = reply[2 : len(reply) - 1 - 2 * len(self._termination)]
                logger.debug(f'\t{self.name}< "{command}"')
            elif self.connection_type == Instrument.MODBUS:
                # modbus commands must be formatted in the following way:
                # command:address:nr_bytes:unit, e.g. 4 colon separated values
                command, address, nr, unit = command.split(":")
                address = int(address)
                nr = int(nr)
                unit = int(unit)
                if command == "read_input_registers":
                    reply = self.device.read_input_registers(
                        count=nr, address=address, device_id=unit
                    )
                else:
                    logger.error(
                        f"modbus command for {command} currently not implemented for instrument '{self.name}'"
                    )
                    return None
                if reply.isError():
                    logger.error(f"'{self.name}' rejected {command}: {reply}")
                    return None

            return reply
        except Exception as e:
            logger.error(f"Query {command} failed in {self.name}", exc_info=True)
            self._online = False
            return None
