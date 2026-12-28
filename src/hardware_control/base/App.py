"""The App: keeps the latest values of all instruments and passes on new ones."""

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import wraps
import ast
import inspect
import itertools
import json
import logging
import math
import os
from pathlib import Path
import platform
import re
import reprlib
import secrets
import sys
import tempfile
import threading
import time
from typing import Any
import datetime
from importlib.metadata import PackageNotFoundError, version

from platformdirs import user_cache_dir
from PyQt6 import sip
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QTimer
import psutil
from setproctitle import setproctitle
import zmq

from . import storage
from .Dataset import Dataset
from . import messages
from .Instrument import Instrument
from .messages import (
    Answer,
    Command,
    Data,
    FromInstrument,
    FromRemote,
    Get,
    Message,
    MessageError,
    Set,
)
from .parameter import check_arguments, is_change, Parameter, to_json, to_number
from .result import Result, Status
from .stream import MODES, RemoteStream, Stream, ask_remote_streams
from .stream_receivers import FunctionReceiver, GuiReceiver, ThreadReceiver
from .ZMQAdapter import ZMQAdapter
from .ZMQRemoteAdapter import ZMQRemoteAdapter
from ..simulation.app_simulation import WORLD, AppSimulation, SimulationError
from .hooks import (
    call_hooks,
    call_hooks_traced,
    compares_with_text,
    keeps_unit,
    list_hook_names,
)
from .alarm import Alarm
from .alarm_manager import AlarmManager
from .config import default_app_name, history_config, safe_filename
from .error_handling import handle_file_operation
from .remote_access import AccessMode, RemoteAccess
from .restore import OUTPUT_SWITCH, Setting, SettingsRestore
from .storage.target import History, Writer

logger = logging.getLogger(__name__)

try:
    VERSION = version("hardware-control")
except PackageNotFoundError:
    VERSION = "unknown"


# seconds until a value or command without an answer is reported
ANSWER_TIMEOUT = 30.0
# seconds that other programs wait for the result of a value or command
REPLY_TIMEOUT = 5.0
# requests of hc-query and hc-mcp for the simulation; dummy mode and full access only
SIMULATION_COMMANDS = (
    "list_faults",
    "trigger_fault",
    "clear_faults",
    "get_simulation",
    "set_simulation",
)

# milliseconds between two checks for streams of remote instruments
REMOTE_STREAM_INTERVAL = 15
# names that an instrument cannot have, with the reason
RESERVED_NAMES = {
    WORLD: "the name of the world of the simulation",
    "time": "the name of the column of the times in a dataset",
}
# seconds to save what is still waiting when the App is closed
STREAM_FINISH_TIME = 60.0
# the status that other programs get
WAITING = "waiting"
REPLY_STATUS = {
    Status.DONE: "success",
    Status.REJECTED: "error",
    Status.FAILED: "error",
    Status.NO_ANSWER: "error",
}


@dataclass
class Request:
    """A value or command that an instrument has not answered yet."""

    result: Result
    on_result: Callable[[Result], Any] | None
    deadline: float
    # only for values, to restore them after a crash
    setting: Setting | None = None


def log_exception(kind, value, traceback) -> None:
    """Log an exception that nothing handled, and go on.

    Without a hook of its own in ``sys.excepthook``, PyQt6 ends the program for
    an exception in a slot, a timer or a hook, and leaves the outputs of the
    instruments as they are.
    """
    if issubclass(kind, Exception):
        logger.critical("Unhandled exception", exc_info=(kind, value, traceback))
    sys.__excepthook__(kind, value, traceback)


def settings_order(settings: dict) -> list[str]:
    """The parameters in the order to set them.

    What turns an output off comes first and what turns one on comes last, when
    the voltages and limits are set.
    """

    def rank(parameter: str) -> int:
        if not OUTPUT_SWITCH.search(parameter):
            return 1
        value = str(settings[parameter]).strip().lower()
        return 0 if value in ("0", "0.0", "off", "false") else 2

    return sorted(settings, key=rank)


def report_unknown(f: Callable, args: tuple, kwargs: dict, message: str) -> None:
    """Log that something does not exist, or tell the function in ``on_result``."""
    try:
        given = inspect.signature(f).bind_partial(*args, **kwargs).arguments
    except TypeError:
        given = {}
    on_result = given.get("on_result")
    if on_result is None:
        logger.error(message)
        return
    name = given.get("parameter", given.get("command", ""))
    value = given.get("value", list(given.get("args", ())))
    result = Result(given["instrument"], name, value, Status.REJECTED, message)
    given["self"]._report(result, on_result)


def ensure_instrument_exists(f):
    """Error check to make sure that an instrument exists in the app.

    This decorator assumes that the first argument of the decorated function
    is the app class and the second argument is the instrument name.
    """

    @wraps(f)
    def wrapped(*args, **kwargs):
        self = args[0]
        instrument = args[1]

        if instrument not in self._data:
            message = f"Cannot find instrument '{instrument}' in {f.__name__} in app"
            report_unknown(f, args, kwargs, message)
            return

        return f(*args, **kwargs)

    return wrapped


def ensure_parameter_and_instrument_exists(f):
    """Error check to make sure that a parameter/command exists in the app.

    This decorator assumes that the first argument of the decorated function
    is the app class, the second argument is the instrument name, and the
    third is the parameter name.
    """

    @wraps(f)
    def wrapped(*args, **kwargs):
        self = args[0]
        instrument = args[1]
        parameter = args[2]

        if instrument not in self._data:
            message = f"Cannot find instrument '{instrument}'  in {f.__name__} in app"
            report_unknown(f, args, kwargs, message)
            return

        if not self.is_parameter(instrument, parameter):
            message = (
                f"Cannot find parameter/command '{parameter}' for instrument"
                f" '{instrument}' in {f.__name__} in app"
            )
            report_unknown(f, args, kwargs, message)
            return

        return f(*args, **kwargs)

    return wrapped


class App(QApplication):
    """The center of a program: it knows all instruments and their latest values.

    Each instrument runs in a thread of its own and sends its values to the App. The App
    keeps the latest ones, checks the alarms, and tells the widgets. Widgets and your own
    functions only talk to the App and never wait for an instrument.

    Usually :class:`~hardware_control.base.HCMainWindow.HCMainWindow` creates the App, and
    you use it as ``self.app``::

        app.add_instrument(hc.instruments.Keysight_36300("supply", "192.168.0.3:5025"))
        app.set_name("supply", "CH1_V_SET", "Heater voltage")
        app.set_limits("supply", "CH1_V_SET", maximum=12)

        # each time the instrument comes online
        app.on_online(
            "supply", lambda: app.set_instrument_parameter("supply", "CH1_V_SET", 5)
        )
        # each time a value changes
        app.on_change("supply", "CH1_V_OUT", lambda volts: print(f"now {volts} V"))

    .. rubric:: The most important functions

    .. list-table::
       :widths: 30 70

       * - Instruments
         - :meth:`add_instrument`, :meth:`add_remote_instrument`,
           :meth:`add_virtual_instrument`, :meth:`list_instruments`, :meth:`is_online`
       * - Values and commands
         - :meth:`get_instrument_parameter`, :meth:`set_instrument_parameter`,
           :meth:`call_instrument_command`, :meth:`update_virtual_instrument_parameter`
       * - Names, units, limits
         - :meth:`set_name`, :meth:`get_unit`, :meth:`set_limits`
       * - Your own functions
         - :meth:`on_online`, :meth:`on_offline`, :meth:`on_change`, :meth:`on_data`,
           :meth:`add_hook`
       * - Data and settings
         - :meth:`add_dataset`, :meth:`save_settings`, :meth:`add_load_settings_hook`
       * - Regular updates
         - :meth:`add_auto_update_instrument_parameter`, :meth:`add_continuous_command`

    Alarms are in ``app.alarm_manager``, see
    :class:`~hardware_control.base.alarm_manager.AlarmManager`.

    Parameters
    ----------
    ipaddress
        The address for programs that ask this one for values, by default only from this
        computer
    dummy
        Simulate all instruments, so that the program runs without any hardware
    app_name
        The name of the program for ``hc-query`` and ``hc-mcp``, and for the folder
        in which its data is saved
    """

    # remote requests that change something, needing the full access mode
    WRITE_COMMANDS = ("set_parameters", "call_commands")
    SIMULATION_COMMANDS = SIMULATION_COMMANDS

    def __init__(
        self, ipaddress=None, dummy: bool = False, app_name: str | None = None
    ) -> None:
        # QApplication can take a list of strings, e.g. from sys.argv
        # we currently don't use this
        super().__init__([])

        if sys.excepthook is sys.__excepthook__:  # keep one of the program
            sys.excepthook = log_exception

        self.threads = []
        self.stop_threads_event = threading.Event()
        self._data = {}
        self.zmq_subscribers = {}
        # last ONLINE value reported by every instrument, before any hooks
        self._online_states = {}
        # when the last message of every instrument arrived (monotonic time)
        self.last_messages: dict[str, float] = {}
        self._create_user_settings()
        # instruments with messages that we cannot read, to log this only once
        self._unreadable: set[str] = set()
        # Values and commands without an answer yet, by their number. The first
        # number is random, so that an answer for an earlier App is not for us.
        self._numbers = itertools.count(secrets.randbits(48) + 1)
        self._requests: dict[int, Request] = {}
        # replies to other programs that wait for a result
        self._waiting_replies: list[tuple[list, dict, float]] = []
        # True while handling a value that was read from an instrument
        self._handling_value = False
        # instruments that run in another program, by name
        self._remote_instruments = {}
        # remote instruments that never connected, so that we don't know their
        # parameters yet, with functions to call once we do
        self._unknown_parameters = {}
        self.birth_time = datetime.datetime.now(datetime.UTC)
        self.computer = platform.system()
        # Set app name for IPC registry
        self.app_name = app_name or f"app_{os.getpid()}"
        # for tools that list processes, e.g. ps
        setproctitle(f"hardware-control-{app_name or default_app_name()}")

        self.alarm_manager = AlarmManager(app=self)
        self.alarm_manager.alarm_triggered.connect(self._show_alarm)
        self.alarm_manager.alarm_cleared.connect(self._show_alarm)

        # what other programs are allowed to do, off unless saved otherwise
        self.remote_access = RemoteAccess(self.app_name)

        # publisher that announces commands for instruments
        if ipaddress is None:
            self.ipaddress = "127.0.0.1"
        else:
            self.ipaddress = ipaddress
        self.zmq_context = zmq.Context()
        # don't wait for messages that nobody receives when closing the app
        self.zmq_context.linger = 0
        # To talk to the instruments in this program. They are reached directly, so
        # that large arrays don't need to be copied. Each remote instrument has its
        # own connection.
        self.zmq_publisher = self.zmq_context.socket(zmq.PUB)
        self.zmq_local_address = "inproc://app"
        self.zmq_publisher.bind(self.zmq_local_address)
        # to handle queries from other programs
        self.zmq_info = self.zmq_context.socket(zmq.REP)
        port = self.zmq_info.bind_to_random_port(f"tcp://{self.ipaddress}")
        self.zmq_info_address = f"tcp://{self.ipaddress}:{port}"

        self.dummy = dummy
        # faults and simulators of the instruments, only in dummy mode
        self.simulation = AppSimulation(self)
        self.additional_save_formats = {}

        # keep track of datasets, so that we can autosave, etc.
        self.data_sets = {}
        # saves the data in its own thread
        self.writer = Writer()
        program = safe_filename(app_name or default_app_name())
        # simulated values must not be mixed with real ones
        self.history = History(
            f"{program}-dummy" if dummy else program, **history_config(program)
        )
        # saves what was set, to restore it after a crash
        self.settings_restore = SettingsRestore(self, program)

        # keep track of virtual instruments (no hardware connection)
        self.virtual_instruments = set()

        # keep a list of parameters that should be updated periodicaly
        # This is a set of (<instrument name>,<parameters>) combinations
        self.request_updates = set()
        # keep a list of parameters that should be skipped. For example
        # when a parameter it not implemented in an instrument driver,
        # but does exists in a GUI
        self.skip_request_updates = set()
        # keep a list of commands that should be called periodicaly
        # This is a set of (<instrument name>,<commands>,<status>) combinations
        self.continuous_commands = set()

        # Create IPC socket for remote access and write registry file
        self.ipc_address = self._create_ipc_socket()
        self._cleanup_stale_registry_files()
        self._write_registry_file()

        # a timer to check ZMQ messages
        self.zmq_timer = QTimer(self)
        self.zmq_timer.timeout.connect(self.check_remote_instruments)
        self.zmq_timer.timeout.connect(self.parse_message_from_instruments)
        self.zmq_timer.timeout.connect(self.handle_request)
        self.zmq_timer.timeout.connect(self.handle_ipc_request)
        self.zmq_timer.start(100)

        # A faster timer, only used if there are streams from other programs
        self.remote_stream_timer = QTimer(self)
        self.remote_stream_timer.setInterval(REMOTE_STREAM_INTERVAL)
        self.remote_stream_timer.timeout.connect(self._check_remote_streams)

        # the world of the simulation computes in steps of 0.1 s, in dummy mode only
        self.simulation_timer = QTimer(self)
        self.simulation_timer.setInterval(100)
        self.simulation_timer.timeout.connect(self.simulation.step)
        if self.dummy:
            self.simulation_timer.start()

        # a timer to requests updates from instruments
        self.update_instrument_timer = QTimer(self)
        self.update_instrument_timer.timeout.connect(self.update_instruments)
        self.update_instrument_timer.timeout.connect(self.call_continuous_commands)
        self.update_instrument_timer.timeout.connect(self.alarm_manager.check_no_data)
        # going through the mode applies the time limit
        self.update_instrument_timer.timeout.connect(lambda: self.remote_access.mode)
        self.update_instrument_timer.start(1000)

        # default refresh rate used by many GUI elements
        self.globalRefreshRate = 1000

    def _create_user_settings(self) -> None:
        """Create the dictionaries for what a program adds with on_online, set_name, ..."""
        # functions of the user, by instrument, and by instrument and parameter
        self._on_online: dict[str, list[Callable]] = defaultdict(list)
        self._on_offline: dict[str, list[Callable]] = defaultdict(list)
        self._on_change: dict[tuple, list[Callable]] = defaultdict(list)
        # files with settings to use when an instrument comes online
        self._settings_files: dict[str, list] = defaultdict(list)
        # what the user defined for (instrument, parameter)
        self._names: dict[tuple, str] = {}
        self._units: dict[tuple, str] = {}
        self._limits: dict[tuple, Parameter] = {}
        # Streams of the instruments in this program and in others, by instrument and
        # name, and the functions that use them
        self._streams: dict[str, dict[str, Stream]] = {}
        self._remote_streams: dict[str, dict[str, RemoteStream]] = {}
        self._stream_receivers: list[FunctionReceiver] = []

    def stop(self) -> None:
        """Stop all threads and wait until they return."""
        # first set the event which will trigger the while loop in the
        # thread's run function to stop
        self.stop_threads_event.set()

        # stop timers during shutdown so it stops communicating with already closed sockets
        if hasattr(self, "zmq_timer"):
            self.zmq_timer.stop()
        if hasattr(self, "update_instrument_timer"):
            self.update_instrument_timer.stop()
        if hasattr(self, "remote_stream_timer"):
            self.remote_stream_timer.stop()
        if hasattr(self, "simulation_timer"):
            self.simulation_timer.stop()
        # a driver must not wait for a function in this thread anymore
        for receiver in self._stream_receivers:
            if not isinstance(receiver, ThreadReceiver):
                receiver.close()
        # wait for all threads to end with timeout
        timeout_seconds = 5.0
        deadline = time.monotonic() + timeout_seconds
        for t in self.threads:
            if hasattr(t, "is_alive"):  # Regular threads (ZMQAdapter)
                t.join(timeout=max(0.0, deadline - time.monotonic()))
                if t.is_alive():
                    logger.warning(
                        f"Thread '{t.name}' did not stop within {timeout_seconds}s timeout"
                    )
            else:  # Remote adapters (have join method but not is_alive)
                try:
                    t.join()
                except Exception as e:
                    logger.warning(f"Error stopping remote adapter '{t.name}': {e}")
        # now no new data can come, save the last one
        deadline = time.monotonic() + STREAM_FINISH_TIME
        for receiver in list(self._stream_receivers):
            receiver.finish(deadline)

    def handle_request(self) -> None:
        """Handle requests from other programs.

        This provides an interface for other programs to get
        values. In principle this could also enable remote control in
        the future.

        To make use of this, the other program has to setup a ZMQ REQ
        socket. For example using:

        > import zmq
        > c = zmq.Context()
        > s = c.socket(zmq.REQ)
        >
        > s.connect("tcp://127.0.0.1:1235")
        > s.send_string('get_instrument_parameter(ADAM_6024,CH0_READ_VOLTAGE)')
        >
        > s.recv_string()
        > '1.0'

        We implement the get_instrument_parameter function and perhaps should
        also support similar other function in the future.

        The value will be returned directly as a string.

        """
        while True:
            try:
                msg = self.zmq_info.recv(flags=zmq.NOBLOCK).decode(errors="replace")
                logger.debug(f"App got request '{msg}'")
            except zmq.ZMQError:
                break

            # a REP socket must reply to every request, otherwise it stops
            # working for all clients
            value = "ERROR: unknown command"
            if self.remote_access.token_required:
                value = "ERROR: a token is required, which this socket does not support"
            elif self.remote_access.mode is AccessMode.OFF:
                value = "ERROR: remote access is off"
            elif msg.startswith("get_instrument_parameter"):
                try:
                    msg = msg.replace("get_instrument_parameter", "")
                    msg = msg[1:-1]  # remove ()

                    name, parameter = msg.split(",")
                    name = name.strip().replace("'", "")
                    parameter = parameter.strip().replace("'", "")

                    value = self.get_instrument_parameter(name, parameter)
                except Exception as e:
                    value = f"ERROR: {e}"

            try:
                self.zmq_info.send_string(str(value))
            except zmq.ZMQError:
                break

    @ensure_instrument_exists
    def register_parameters_and_commands(
        self,
        instrument: str,
        read_parameters,
        set_parameters,
        commands,
        descriptions: dict[str, Parameter] | None = None,
        arguments: dict[str, dict[str, Parameter]] | None = None,
    ) -> None:
        """Adds all parameter names to a data dictionary and sets default values.

        Hooks, widgets and values of parameters that exist already are kept,
        since a remote instrument can connect after they were added.
        """
        # Store the parameter/command lists for get_instrument_parameters_and_commands()
        self._data[instrument]["__capabilities__"] = {
            "read_parameters": list(read_parameters),
            "set_parameters": list(set_parameters),
            "commands": list(commands),
            # not a copy, since a driver can change its limits
            "descriptions": {} if descriptions is None else descriptions,
            "arguments": {} if arguments is None else arguments,
        }

        for name in [*read_parameters, *set_parameters]:
            entry = self._data[instrument].setdefault(name, {})
            entry.setdefault("read_value", None)
            entry.setdefault("set_value", None)
            for key in ("post_read_hooks", "pre_set_hooks", "widgets"):
                entry.setdefault(key, [])
            entry.pop("pre_call_hooks", None)
        for name in commands:
            old = self._data[instrument].get(name, {})
            self._data[instrument][name] = {
                "pre_call_hooks": old.get("pre_call_hooks", []),
                "widgets": old.get("widgets", []),
            }

        # Offline until the instrument reports otherwise. This is not a change,
        # so no hooks are called.
        self._data[instrument]["ONLINE"]["read_value"] = False
        self._online_states[instrument] = False

    def set_remote_access(
        self,
        mode: AccessMode | str,
        duration: str | int = 0,
        persist: bool = False,
        token: str | None = None,
    ) -> None:
        """Set what other programs are allowed to do, e.g. hc-query and hc-mcp.

        Parameters
        ----------
        mode
            "off", "read-only" or "full"
        duration
            Go back to off after this time, in minutes or in a format like
            "2d8h4m". 0 means no time limit.
        persist
            Keep these settings after a restart of the program
        token
            Require this token. An empty string removes it and None keeps
            the current one.
        """
        self.remote_access.configure(mode, duration, persist, token)

    def add_dataset(self, dataset: Dataset) -> None:
        """Add a dataset object to the app. See the Dataset base class for more details."""
        name = dataset.name
        if name in self.data_sets:
            logger.error(f"Dataset {name} already exists... not adding dataset to App.")
            return
        self.data_sets[name] = dataset

    def add_virtual_instrument(
        self, instrument_name: str, parameters: list[str]
    ) -> None:
        """Add a virtual instrument with no hardware connection.

        Virtual instruments can be used for data sources that don't have
        physical hardware connections, such as:
        - Web scraping data
        - Calculated values
        - External API data
        - Manual data entry

        Virtual instruments integrate with the rest of the framework:
        - Work with HCLabel and other widgets
        - Can be logged in Datasets
        - Support post_read_hooks (via add_post_hook)
        - Trigger alarms via alarm_manager

        Parameters
        ----------
        instrument_name : str
            Name of the virtual instrument
        parameters : list[str]
            List of parameter names to create
        """
        if self._reserved(instrument_name):
            return
        if instrument_name in self._data:
            logger.error(
                f"Instrument {instrument_name} already exists... cannot add virtual instrument"
            )
            return

        self.virtual_instruments.add(instrument_name)
        self._data[instrument_name] = {}

        # Store capabilities (virtual instruments are read-only)
        self._data[instrument_name]["__capabilities__"] = {
            "read_parameters": list(parameters),
            "set_parameters": [],
            "commands": [],
        }

        for param_name in parameters:
            self._data[instrument_name][param_name] = {
                "read_value": None,
                "widgets": [],
                "post_read_hooks": [],
            }

        logger.info(
            f"Added virtual instrument '{instrument_name}' with parameters: {parameters}"
        )

    def update_virtual_instrument_parameter(
        self, instrument: str, parameter: str, value: Any
    ) -> None:
        """Update a virtual instrument parameter value.

        This will:
        - Apply post_read_hooks
        - Update the stored value
        - Trigger alarm checks
        - Update all registered widgets

        Parameters
        ----------
        instrument : str
            Virtual instrument name
        parameter : str
            Parameter name
        value : Any
            New value
        """
        # Validate it's a virtual instrument
        if instrument not in self.virtual_instruments:
            logger.error(f"{instrument} is not a virtual instrument")
            return

        if parameter not in self._data[instrument]:
            logger.error(
                f"Parameter {parameter} not found in virtual instrument {instrument}"
            )
            return

        self._store_value(instrument, parameter, value)

    @staticmethod
    def _reserved(name: str) -> bool:
        """Log an error and return True if an instrument cannot have this name."""
        if not name:
            reason = "an instrument needs a name"
        elif ":" in name:
            # datasets and alarms use "instrument:parameter"
            reason = "':' joins the instrument and the parameter in a dataset"
        elif name in RESERVED_NAMES:
            reason = f"'{name}' is {RESERVED_NAMES[name]}"
        else:
            return False
        logger.error(f"Cannot add the instrument '{name}': {reason}, use another name")
        return True

    def add_instrument(
        self,
        instrument: Instrument,
        ignore_flag: bool | None = False,
    ) -> None:
        """Add an instrument object to the app. See the Instrument base class for more details."""
        if self._reserved(instrument.name):
            return
        if instrument.name in self._data:
            logger.error(
                f"Instrument {instrument.name} already exists... instruments names need to be unique"
            )
            return

        # Prevent adding hardware instrument if name is used by virtual instrument
        if instrument.name in self.virtual_instruments:
            logger.error(
                f"Cannot add hardware instrument {instrument.name} - name already used by virtual instrument"
            )
            return

        instrument._dummy = self.dummy
        self.simulation.add(instrument)

        zmq_instrument = ZMQAdapter(
            instrument,
            self.stop_threads_event,
            self.zmq_context,
            publisher=self.zmq_local_address,
        )

        # subscribe to the instrument
        # there might be an option to only use one subscriber and
        # subscribe to multiple publisher for now we create multiple subscribers
        subscriber = self.zmq_context.socket(zmq.SUB)
        subscriber.connect(zmq_instrument.zmq_publisher_address)
        subscriber.subscribe("")
        self.zmq_subscribers[instrument.name] = subscriber

        # register all possible read/write operations
        if zmq_instrument.instrument.name not in self._data:
            self._data[zmq_instrument.instrument.name] = {}

        reads, sets, commands = zmq_instrument.instrument.list_parameters()
        self.register_parameters_and_commands(
            zmq_instrument.name,
            reads,
            sets,
            commands,
            instrument.descriptions,
            instrument.command_arguments,
        )

        self._streams[instrument.name] = instrument.streams

        # register an ignore flag for the instrument
        self._data[zmq_instrument.name]["IGNORE"] = ignore_flag

        # start thread
        self.threads.append(zmq_instrument)
        zmq_instrument.start()

    def add_remote_instrument(
        self, name: str, address: str, timeout: float = 2.0, token: str | None = None
    ) -> None:
        """Connect to a instrument driver on, for example, a different computer.

        The other computer runs a program with a
        :class:`~.base.ZMQRemoteAdapter.ZMQSingleInstrument`. This App opens the
        connection to it, so only the port of that program needs to be reachable.

        The remote program does not need to be running. Until it is, the
        instrument is offline, and it is used as soon as the program is
        available. The same happens if the program is restarted.

        The names of the parameters are only known after the first
        connection. Before that any name is accepted, for example for
        widgets, hooks and datasets. Names that turn out not to exist are
        then logged as an error, and their widgets are hidden.

        Parameters
        ----------
        name
           The remote instrument name
        address
           The ipaddress:port combination where the remote instrument is running
        timeout
           Seconds to wait for the remote instrument before continuing without it
        token
           The same token as in the remote program, if it has one
        """
        if self._reserved(name):
            return
        if name in self._data:
            logger.error(
                f"Instrument {name} already exists... instruments names need to be unique"
            )
            return

        try:
            remote = ZMQRemoteAdapter(
                name, address, self.zmq_context, token, dummy=self.dummy is True
            )
        except zmq.ZMQError as e:
            logger.error(
                f"Cannot add remote instrument '{name}', invalid address '{address}': {e}"
            )
            return

        self._data[name] = {}
        self.register_parameters_and_commands(name, ["ONLINE"], [], [])
        self._data[name]["IGNORE"] = False
        self._unknown_parameters[name] = []
        self._remote_instruments[name] = remote
        self._remote_streams[name] = {}
        # save somewhere to be able to call close, this works, since
        # we add a .join() method to the ZMQ remote instrument
        self.threads.append(remote)

        deadline = time.monotonic() + timeout
        while not remote.connected and time.monotonic() < deadline:
            self._check_remote_instrument(remote)
            time.sleep(0.01)
        if not remote.connected:
            logger.warning(
                f"Remote instrument '{name}' at {address} is not available yet"
            )

    def check_remote_instruments(self) -> None:
        """Connect to remote instruments and notice if one is gone."""
        if self.stop_threads_event.is_set():
            return
        for remote in self._remote_instruments.values():
            self._check_remote_instrument(remote)

    def _check_remote_instrument(self, remote: ZMQRemoteAdapter) -> None:
        name = remote.name
        if not remote.check():
            return
        if not remote.connected:
            logger.warning(f"Lost the connection to remote instrument '{name}'")
            self.zmq_subscribers.pop(name, None)
            self._handle_value(name, "ONLINE", False)
            self._forget_requests(name, "lost the connection to the remote program")
            return

        logger.info(f"Connected to remote instrument '{name}'")
        self.zmq_subscribers[name] = remote.subscriber
        self.register_parameters_and_commands(
            name, *remote.parameters, remote.descriptions, remote.arguments
        )
        for stream in self._remote_streams[name].values():
            stream.connected()
        waiting = self._unknown_parameters.pop(name, None)
        # also after a restart, since the program can be a new version
        self._tell_widgets("update_description", name)
        if waiting is None:
            return
        self._remove_missing_parameters(name)
        for function in waiting:
            try:
                function()
            except Exception:
                logger.exception(f"'{name}': error after the first connection")

    def _remove_missing_parameters(self, instrument: str) -> None:
        """Remove names that were used before the first connection but don't exist."""
        known = {"IGNORE", "__capabilities__"}.union(
            *self.get_instrument_parameters_and_commands(instrument)
        )
        for parameter in set(self._data[instrument]) - known:
            logger.warning(
                f"Remote instrument '{instrument}' has no parameter/command '{parameter}'"
            )
            entry = self._data[instrument].pop(parameter)
            self.add_skip_update_instrument_parameter(instrument, parameter)
            self.continuous_commands = {
                c for c in self.continuous_commands if c[:2] != (instrument, parameter)
            }
            for widget in entry["widgets"]:
                hide = getattr(widget, "hide_missing", None)
                if callable(hide):
                    hide()

    def parameters_known(self, instrument: str) -> bool:
        """Return False for a remote instrument that never connected."""
        return instrument not in self._unknown_parameters

    def when_parameters_known(
        self, instrument: str, function: Callable[[], Any]
    ) -> None:
        """Call a function once the parameters of an instrument are known.

        This is right away, except for a remote instrument that has not
        connected yet.
        """
        if self.parameters_known(instrument):
            function()
        else:
            self._unknown_parameters[instrument].append(function)

    def parse_message_from_instruments(self) -> None:
        """Check for messages from the instruments.

        Call any defined hooks and update any widgets.
        Also check alarms.

        """
        # a function of the user can add an instrument
        for name, sub in list(self.zmq_subscribers.items()):
            self._read_messages(name, sub)
        self._check_answers()

    def _read_messages(self, name: str, sub: zmq.Socket) -> None:
        """Handle all messages of an instrument that are waiting."""
        while True:
            try:
                inst_name, parts = messages.receive(sub)
            except zmq.ZMQError:
                break
            self.last_messages[name] = time.monotonic()
            remote = self._remote_instruments.get(name)
            try:
                message = messages.decode(
                    parts, FromInstrument if remote is None else FromRemote
                )
            except MessageError as e:
                if name not in self._unreadable:
                    logger.error(f"Cannot read a message from '{name}': {e}")
                    self._unreadable.add(name)
                continue
            self._unreadable.discard(name)

            if inst_name != name:
                logger.error(
                    f"Message topic mismatch: expected '{name}', got '{inst_name}'"
                )
                continue

            if name not in self._data:
                logger.error(f"{name} not available in data model")
                continue

            if isinstance(message, Data):
                stream = self._remote_streams[name].get(message.stream)
                if stream is not None:
                    stream.handle(message)
                continue

            logger.debug("App got %s from '%s'", message, name)
            try:
                self._handle_message(name, message)
            except Exception:
                # the other messages, also of other instruments, still count
                logger.exception(f"'{name}': error while handling {message!r:.200}")

    def _handle_message(self, name: str, message: Message) -> None:
        if not isinstance(message, FromInstrument):
            self._remote_instruments[name].handle(message)
        elif isinstance(message, Answer):
            self._handle_answer(message.number, message.status, message.message)
        elif message.parameter not in self._data[name]:
            logger.error(f"{message.parameter} not available for instrument {name}")
        else:
            self._handle_value(name, message.parameter, message.value)

    def _check_remote_streams(self) -> None:
        """Get new data of the streams of other programs, and ask for more."""
        if self.stop_threads_event.is_set():
            return
        for name, streams in self._remote_streams.items():
            if not streams:
                continue
            if name in self.zmq_subscribers:
                self._read_messages(name, self.zmq_subscribers[name])
            ask_remote_streams(self._remote_instruments[name], list(streams.values()))

    def list_streams(self, instrument: str) -> list[str]:
        """The names of the streams of an instrument, see :meth:`on_data`."""
        if instrument in self._remote_instruments:
            return list(self._remote_instruments[instrument].streams)
        return list(self._streams.get(instrument, {}))

    def get_dropped_data(self, instrument: str) -> int:
        """How many arrays of all streams were dropped, since a function was slow."""
        streams = self._remote_streams.get(instrument) or self._streams.get(instrument)
        return sum(stream.dropped for stream in (streams or {}).values())

    def on_data(
        self,
        instrument: str,
        stream: str,
        function: Callable[[Any], Any],
        mode: str = "latest",
        in_thread: bool = False,
        max_waiting: int = 2,
    ) -> FunctionReceiver:
        """Call a function with every new array of a stream, e.g. a picture or a trace.

        The data is not stored in the App or in datasets. The function decides what
        happens with it. Several functions can use the same stream, also in different
        modes. They get the same array, which is read-only.

        Parameters
        ----------
        instrument
           The name of the instrument
        stream
           The name of the stream
        function
           A function that takes the array. An error in it is logged.
        mode
           What happens if the function is slower than the instrument. With "latest" it
           gets the newest array and the ones before are dropped, for example for a live
           picture. With "every" nothing is dropped. Instead the instrument waits, and
           its other values are not updated during this time.
        in_thread
           If False, the function runs in the GUI thread: it can use widgets, but must
           not take long. If True it runs in its own thread, for example to save the
           data. It must then not use any widgets.
        max_waiting
           How many arrays can wait for the function with "every", a larger number needs
           more memory

        Returns
        -------
        FunctionReceiver
            Its method ``stop()`` ends the calls, ``dropped`` counts the arrays that the
            function did not get

        Raises
        ------
        ValueError
            If the instrument does not have this stream, or for an unknown mode

        Examples
        --------
        .. code-block:: python

            app.on_data("camera", "IMAGE", view.show_image)
            app.on_data("scope", "TRACE", save_trace, mode="every", in_thread=True)
        """
        if mode not in MODES:
            raise ValueError(f"unknown mode '{mode}', use one of {', '.join(MODES)}")
        if instrument not in self._data:
            raise ValueError(f"unknown instrument '{instrument}'")
        is_known = self.parameters_known(instrument)
        if is_known and stream not in self.list_streams(instrument):
            raise ValueError(f"'{instrument}' has no stream '{stream}'")

        where = f"stream '{stream}' of '{instrument}'"
        kind = ThreadReceiver if in_thread else GuiReceiver
        receiver = kind(function, where, mode == "every", max_waiting)
        if instrument in self._remote_instruments:
            source = self._remote_streams[instrument].setdefault(
                stream, RemoteStream(stream)
            )
            self.remote_stream_timer.start()
        else:
            source = self._streams[instrument][stream]

        def remove() -> None:
            source.remove(receiver)
            if receiver in self._stream_receivers:
                self._stream_receivers.remove(receiver)

        def check() -> None:
            if stream not in self.list_streams(instrument):
                logger.error(
                    f"Remote instrument '{instrument}' has no stream '{stream}'"
                )
                receiver.stop()
                self._remote_streams[instrument].pop(stream, None)

        receiver.on_stop = remove
        self._stream_receivers.append(receiver)
        source.add(receiver)
        if not is_known:
            self.when_parameters_known(instrument, check)
        return receiver

    def _handle_answer(self, number: int, status: Status, message: str) -> None:
        """Report the result of a value or command that was sent."""
        request = self._requests.pop(number, None)
        if request is None:
            logger.debug(f"Answer {number} came too late: {status} {message}")
            return
        result = replace(request.result, status=status, message=message)
        if result.done and request.setting is not None:
            self.settings_restore.record(
                result.instrument, result.name, request.setting
            )
        self._report(result, request.on_result)

    def _check_answers(self) -> None:
        """Report requests that got no answer in time."""
        now = time.monotonic()
        # all have the same time limit, so they are in the order of the deadlines
        while self._requests:
            number = next(iter(self._requests))
            if self._requests[number].deadline > now:
                break
            self._handle_answer(
                number, Status.NO_ANSWER, f"no answer within {ANSWER_TIMEOUT:g} s"
            )

    def _forget_requests(self, instrument: str, message: str) -> None:
        """Report all requests to an instrument that is gone as failed."""
        for number, request in list(self._requests.items()):
            if request.result.instrument == instrument:
                self._handle_answer(number, Status.FAILED, message)

    def _report(
        self,
        result: Result,
        on_result: Callable[[Result], Any] | None,
        stopping: bool = False,
    ) -> None:
        """Pass on the result of a value or command, or log it.

        ``stopping`` logs a problem as information: the program closes on purpose,
        e.g. while a scan sets its next value.
        """
        if on_result is not None:
            try:
                on_result(result)
            except Exception:
                logger.exception(
                    f"Error in on_result for '{result.instrument}-{result.name}'"
                )
            return
        if result.is_problem and not stopping:
            logger.error(result.text)
        elif stopping:
            logger.info(result.text)
        else:
            logger.debug(result.text)

    def _handle_value(self, name: str, parameter: str, value: Any) -> None:
        """Store a value from an instrument."""
        if parameter == "ONLINE":
            # instruments repeat this value, only a change is news
            if value == self._online_states.get(name):
                return
            self._online_states[name] = value

        self._handling_value = True
        try:
            self._store_value(name, parameter, value)
        finally:
            self._handling_value = False

        if parameter != "ONLINE":
            self.settings_restore.value_read(name, parameter)
            return
        if value:
            # some drivers know types and units only now
            self._tell_widgets("update_description", name)
        self._tell_widgets("update_state", name)
        for function in list((self._on_online if value else self._on_offline)[name]):
            self._call_user_function(function, name, "ONLINE")
        if value:
            self._load_settings_files(name)
            self.settings_restore.instrument_online(name)

    def _store_value(self, name: str, parameter: str, value: Any) -> None:
        """Store a value: call the hooks, alarms, widgets, and functions of the user."""
        entry = self._data[name][parameter]
        if value is not None:  # None: the instrument sent something that is not a value
            try:
                value = call_hooks(entry["post_read_hooks"], value)
            except Exception:
                logger.exception(f"Error in a post_read hook of '{name}-{parameter}'")
                return
            if value is None:
                return
        old = entry["read_value"]
        entry["read_value"] = value

        self.alarm_manager.process_update(name, parameter, value)
        for widget in self._existing_widgets(entry):
            self._call_widget(widget.hc_update, name, parameter)

        functions = self._on_change.get((name, parameter))
        if functions and is_change(old, value):
            for function in list(functions):
                self._call_user_function(function, name, parameter, value)

    @staticmethod
    def _call_widget(function: Callable, instrument: str, parameter: str) -> None:
        """Call a method of a widget. An error in it must not stop anything else."""
        try:
            function()
        except Exception:
            logger.exception(f"Error in a widget for '{instrument}-{parameter}'")

    @staticmethod
    def _call_user_function(
        function: Callable, instrument: str, parameter: str, *args
    ) -> None:
        """Call a function of the user. An error in it must not stop anything else."""
        try:
            function(*args)
        except Exception:
            logger.exception(
                f"Error in the function '{list_hook_names([function])[0]}' for "
                f"'{instrument}-{parameter}'"
            )

    @ensure_instrument_exists
    def on_online(self, instrument: str, function: Callable[[], Any]) -> None:
        """Call a function each time the instrument comes online.

        Use this to set up the instrument. If it is online already, the function is
        also called right away. A virtual instrument is always online.

        The settings of :meth:`add_load_settings_hook` are sent afterwards.

        Parameters
        ----------
        instrument
           The name of the instrument
        function
           A function without arguments. It runs in the GUI thread, so it must not
           take long. An error in it is logged.

        Examples
        --------
        .. code-block:: python

            def setup():
                app.set_instrument_parameter("psu", "CH1_V_SET", 5)
                app.set_instrument_parameter("psu", "CH1_I_SET", 0.1)


            app.on_online("psu", setup)
        """
        self._on_online[instrument].append(function)
        if self.is_online(instrument) or instrument in self.virtual_instruments:
            self._call_user_function(function, instrument, "ONLINE")

    @ensure_instrument_exists
    def on_offline(self, instrument: str, function: Callable[[], Any]) -> None:
        """Call a function each time the connection to the instrument is lost.

        Parameters
        ----------
        instrument
           The name of the instrument
        function
           A function without arguments, see :meth:`on_online`
        """
        self._on_offline[instrument].append(function)

    @ensure_parameter_and_instrument_exists
    def on_change(
        self,
        instrument: str,
        parameter: str,
        function: Callable[[Any], Any],
        auto_update: bool = True,
    ) -> None:
        """Call a function with the new value each time a parameter changes.

        If there is a value already, the function is also called right away. What the
        function returns is ignored. To change a value or to prevent that it is set, use
        :meth:`add_hook` instead.

        Parameters
        ----------
        instrument
           The name of the instrument
        parameter
           The name of the parameter
        function
           A function that takes the value. It is None if the instrument now sends
           something that is not a value, e.g. an error message. The function runs in the
           GUI thread, so it must not take long. An error in it is logged.
        auto_update
           Read the parameter every second, see
           :meth:`add_auto_update_instrument_parameter`

        Examples
        --------
        .. code-block:: python

            def pressure_changed(p):
                button.setEnabled(p is not None and p < 1e-5)


            app.on_change("gauge", "PRESSURE", pressure_changed)
        """
        if "read_value" not in self._data[instrument][parameter]:
            logger.error(
                f"'{parameter}' of '{instrument}' is a command and has no value"
            )
            return
        self._on_change[instrument, parameter].append(function)
        if auto_update and parameter != "ONLINE":
            self.add_auto_update_instrument_parameter(instrument, parameter)
        value = self._data[instrument][parameter]["read_value"]
        if value is not None:
            self._call_user_function(function, instrument, parameter, value)

    def _require_parameter(self, instrument: str, parameter: str) -> None:
        if instrument not in self._data:
            raise ValueError(f"unknown instrument '{instrument}'")
        if not self.is_parameter(instrument, parameter):
            raise ValueError(f"'{instrument}' has no parameter '{parameter}'")

    def set_name(
        self, instrument: str, parameter: str, name: str, unit: str | None = None
    ) -> None:
        """Give a parameter a name for people, for example "Heater voltage".

        This is the only place for names: widgets without a label of their own, plots,
        tables, and files use it. In programs, a parameter is always identified by
        the instrument and the parameter.

        Parameters
        ----------
        instrument
           The name of the instrument
        parameter
           The name of the parameter
        name
           The new name. An empty text removes the old one.
        unit
           The unit, if it is not the one of the driver, for example since a hook
           converts the value

        Raises
        ------
        ValueError
           If the parameter does not exist
        """
        self._require_parameter(instrument, parameter)
        key = (instrument, parameter)
        name = name.strip()
        for other, other_name in self._names.items():
            if name and other_name == name and other != key:
                logger.warning(
                    f"'{instrument}:{parameter}' and '{':'.join(other)}' have the same "
                    f"name '{name}'"
                )
        if name:
            self._names[key] = name
        else:
            self._names.pop(key, None)
        if unit is not None:
            self._units[key] = unit
        self._tell_widgets("update_description", instrument, parameter)

    @staticmethod
    def _existing_widgets(entry: dict) -> list:
        """Return the widgets of a parameter, and forget those that Qt deleted.

        Qt deletes widgets with their window, or if they never got one.
        """

        def is_deleted(widget) -> bool:
            if not isinstance(widget, sip.wrapper):
                # made of several widgets
                widget = getattr(widget, "label", None)
            return isinstance(widget, sip.wrapper) and sip.isdeleted(widget)

        entry["widgets"] = [w for w in entry["widgets"] if not is_deleted(w)]
        return list(entry["widgets"])

    def _tell_widgets(
        self, method: str, instrument: str, parameter: str | None = None
    ) -> None:
        """Call a method of all widgets of a parameter, or of an instrument.

        Widgets that don't have the method are left out.
        """
        entries = self._data.get(instrument, {})
        for name in [parameter] if parameter is not None else list(entries):
            entry = entries.get(name)
            # some keys are not parameters
            if not isinstance(entry, dict) or "widgets" not in entry:
                continue
            for widget in self._existing_widgets(entry):
                function = getattr(widget, method, None)
                if callable(function):
                    self._call_widget(function, instrument, name)

    def _show_alarm(self, alarm: Alarm) -> None:
        self._tell_widgets("update_state", alarm.instrument, alarm.parameter)

    def get_name(
        self, instrument: str, parameter: str, default: str | None = None
    ) -> str:
        """Return the name from :meth:`set_name`.

        Without one this is the default, or the name of the parameter in the driver.
        """
        if default is None:
            default = parameter
        return self._names.get((instrument, parameter), default)

    def get_unit(self, instrument: str, parameter: str) -> str:
        """Return the unit of a parameter, or an empty text if we don't know it.

        This is the one from :meth:`set_name`, or else the one of the driver. That one is
        not used if a hook of your own could change the unit.
        """
        if (instrument, parameter) in self._units:
            return self._units[instrument, parameter]
        entry = self._data.get(instrument, {}).get(parameter)
        if not isinstance(entry, dict):
            return ""
        if not all(keeps_unit(hook) for hook in entry.get("post_read_hooks", [])):
            return ""
        return self.get_parameter_description(instrument, parameter).unit

    def set_limits(
        self,
        instrument: str,
        parameter: str,
        minimum: float | None = None,
        maximum: float | None = None,
    ) -> None:
        """Limit the values that can be set. Others are rejected.

        This is in addition to the limits of the driver. The limit applies to the value
        that the user or a program sets, before any hooks. It is not
        checked by ``set_instrument_parameter(..., skip_hooks=True)``.

        Parameters
        ----------
        instrument
           The name of the instrument
        parameter
           The name of the parameter
        minimum, maximum
           The smallest and the largest value, or None for no limit. This replaces both
           limits from an earlier call.

        Raises
        ------
        ValueError
           If the parameter does not exist or a limit is not possible
        """
        self._require_parameter(instrument, parameter)
        if self.parameters_known(instrument):
            _, sets, _ = self.get_instrument_parameters_and_commands(instrument)
            if parameter not in sets:
                raise ValueError(f"'{parameter}' of '{instrument}' cannot be set")
            description = self.get_parameter_description(instrument, parameter)
            if description.type not in (int, float, None):
                raise ValueError(f"'{parameter}' of '{instrument}' is not a number")
        if minimum is not None:
            minimum = to_number(minimum)
        if maximum is not None:
            maximum = to_number(maximum)
        if any(limit is not None and math.isnan(limit) for limit in (minimum, maximum)):
            raise ValueError("a limit cannot be NaN")
        self._limits[instrument, parameter] = Parameter(
            minimum=minimum, maximum=maximum
        )
        self._tell_widgets("update_description", instrument, parameter)

    def get_limits(
        self, instrument: str, parameter: str
    ) -> tuple[float | None, float | None]:
        """Return the smallest and the largest value that can be set, None for no limit.

        These are the limits from :meth:`set_limits` and the ones of the driver. Those
        are left out if a hook of your own could change the unit of the value.
        """
        limits = [self._limits.get((instrument, parameter), Parameter())]
        entry = self._data.get(instrument, {}).get(parameter)
        hooks = entry.get("pre_set_hooks", []) if isinstance(entry, dict) else []
        if all(keeps_unit(hook) for hook in hooks):
            limits.append(self.get_parameter_description(instrument, parameter))
        return (
            max((d.minimum for d in limits if d.minimum is not None), default=None),
            min((d.maximum for d in limits if d.maximum is not None), default=None),
        )

    def update_instruments(self) -> None:
        """Update the app's dictionary of instrument parameter values in a desginated set of parameters."""
        if self.stop_threads_event.is_set():
            return

        for instrument, parameter_or_function in self.request_updates:
            if (instrument, parameter_or_function) in self.skip_request_updates:
                continue
            if instrument in self.virtual_instruments:
                continue  # nothing to query, and they have no ONLINE parameter
            if not self.is_online(instrument):
                continue
            if callable(parameter_or_function):
                parameter_or_function()
                continue
            reads, sets, _ = self.get_instrument_parameters_and_commands(instrument)
            # there is nothing to read for a parameter that can only be set
            if parameter_or_function in reads or parameter_or_function not in sets:
                self.update_instrument_parameter(
                    instrument, parameter_or_function, priority=0
                )

    @ensure_instrument_exists
    def add_auto_update_instrument_parameter(
        self, instrument: str, parameter: str
    ) -> None:
        """Add an instrument's parameter to a list for automatic updates.

        The app class provides a mechanism to automaticaly update
        instrument parameters by querying the instrument in a regular
        interval.

        To limit the number of requests and how much data we exchange with an
        instrument driver, not all parameters are automatically
        updated all the time. This function can be used to enable
        automatic updates.
        """
        if not callable(parameter):
            if not self.is_parameter(instrument, parameter):
                logger.error(
                    f"Cannot find parameter/command '{parameter}' for instrument '{instrument}' in app."
                )
                return

        logger.debug(f"register {instrument}->{parameter} for auto updates")
        self.request_updates.add((instrument, parameter))

    def call_continuous_commands(self, priority=0) -> None:
        """Call all commands that are to be called continuously."""
        if self.stop_threads_event.is_set():
            return
        for instrument, command, status in self.continuous_commands:
            if not self.is_online(instrument) or not status:
                continue
            self.call_instrument_command(instrument, command, priority)

    @ensure_instrument_exists
    def add_continuous_command(
        self, instrument: str, command: str, status: bool = False
    ) -> None:
        """Add an instrument's parameter to a list of continuously-called commands.

        The app class provides a mechanism to call instrument commands once every
        regular interval. The command will not be called continuously unless the
        status parameter in the self.continuous_commands set is set to True.
        """
        if not self.is_parameter(instrument, command):
            logger.error(
                f"Cannot find parameter/command '{command}' for instrument '{instrument}' in app."
            )
            return

        logger.debug(f"register {instrument}->{command} as a continuous command")
        self.continuous_commands.add((instrument, command, status))

    def add_skip_update_instrument_parameter(
        self, instrument: str, parameter: str
    ) -> None:
        """A method to skip automatic updates for certain parameters.

        This is mostly used for parameters that are defined in a GUI
        but not in an instrument driver. For example, some scopes only
        have highZ inputs and no option to change the input impedance.
        The GUI might define this parameter to be automatically
        updated,vi which would lead to logging errors/warnings. By putting it
        on the skip list, the automated update will just not request an update.
        """
        self.skip_request_updates.add((instrument, parameter))

    @ensure_instrument_exists
    def is_parameter(self, instrument: str, parameter: str) -> bool:
        """Check if the app knows about this instrument parameter.

        For a remote instrument that has not connected yet, we don't know
        its parameters. Then this accepts, and adds, any name.
        """
        if parameter in self._data[instrument]:
            return True
        if self.parameters_known(instrument):
            return False
        self._data[instrument][parameter] = {
            "read_value": None,
            "set_value": None,
            "post_read_hooks": [],
            "pre_set_hooks": [],
            "pre_call_hooks": [],
            "widgets": [],
        }
        return True

    def get_instrument_parameters_and_commands(
        self, instrument: str
    ) -> tuple[list[str], list[str], list[str]]:
        """Get instrument's available parameters and commands.

        This is used by ValidatedControl to check that GUI controls have
        all required parameters/commands available from the instrument.

        Parameters
        ----------
        instrument : str
            Name of the instrument

        Returns
        -------
        tuple[list[str], list[str], list[str]]
            (read_parameters, set_parameters, commands) - lists of parameter/command names
            that the instrument supports
        """
        if instrument not in self._data:
            return ([], [], [])

        capabilities = self._data[instrument].get("__capabilities__")
        if capabilities is None:
            return ([], [], [])

        return (
            capabilities["read_parameters"],
            capabilities["set_parameters"],
            capabilities["commands"],
        )

    @ensure_parameter_and_instrument_exists
    def set_instrument_parameter(
        self,
        instrument: str,
        parameter: str,
        value: Any,
        priority: int = 1,
        skip_hooks=False,
        on_result: Callable[[Result], Any] | None = None,
    ) -> None:
        """Send the value to the instrument thread via ZMQ.

        Any pre_set_hooks will be called and the value will only be
        set if none of them returns None.

        This does not wait for the instrument. If the parameter can be read, it is
        read back right after it was set, except with priority 2.

        Parameters
        ----------
        instrument
           The name of the instrument
        parameter
           The name of the parameter
        value
           The value to be set: a number, text, True, False, a list, a
           dictionary or a numpy array
        priority
           The priority of the message. See: :func:`.base.zmq_helper.add_ZMQ_message_to_queue`
        skip_hooks
           If True, don't call the available hooks (usefull when
           loading settings from a file for example)
        on_result
           A function that is called once with the :class:`~.base.result.Result`, for
           example that the value was rejected. Without it, a value that was not set
           is logged as an error. It is no longer called after the App was closed.
        """
        self._send_set_request(
            instrument, parameter, value, priority, skip_hooks, on_result
        )

    def get_parameter_description(self, instrument: str, parameter: str) -> Parameter:
        """Return the type, unit, limits, and choices that the driver declares.

        Everything is empty if they are not known.
        """
        capabilities = self._data.get(instrument, {}).get("__capabilities__", {})
        return capabilities.get("descriptions", {}).get(parameter) or Parameter()

    def get_command_arguments(
        self, instrument: str, command: str
    ) -> dict[str, Parameter]:
        """Return the names and descriptions of the arguments of a command."""
        capabilities = self._data.get(instrument, {}).get("__capabilities__", {})
        return capabilities.get("arguments", {}).get(command, {})

    def is_online(self, instrument: str) -> bool:
        """Return True if the instrument reported that it is online.

        Unlike the parameter ``ONLINE`` this does not depend on any hooks.
        """
        return self._online_states.get(instrument) is True

    def is_available(self, instrument: str) -> bool:
        """Return True if the instrument is online, or a virtual one."""
        return instrument in self.virtual_instruments or self.is_online(instrument)

    def has_hooks(self, instrument: str, parameter: str) -> bool:
        """Return True if a hook can change the value that is read."""
        entry = self._data.get(instrument, {}).get(parameter)
        return isinstance(entry, dict) and bool(entry.get("post_read_hooks"))

    def _is_disconnected(self, instrument: str) -> bool:
        """Return True for a remote instrument whose program is not available."""
        remote = self._remote_instruments.get(instrument)
        return remote is not None and not remote.connected

    def _send_set_request(
        self,
        instrument: str,
        parameter: str,
        value: Any,
        priority: int = 1,
        skip_hooks: bool = False,
        on_result: Callable[[Result], Any] | None = None,
    ) -> None:
        """Run the pre_set_hooks and send the value to the instrument thread."""
        logger.debug(f"app: updating value '{value}' for '{instrument}-{parameter}'")
        given = value

        def finish(status: Status, message: str, stopping: bool = False) -> None:
            self._report(
                Result(instrument, parameter, value, status, message),
                on_result,
                stopping,
            )

        if self.stop_threads_event.is_set():
            finish(Status.FAILED, "App is stopping", stopping=True)
            return
        if self._is_disconnected(instrument):
            finish(Status.FAILED, f"Instrument '{instrument}' is offline")
            return

        if not skip_hooks:
            if "pre_set_hooks" not in self._data[instrument][parameter]:
                finish(Status.REJECTED, f"'{parameter}' is not a settable parameter")
                return
            limits = self._limits.get((instrument, parameter))
            if limits is not None and value is not None:
                try:
                    limits.check(value)
                except (ValueError, TypeError) as e:
                    finish(Status.REJECTED, str(e))
                    return
            pre_set_hooks = self._data[instrument][parameter]["pre_set_hooks"]
            new_value, hook = call_hooks_traced(pre_set_hooks, value)
            if hook is not None and getattr(hook, "defers_set", False):
                finish(Status.DEFERRED, "Value will be set by a hook, e.g. a ramp")
                return
            if hook is not None:
                name = list_hook_names([hook])[0]
                finish(Status.REJECTED, f"Blocked by pre-set hook '{name}'")
                return
            value = new_value
        if value is None:
            finish(Status.REJECTED, "No value to set")
            return

        reads, _, _ = self.get_instrument_parameters_and_commands(instrument)
        number = next(self._numbers)
        try:
            value = self.get_parameter_description(instrument, parameter).check(value)
            message = Set(
                parameter,
                value,
                priority,
                number,
                # Not for scans and ramps, where it costs time. If a hook for a value
                # that was read sets it again, this would go round and round.
                read_back=priority < 2
                and parameter in reads
                and not self._handling_value,
            )
            self._send_message(instrument, message)
        except (ValueError, TypeError) as e:
            finish(Status.REJECTED, str(e))
            return
        except zmq.ZMQError as e:
            finish(Status.FAILED, f"cannot send it: {e}")
            return
        self._data[instrument][parameter]["set_value"] = value
        self._expect_answer(
            number,
            instrument,
            parameter,
            value,
            on_result,
            Setting(given, value, hooks=not skip_hooks),
        )

    def _expect_answer(
        self,
        number: int,
        instrument: str,
        name: str,
        value: Any,
        on_result: Callable[[Result], Any] | None,
        setting: Setting | None = None,
    ) -> None:
        self._requests[number] = Request(
            Result(instrument, name, value, Status.NO_ANSWER),
            on_result,
            time.monotonic() + ANSWER_TIMEOUT,
            setting,
        )

    @ensure_parameter_and_instrument_exists
    def update_instrument_parameter(
        self, instrument: str, parameter: str, priority: int = 1
    ) -> None:
        """Sends request to the instrument thread via ZMQ to query the parameter value.

        Any post_read_hooks will be called.

        Parameters
        ----------
        instrument
           The name of the instrument
        parameter
           The name of the parameter
        priority
           The priority of the message. See: :func:`.base.zmq_helper.add_ZMQ_message_to_queue`
        """
        if self.stop_threads_event.is_set() or self.zmq_publisher.closed:
            return
        try:
            self._send_message(instrument, Get(parameter, priority))
        except zmq.ZMQError as e:
            logger.debug(f"Cannot ask '{instrument}' for '{parameter}': {e}")

    def _send_message(self, instrument: str, message: Message) -> None:
        """Send a message to an instrument in this or in another program."""
        remote = self._remote_instruments.get(instrument)
        if remote is None:
            messages.send(self.zmq_publisher, instrument, message)
        else:
            remote.send(message)

    @ensure_parameter_and_instrument_exists
    def call_instrument_command(
        self,
        instrument: str,
        command: str,
        priority: int = 1,
        args: Sequence = (),
        on_result: Callable[[Result], Any] | None = None,
    ) -> None:
        """Sends a command to the instrument via ZMQ.

        Any pre_call_hooks will be called, and the command will only
        execute if none of the hooks returns None.

        Parameters
        ----------
        instrument
           The name of the instrument
        command
           The name of the command
        priority
           The priority of the message. See: :func:`.base.zmq_helper.add_ZMQ_message_to_queue`
        args
           The arguments, for a command that has some
        on_result
           A function that is called once with the :class:`~.base.result.Result`.
           Without it, a command that was not called is logged as an error. It is no
           longer called after the App was closed.
        """
        self._send_command_request(instrument, command, priority, args, on_result)

    def _send_command_request(
        self,
        instrument: str,
        command: str,
        priority: int = 1,
        args: Sequence = (),
        on_result: Callable[[Result], Any] | None = None,
    ) -> None:
        """Run the pre_call_hooks and send the command to the instrument thread."""

        def finish(status: Status, message: str, stopping: bool = False) -> None:
            self._report(
                Result(instrument, command, list(args), status, message),
                on_result,
                stopping,
            )

        if self.stop_threads_event.is_set() or self.zmq_publisher.closed:
            finish(Status.FAILED, "App is stopping", stopping=True)
            return
        if self._is_disconnected(instrument):
            finish(Status.FAILED, f"Instrument '{instrument}' is offline")
            return
        hook = None
        try:
            pre_call_hooks = self._data[instrument][command]["pre_call_hooks"]
            value, hook = call_hooks_traced(pre_call_hooks, command)
        except KeyError:
            value = str(command)
        if hook is not None:
            name = list_hook_names([hook])[0]
            finish(Status.REJECTED, f"Blocked by pre-call hook '{name}'")
            return
        if not value:
            finish(Status.REJECTED, "Command was not sent")
            return

        number = next(self._numbers)
        try:
            arguments = check_arguments(
                self.get_command_arguments(instrument, command), args
            )
            message = Command(command, priority, arguments, number)
            self._send_message(instrument, message)
        except (ValueError, TypeError) as e:
            finish(Status.REJECTED, str(e))
            return
        except zmq.ZMQError as e:
            finish(Status.FAILED, f"cannot send it: {e}")
            return
        self._expect_answer(number, instrument, command, arguments, on_result)

    @ensure_parameter_and_instrument_exists
    def get_instrument_parameter(
        self, instrument: str, parameter: str, return_set_value: bool = False
    ) -> Any:
        """Return the last value read back for the given instrument parameter.

        This function does not communicate with the instrument. The value has the
        type that the driver declares for the parameter, and is None as long as
        nothing was read. ``ONLINE`` is True or False.
        """
        # Some parameters are boolean
        if parameter == "IGNORE":
            return self._data[instrument][parameter]

        # Make sure parameter is not a command
        # (Commands don't have "set_value" or "read_value" keys.)
        if (
            "set_value" in self._data[instrument][parameter].keys()
            or "read_value" in self._data[instrument][parameter].keys()
        ):
            if return_set_value:
                return self._data[instrument][parameter]["set_value"]
            return self._data[instrument][parameter]["read_value"]

        # If a command IS being passed write a logger warning
        else:
            logger.warning(
                f"The 'get_instrument_parameter' function was called on the command '{parameter}' in instrument '{instrument}'. Only parameters can be passed to 'get_instrument_parameter'."
            )

    def add_hook(
        self,
        instrument: str,
        parameter: str,
        when: str,
        function: Callable[[Any], Any],
    ) -> None:
        """Add a hook to a parameter or command.

        Every hook function takes a single parameter: the value of the
        parameter to be set (set to None for commands). If a hook requires
        several parameters, one should pass these in when defining the hook
        using lambda functions, e.g.:

        app.add_hook(instrument, parameter, 'pre_set_hooks', lambda x: change_ui(app, x, widget)

        where app and widget are defined in the enironment where add_hook is called.

        Parameters
        ----------
        instrument
           The name of the instrument
        parameter
           The name of the parameter
        when
           At what point the hook should be called. Possible options are: "post_read_hooks", "pre_set_hooks", "pre_call_hooks".
        function
           The hook function to be added.
        """
        if instrument in self._data:
            if self.is_parameter(instrument, parameter):
                if when not in ["post_read_hooks", "pre_set_hooks", "pre_call_hooks"]:
                    logger.error(
                        f"'{instrument}': '{parameter}' has wrong hook type: '{when}'. Needs to be one of 'post_read_hooks', 'pre_set_hooks', 'pre_call_hooks'"
                    )
                    return
                else:
                    if compares_with_text(function):
                        logger.warning(
                            f"The hook '{list_hook_names([function])[0]}' for '{instrument}' "
                            f'\'{parameter}\' uses the text "True" or "False". Values are '
                            "True and False without quotes since version 5."
                        )
                    self._data[instrument][parameter][when].append(function)
                    # the unit can be another one now
                    self._tell_widgets("update_description", instrument, parameter)
                    return
        logger.info(
            f"Parameter {parameter} does not exist in instrument {instrument}, not adding parameter hook to {when}."
        )

    @ensure_parameter_and_instrument_exists
    def add_widget(self, instrument: str, parameter: str, widget) -> None:
        """Add a widget to a parameter.

        This enables automatic updating if the value changes.
        """
        hc_update = getattr(widget, "hc_update", None)
        if not callable(hc_update):
            logger.error(
                f"Widget '{widget.instrument}:{widget.parameter}' has no update function and cannot be added for automatic updates"
            )

        # don't add a widget twice
        if widget not in self._data[instrument][parameter]["widgets"]:
            self._data[instrument][parameter]["widgets"].append(widget)

    def add_save_format(
        self, format_name: str, save_fxn: Callable[[Dataset, str], None]
    ) -> None:
        """
        Add a save format for a dataset.

        Parameters
        ----------
        format_name
            Name of the new save format
        save_fxn
            The function used for the new save format. This function must
            take a Dataset object and a filename as argument.
        """
        if format_name.upper() in Dataset._built_in_save_formats:
            logger.warning(
                f"Cannot add save format '{format_name}'"
                f" because it is already included by default."
            )
            return

        if not callable(save_fxn):
            logger.error(
                f"Cannot add save format '{format_name}' because"
                f" the callback function argument is not callable."
            )
            return

        self.additional_save_formats[format_name] = save_fxn

    @ensure_instrument_exists
    def list_instrument_parameters(self, instrument) -> list[str]:
        """Compile a list of all the parameters for a specified instrument."""
        return [parameter for parameter in self._data[instrument]]

    @property
    def instruments(self):
        """Iterator over all instrument names in the app.

        This is a read-only property that provides a clean interface for
        iterating over instruments without directly accessing _data.

        Example
        -------
        .. code-block:: python

            for inst in app.instruments:
                print(inst)

        Yields
        ------
        str
            Instrument names
        """
        yield from self._data

    def list_instruments(self) -> list[str]:
        """Compile a list of all the instruments in the app."""
        if not self._data:
            return []
        return list(self.instruments)

    def _create_ipc_socket(self) -> str:
        """Create IPC socket for remote access.

        Returns:
            IPC address string
        """
        pid = os.getpid()

        # Platform-specific IPC address
        if self.computer == "Windows":
            ipc_address = "tcp://127.0.0.1:*"
        else:
            # Unix/Mac: use temp directory
            temp_dir = tempfile.gettempdir()
            ipc_address = f"ipc://{temp_dir}/hc_{pid}.sock"

        # Create ZMQ socket for IPC. Unlike REP it can answer the next client while
        # one still waits for the result of an instrument.
        self.zmq_ipc = self.zmq_context.socket(zmq.ROUTER)
        self.zmq_ipc.bind(ipc_address)

        if self.computer == "Windows":
            port = self.zmq_ipc.getsockopt(zmq.LAST_ENDPOINT)
            ipc_address = port.decode()
            logger.info(f"IPC socket bound to {ipc_address}:{port}")
        else:
            # Unix/Mac: do not use port
            logger.info(f"IPC socket bound to {ipc_address}")
        return ipc_address

    def _write_registry_file(self) -> None:
        """Write registry file with App metadata."""
        registry_dir = Path(user_cache_dir("hardware-control", "lbnl")) / "apps"
        registry_dir.mkdir(parents=True, exist_ok=True)

        pid = os.getpid()
        registry_file = registry_dir / f"app_{pid}.json"

        registry_data = {
            "app_name": self.app_name,
            "pid": pid,
            "ipc_address": self.ipc_address,
            "birth_time": self.birth_time.isoformat(),
            "platform": self.computer,
        }

        try:
            with open(registry_file, "w") as f:
                json.dump(registry_data, f, indent=2)
            logger.info(f"Registry file written to {registry_file}")
        except OSError as e:
            logger.warning(f"Failed to write registry file: {e}")

    def _cleanup_stale_registry_files(self) -> None:
        """Remove registry files for processes that no longer exist."""
        registry_dir = Path(user_cache_dir("hardware-control", "lbnl")) / "apps"
        if not registry_dir.exists():
            return

        cleaned = []
        for registry_file in registry_dir.glob("app_*.json"):
            try:
                with open(registry_file) as f:
                    data = json.load(f)

                pid = data.get("pid")
                if pid is None or not psutil.pid_exists(pid):
                    registry_file.unlink()
                    cleaned.append(registry_file)
            except (json.JSONDecodeError, OSError):
                # Invalid or inaccessible file, remove it
                try:
                    registry_file.unlink()
                    cleaned.append(registry_file)
                except OSError:
                    pass

        if cleaned:
            logger.info(f"Cleaned up {len(cleaned)} stale registry file(s)")

    def handle_ipc_request(self) -> None:
        """Handle IPC requests from remote clients (hc-query, hc-mcp).

        This enables remote querying and control of the App via ZMQ IPC.
        """
        while True:
            try:
                *client, request_json = self.zmq_ipc.recv_multipart(flags=zmq.NOBLOCK)
            except zmq.ZMQError:
                break  # no message available

            try:
                request = json.loads(request_json.decode(errors="replace"))
                response = self._process_ipc_command(request)
            except json.JSONDecodeError as e:
                response = {
                    "status": "error",
                    "message": f"Invalid JSON request: {e}",
                    "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                }
            except Exception as e:
                response = {
                    "status": "error",
                    "message": f"Internal error: {e}",
                    "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                }
            self._waiting_replies.append(
                (client, response, time.monotonic() + REPLY_TIMEOUT)
            )
        self._send_replies()

    def _send_replies(self) -> None:
        """Reply to the clients that don't have to wait for an instrument anymore."""
        still_waiting = []
        for client, response, deadline in self._waiting_replies:
            waiting = self._waiting_entries(response)
            if waiting and time.monotonic() < deadline:
                still_waiting.append((client, response, deadline))
                continue
            for entry in waiting:
                entry["status"] = "error"
                entry["result"] = str(Status.NO_ANSWER)
                entry["error"] = (
                    f"no answer within {REPLY_TIMEOUT:g} s, it can still happen later"
                )
            try:
                self.zmq_ipc.send_multipart(
                    [*client, self._reply_text(response).encode()]
                )
            except zmq.ZMQError as e:
                logger.warning(f"Cannot reply to a remote request: {e}")
        self._waiting_replies = still_waiting

    @staticmethod
    def _reply_text(response: dict) -> str:
        """Return a response as JSON, with an error for what JSON does not know."""

        def problem(content: Any) -> str | None:
            try:
                json.dumps(content, default=to_json)
            except (TypeError, ValueError, RecursionError) as e:
                return f"cannot send the value: {e}"
            return None

        if problem(response) is not None and isinstance(response.get("data"), list):
            entries = [
                entry
                if (error := problem(entry)) is None
                else {
                    "instrument": str(entry.get("instrument")),
                    "parameter": str(entry.get("parameter")),
                    "error": error,
                }
                for entry in response["data"]
            ]
            response = {**response, "data": entries}
        if (error := problem(response)) is not None:
            response = {"status": "error", "message": error}
        return json.dumps(response, default=to_json)

    @staticmethod
    def _waiting_entries(response: dict) -> list[dict]:
        """The entries of a response that have no result yet."""
        entries = response.get("data")
        if not isinstance(entries, list):
            return []
        return [
            entry
            for entry in entries
            if isinstance(entry, dict) and entry.get("status") == WAITING
        ]

    @staticmethod
    def _fill_entry(entry: dict) -> Callable[[Result], None]:
        """Create a function that puts a result into an entry of a response."""

        def on_result(result: Result) -> None:
            if entry["status"] != WAITING:
                return  # the client already got an answer
            entry["status"] = REPLY_STATUS.get(result.status, str(result.status))
            entry["result"] = str(result.status)
            if result.message:
                key = "error" if entry["status"] == "error" else "message"
                entry[key] = result.message
            logger.info(
                f"Remote request {result.instrument}.{result.name}: "
                f"{result.value}: {result.status} {result.message}"
            )

        return on_result

    def _process_ipc_command(self, request: dict) -> dict:
        """Process IPC command and return response.

        Args:
            request: Dict with version, command, and command-specific fields

        Returns:
            Response dict with status, timestamp, app_name, and data/message
        """
        command = request.get("command")
        logger.debug(f"IPC request received: {command}")

        if command == "access_info":
            return self._handle_access_info(request.get("token"))

        denied = self._check_access(command, request.get("token"))
        if denied:
            return denied

        # Dispatch to handler
        if command == "get_parameters":
            return self._handle_get_parameters(request.get("queries", []))
        elif command == "set_parameters":
            return self._handle_set_parameters(request.get("updates", []))
        elif command == "call_commands":
            return self._handle_call_commands(request.get("commands", []))
        elif command == "list_instruments":
            return self._handle_list_instruments()
        elif command == "list_parameters":
            return self._handle_list_parameters(request.get("instrument"))
        elif command == "app_info":
            return self._handle_app_info()
        elif command in SIMULATION_COMMANDS:
            return self._handle_simulation(command, request)
        else:
            return {
                "status": "error",
                "message": f"Unknown command: {command}",
                "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                "app_name": self.app_name,
            }

    def _check_access(self, command: str | None, token: str | None) -> dict | None:
        """Return an error response if the request is not allowed, or None if it is."""
        access = self.remote_access
        message = None
        if not access.check_token(token):
            logger.warning(f"Remote request '{command}' refused: invalid token")
            message = "Invalid or missing token, set HC_TOKEN"
        elif access.mode is AccessMode.OFF:
            message = "Remote access is off"
        elif access.mode is AccessMode.READ_ONLY and command in self.WRITE_COMMANDS:
            message = "Remote access is read-only"
        elif command in SIMULATION_COMMANDS and access.mode is not AccessMode.FULL:
            message = "The simulation needs full remote access"

        if message is None:
            return None
        return {
            "status": "error",
            "message": message,
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "app_name": self.app_name,
        }

    def _handle_access_info(self, token: str | None) -> dict:
        """Report the access mode, which is the only request allowed when off."""
        access = self.remote_access
        valid = access.check_token(token)
        return {
            "status": "success",
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "app_name": self.app_name,
            "data": {
                "access_mode": str(access.mode) if valid else None,
                "token_required": access.token_required,
                "token_valid": valid,
                "dummy": self.dummy is True,
            },
        }

    def _check_readable(self, instrument: str, parameter: str) -> str | None:
        """Return why a parameter cannot be read, or None if it can."""
        if instrument not in self._data:
            return f"Unknown instrument '{instrument}'"
        if parameter == "IGNORE":
            return None
        if parameter != "ONLINE" and not self.parameters_known(instrument):
            return f"Instrument '{instrument}' is offline"
        reads, sets, commands = self.get_instrument_parameters_and_commands(instrument)
        if parameter in commands:
            return f"'{parameter}' is a command, not a parameter"
        if parameter not in reads and parameter not in sets:
            return f"Unknown parameter '{parameter}' for instrument '{instrument}'"
        return None

    def _check_settable(
        self, instrument: str, parameter: str, value: Any
    ) -> str | None:
        """Return why a parameter cannot be set, or None if it can.

        This is only used for requests from other programs, which should get
        an error instead of having the request silently dropped.
        """
        if instrument not in self._data:
            return f"Unknown instrument '{instrument}'"
        if not self.parameters_known(instrument):
            return f"Instrument '{instrument}' is offline"
        reads, sets, commands = self.get_instrument_parameters_and_commands(instrument)
        if parameter in commands:
            return f"'{parameter}' is a command, not a parameter"
        if parameter not in sets:
            if parameter in reads:
                return f"'{parameter}' is read-only"
            return f"Unknown parameter '{parameter}' for instrument '{instrument}'"
        if "ONLINE" in self._data[instrument] and not self.is_online(instrument):
            return f"Instrument '{instrument}' is offline"
        return None

    def _check_callable(self, instrument: str, command: str) -> str | None:
        """Return why a command cannot be called, or None if it can."""
        if instrument not in self._data:
            return f"Unknown instrument '{instrument}'"
        if not self.parameters_known(instrument):
            return f"Instrument '{instrument}' is offline"
        _, _, commands = self.get_instrument_parameters_and_commands(instrument)
        if command not in commands:
            return f"Unknown command '{command}' for instrument '{instrument}'"
        if "ONLINE" in self._data[instrument] and not self.is_online(instrument):
            return f"Instrument '{instrument}' is offline"
        return None

    def _handle_get_parameters(self, queries: list[dict]) -> dict:
        """Handle get_parameters command.

        Args:
            queries: List of dicts with instrument and parameter keys

        Returns:
            Response dict with data array
        """
        data = []
        for query in queries:
            instrument = query.get("instrument")
            parameter = query.get("parameter")

            if not instrument or not parameter:
                data.append(
                    {
                        "instrument": instrument,
                        "parameter": parameter,
                        "error": "Missing instrument or parameter",
                    }
                )
                continue

            error = self._check_readable(instrument, parameter)
            if error:
                data.append(
                    {"instrument": instrument, "parameter": parameter, "error": error}
                )
                continue

            try:
                value = self.get_instrument_parameter(instrument, parameter)
                data.append(
                    {"instrument": instrument, "parameter": parameter, "value": value}
                )
            except Exception as e:
                data.append(
                    {
                        "instrument": instrument,
                        "parameter": parameter,
                        "error": str(e),
                    }
                )

        return {
            "status": "success",
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "app_name": self.app_name,
            "data": data,
        }

    def _handle_set_parameters(self, updates: list[dict]) -> dict:
        """Handle set_parameters command.

        Args:
            updates: List of dicts with instrument, parameter, and value keys

        Returns:
            Response dict with status array. The status of an entry is "waiting"
            until the instrument answers.
        """
        data = []
        for update in updates:
            instrument = update.get("instrument")
            parameter = update.get("parameter")
            value = update.get("value")

            if not instrument or not parameter or value is None:
                data.append(
                    {
                        "instrument": instrument,
                        "parameter": parameter,
                        "status": "error",
                        "error": "Missing instrument, parameter, or value",
                    }
                )
                continue

            error = self._check_settable(instrument, parameter, value)
            if error:
                data.append(
                    {
                        "instrument": instrument,
                        "parameter": parameter,
                        "status": "error",
                        "error": error,
                    }
                )
                continue

            entry = {
                "instrument": instrument,
                "parameter": parameter,
                "status": WAITING,
            }
            data.append(entry)
            try:
                self._send_set_request(
                    instrument, parameter, value, on_result=self._fill_entry(entry)
                )
            except Exception as e:
                entry.update(status="error", error=str(e))

        return {
            "status": "success",
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "app_name": self.app_name,
            "data": data,
        }

    def _handle_call_commands(self, commands: list[dict]) -> dict:
        """Handle call_commands command.

        Args:
            commands: List of dicts with instrument and command keys, and args
                for the arguments of a command that has some

        Returns:
            Response dict with status array. The status of an entry is "waiting"
            until the instrument answers.
        """
        data = []
        for item in commands:
            instrument = item.get("instrument")
            command = item.get("command")
            entry = {"instrument": instrument, "command": command}

            error = self._check_callable(instrument, command)
            if error:
                data.append({**entry, "status": "error", "error": error})
                continue

            entry["status"] = WAITING
            data.append(entry)
            try:
                self._send_command_request(
                    instrument,
                    command,
                    args=item.get("args", []),
                    on_result=self._fill_entry(entry),
                )
            except Exception as e:
                entry.update(status="error", error=str(e))

        return {
            "status": "success",
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "app_name": self.app_name,
            "data": data,
        }

    def _handle_list_instruments(self) -> dict:
        """Handle list_instruments command.

        Returns:
            Response dict with instruments array
        """
        instruments = self.list_instruments()

        return {
            "status": "success",
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "app_name": self.app_name,
            "data": instruments,
        }

    def _handle_list_parameters(self, instrument: str | None) -> dict:
        """Handle list_parameters command.

        Args:
            instrument: Name of instrument

        Returns:
            Response dict with parameters array
        """
        if not instrument:
            return {
                "status": "error",
                "message": "Missing instrument name",
                "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                "app_name": self.app_name,
            }

        if instrument not in self._data:
            return {
                "status": "error",
                "message": f"Unknown instrument '{instrument}'",
                "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                "app_name": self.app_name,
            }

        try:
            parameters = [
                p
                for p in self.list_instrument_parameters(instrument)
                if p != "__capabilities__"
            ]
            return {
                "status": "success",
                "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                "app_name": self.app_name,
                "data": parameters,
                **self._describe(instrument),
            }
        except Exception as e:
            return {
                "status": "error",
                "message": str(e),
                "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
                "app_name": self.app_name,
            }

    def _describe(self, instrument: str) -> dict:
        """What can be read and set, with types, units and limits, for other programs."""
        reads, sets, commands = self.get_instrument_parameters_and_commands(instrument)
        arguments = self._data[instrument]["__capabilities__"].get("arguments", {})
        return {
            "parameters": {
                name: {
                    **self.get_parameter_description(instrument, name).as_dict(),
                    "can_read": name in reads,
                    "can_set": name in sets,
                }
                for name in dict.fromkeys([*reads, *sets])
            },
            "commands": {
                name: {
                    argument: description.as_dict()
                    for argument, description in arguments.get(name, {}).items()
                }
                for name in commands
            },
        }

    def _handle_simulation(self, command: str, request: dict) -> dict:
        """Answer a request for the simulation, only in dummy mode."""
        now = datetime.datetime.now(datetime.UTC).isoformat()
        try:
            if self.dummy is not True:
                raise SimulationError(
                    "The simulation works only in dummy mode (--dummy)"
                )
            data = self._simulation_request(command, request)
        except SimulationError as e:
            message = str(e)
        except Exception as e:
            # e.g. of a simulator; the client still gets an answer
            logger.exception(f"Remote request {command} failed")
            message = f"{type(e).__name__}: {e}"
        else:
            self._log_simulation_request(command, request, data, None)
            return {
                "status": "success",
                "timestamp": now,
                "app_name": self.app_name,
                "data": data,
            }
        self._log_simulation_request(command, request, None, message)
        return {
            "status": "error",
            "message": message,
            "timestamp": now,
            "app_name": self.app_name,
        }

    @staticmethod
    def _log_simulation_request(
        command: str, request: dict, data: Any, error: str | None
    ) -> None:
        """Log a remote change of the simulation, as remote sets are logged."""
        instrument = request.get("instrument")
        if command == "trigger_fault":
            parameters = reprlib.repr(request.get("parameters") or {})
            what = f"{instrument} {request.get('fault')} {parameters}"
        elif command == "clear_faults":
            fault_id = request.get("id")
            what = "all" if fault_id is None else reprlib.repr(fault_id)
        elif command == "set_simulation":
            what = f"{instrument} {reprlib.repr(request.get('settings') or {})}"
        else:
            return  # only reads
        if error is not None:
            text = error if len(error) <= 200 else f"{error[:200]}..."
            outcome = f": refused: {text}"
        elif command == "trigger_fault":
            outcome = f": id {data['id']}"
        else:
            outcome = ""
        logger.info(f"Remote request {command} {what}{outcome}")

    def _simulation_request(self, command: str, request: dict) -> Any:
        """Do a request for the simulation; SimulationError if it is wrong."""
        sim = self.simulation
        instrument = request.get("instrument")
        if command == "list_faults":
            return sim.faults()
        if command == "trigger_fault":
            parameters = request.get("parameters") or {}
            if not isinstance(parameters, dict):
                raise SimulationError("parameters must be an object")
            return {"id": sim.trigger(instrument, request.get("fault"), **parameters)}
        if command == "clear_faults":
            fault_id = request.get("id")
            if fault_id is None:
                sim.clear()
                return {"cleared": "all"}
            # True or 1.9 must not clear fault 1
            if isinstance(fault_id, int) and not isinstance(fault_id, bool):
                number = fault_id
            elif isinstance(fault_id, str) and fault_id.strip().isdigit():
                number = int(fault_id)
            else:
                raise SimulationError(f"no fault with the id {fault_id!r}")
            sim.clear(number)
            return {"cleared": number}
        if command == "get_simulation":
            state = sim.state(instrument)
            try:
                settings = sim.settings(instrument)
            except SimulationError:
                settings = None  # no simulator
            active = [row for row in sim.active() if row["instrument"] == instrument]
            return {
                "settings": settings,
                "settings_text": self._settings_text(settings),
                "state": state,
                "active": active,
            }
        # set_simulation
        values = request.get("settings") or {}
        if not isinstance(values, dict):
            raise SimulationError("settings must be an object")
        current = sim.settings(instrument)
        values = {
            # an unknown one is refused by sim.settings with its name
            name: self._setting_value(name, value, current[name])
            if name in current
            else value
            for name, value in values.items()
        }
        settings = sim.settings(instrument, **values)
        return {"settings": settings, "settings_text": self._settings_text(settings)}

    @staticmethod
    def _settings_text(settings: dict | None) -> dict[str, str] | None:
        """The settings as Python text, since JSON turns {0: 5e6} into {"0": 5e6}."""
        if settings is None:
            return None
        return {name: repr(value) for name, value in settings.items()}

    @staticmethod
    def _setting_value(name: str, value: Any, current: Any) -> Any:
        """A setting from JSON; text for a setting that is no text is Python."""
        if not isinstance(value, str) or isinstance(current, str):
            return value
        try:
            # JSON has no dict with int keys, e.g. load={0: 5e6} of the CAEN
            return ast.literal_eval(value)
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            raise SimulationError(
                f"{name}: {value!r} is not a Python value, e.g. 2.5 or {{0: 5e6}}"
            ) from None

    def _handle_app_info(self) -> dict:
        """Handle app_info command.

        Returns:
            Response dict with app metadata
        """
        uptime = datetime.datetime.now(datetime.UTC) - self.birth_time
        instruments = self.list_instruments()

        info = {
            "app_name": self.app_name,
            "pid": os.getpid(),
            "birth_time": self.birth_time.isoformat(),
            "uptime_seconds": uptime.total_seconds(),
            "instrument_count": len(instruments),
            "instruments": instruments,
            "dummy": self.dummy is True,
        }

        return {
            "status": "success",
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "app_name": self.app_name,
            "data": info,
        }

    def close(self) -> None:
        """Closes the application.

        Safely closes the application by disconnecting all instruments and saving
        any data specified to save automatically before close.
        """
        self.stop()

        # Save the last rows of all datasets, after what is still being written
        self.writer.wait()
        for dataset in self.data_sets.values():
            dataset.close()
        self.settings_restore.close()
        self.writer.close()
        self.history.close()

        # Delete registry file
        try:
            registry_dir = Path(user_cache_dir("hardware-control", "lbnl")) / "apps"
            pid = os.getpid()
            registry_file = registry_dir / f"app_{pid}.json"
            if registry_file.exists():
                registry_file.unlink()
                logger.debug(f"Deleted registry file {registry_file}")
        except Exception as e:
            logger.warning(f"Error deleting registry file: {e}")

        # Close all ZMQ subscribers
        for name, subscriber in self.zmq_subscribers.items():
            try:
                subscriber.close()
                logger.debug(f"Closed ZMQ subscriber for '{name}'")
            except Exception as e:
                logger.warning(f"Error closing ZMQ subscriber for '{name}': {e}")

        # Close main ZMQ sockets
        try:
            self.zmq_publisher.close()
            logger.debug("Closed main ZMQ publisher")
        except Exception as e:
            logger.warning(f"Error closing main ZMQ publisher: {e}")

        try:
            self.zmq_info.close()
            logger.debug("Closed ZMQ info socket")
        except Exception as e:
            logger.warning(f"Error closing ZMQ info socket: {e}")

        # Close IPC socket
        try:
            self.zmq_ipc.close()
            logger.debug("Closed IPC socket")
        except Exception as e:
            logger.warning(f"Error closing IPC socket: {e}")

        # Terminate ZMQ context
        running = [
            t.name for t in self.threads if hasattr(t, "is_alive") and t.is_alive()
        ]
        if running:
            # term() would wait until these threads have closed their sockets
            logger.warning(f"Not closing the ZMQ context, still running: {running}")
            return
        try:
            self.zmq_context.term()
            logger.debug("Terminated ZMQ context")
        except Exception as e:
            logger.warning(f"Error terminating ZMQ context: {e}")

    @handle_file_operation
    def save_settings(self, filename: str | Path) -> None:
        """Save all settings as JSON.

        Parses out all set_value entries from app._data. The
        dictionary is then saved to a JSON file.

        Parameters
        ----------
        filename
            Name of file to save set_value entries to
        """
        settings = self.get_settings()
        with open(filename, "w") as file:
            json.dump(settings, file, default=to_json)
            logger.info(f"Saved all settings to file '{filename}'")

    def get_settings(self) -> dict[str, dict]:
        """Return the values that were set, for each instrument and parameter."""
        app_settings = {}
        for instrument in self.instruments:
            app_settings[instrument] = {}
            for parameter in self._data[instrument]:
                entry = self._data[instrument][parameter]
                # skip commands and internal keys (IGNORE and __capabilities__)
                if not isinstance(entry, dict) or "set_value" not in entry:
                    continue
                value = entry["set_value"]
                if value is not None:
                    app_settings[instrument][parameter] = value
        return app_settings

    def get_run_info(self) -> dict:
        """Return what is saved in data files about this start of the program."""
        return {
            "started": self.birth_time.timestamp(),
            "program": default_app_name(),
            "version": VERSION,
            "settings": storage.pack(self.get_settings()),
        }

    def _read_settings(self, instrument: str, filename: str | Path) -> dict:
        """Read the settings of an instrument from a JSON file.

        The file has a dictionary with the names of the parameters and their values. A
        file written by :meth:`save_settings`, with such a dictionary for every
        instrument, can also be used. The result is empty if the file cannot be read.
        """
        try:
            with open(filename) as file:
                settings = json.load(file)
        except (OSError, ValueError) as e:
            logger.error(
                f"Failed to read settings file '{filename}': {e}", exc_info=True
            )
            return {}
        if not isinstance(settings, dict):
            logger.error(f"The settings file '{filename}' has no dictionary")
            return {}
        logger.info(
            f"Settings for instrument '{instrument}' read from file '{filename}'."
        )
        # a file from save_settings has the settings of all instruments
        if isinstance(settings.get(instrument), dict):
            settings = settings[instrument]
        return settings

    def _apply_settings(
        self, instrument: str, settings: dict, skip_hooks: bool
    ) -> None:
        """Set many parameters, and what turns an output on last."""
        for parameter in settings_order(settings):
            if parameter not in self._data[instrument]:
                logger.warning(
                    f"{parameter} not found in {instrument}. Settings for {parameter} were not set."
                )
                continue
            value = settings[parameter]
            try:
                self.set_instrument_parameter(
                    instrument, parameter, value, skip_hooks=skip_hooks
                )
            except Exception:  # e.g. in a hook: still set the others
                logger.exception(
                    f"Could not set {parameter} of {instrument} to {value}"
                )

    def _load_settings_files(self, instrument: str) -> None:
        """Send the settings of all files, as one, so that outputs are last."""
        settings = {}
        for filename in self._settings_files[instrument]:
            settings.update(self._read_settings(instrument, filename))
        self._apply_settings(instrument, settings, skip_hooks=False)

    @ensure_instrument_exists
    def load_settings_hook(
        self, instrument: str, filename: str | Path, skip_hooks: bool = True
    ) -> Callable[[Any], Any]:
        """Return a hook that sends the settings in a JSON file to an instrument.

        See :meth:`add_load_settings_hook` for the file. Parameters that are not in the
        file are unchanged.
        """

        def hook_function(value):
            self._apply_settings(
                instrument, self._read_settings(instrument, filename), skip_hooks
            )
            return value

        return hook_function

    @ensure_instrument_exists
    def add_load_settings_hook(self, instrument: str, filename: str | Path) -> None:
        """Send the settings in a file whenever the instrument comes online.

        This also happens each time the instrument was offline for a moment. The
        functions of :meth:`on_online` are called before. If
        the file has a parameter that turns an output on (e.g. ``CH1_ENABLE``), the
        output is turned on again then, after all other settings are sent. Remove
        the parameter from the file if you don't want this.

        Parameters
        ----------
        filename
            Name of a JSON file with a dictionary of parameters and values, or a file
            from :meth:`save_settings`. If several files have the same parameter, the
            last one is used.
        """
        self._settings_files[instrument].append(filename)
