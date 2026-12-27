"""Code to enable running and connecting to instruments on a different computer.

The App and the remote program share a single connection, which the App opens. The
messages are the ones in :mod:`hardware_control.base.messages`:

- After connecting, the App sends ``Hello``. The remote program answers with
  ``Welcome``, which lists the parameters and commands, or with ``Refused``.
- Then the App sends ``Get``, ``Set`` and ``Command``, like to an instrument in its own
  program, and gets ``Value`` and ``Answer``.
- For a stream, the App sends ``Subscribe``, and then ``More`` each time it has room for
  more arrays. It gets every one as ``Data``.
- ``Descriptions`` reports new limits, and ``Stop`` that the App was closed.

ZMQ itself checks that the other end is still there, also while the remote program waits
for a slow instrument.
"""

from functools import lru_cache
import hashlib
import logging
import time
from typing import Any
import uuid

from setproctitle import setproctitle
import zmq
from zmq.auth.thread import ThreadAuthenticator
from zmq.utils import z85
from zmq.utils.monitor import recv_monitor_message

from . import messages, zmq_helper
from .error_handling import safe_cleanup
from .Instrument import Instrument
from .messages import (
    Data,
    Descriptions,
    FromRemote,
    Hello,
    Message,
    MessageError,
    More,
    Refused,
    Simulation,
    SimulationReply,
    Stop,
    Subscribe,
    ToRemote,
    VersionError,
    Welcome,
)
from .parameter import Parameter
from .stream import AppReceiver
from ..simulation.app_simulation import _describe as describe_fault
from ..simulation.clock import Clock
from .zmq_helper import (
    add_ZMQ_message_to_queue,
    adapter_step,
    check_adapter_online,
    finish_requests,
)

logger = logging.getLogger(__name__)

# seconds between two attempts to connect
RETRY_INTERVAL = 1.0
# seconds between two questions if another App still uses the instrument
BUSY_INTERVAL = 5.0
# seconds without an answer until we check if the other end is version 4
OLD_VERSION_TIME = 3.0
# milliseconds between two checks if the other end is still there, and until it is gone
HEARTBEAT_INTERVAL = 2000
HEARTBEAT_TIMEOUT = 10000
# Larger arrays are sent in parts of this many bytes. ZMQ checks between two parts if the
# other end is still there, so even a slow network must need less than the timeout above.
PART_SIZE = 2**20
# seconds between two checks if the App is still there while we wait for it
APP_CHECK_INTERVAL = 1.0
# milliseconds between two checks for new data of a stream from another thread
STREAM_INTERVAL = 10
# a token that is shorter can be guessed
MIN_TOKEN_LENGTH = 16
# a question that version 4 answers and version 5 ignores
OLD_VERSION_QUESTION = [b"", b"VERSION"]


@lru_cache
def token_keys(token: str) -> tuple[bytes, bytes]:
    """The public and secret key for ZMQ, calculated from a token.

    Both ends use the same keys. This is slow on purpose, so that nobody can try many
    tokens.
    """
    key = hashlib.scrypt(
        token.encode(), salt=b"hardware-control", n=2**14, r=8, p=1, dklen=32
    )
    secret = z85.encode(key)
    return zmq.curve_public(secret), secret


def check_token(token: str | None, name: str) -> None:
    """Raise an error for an empty token, and warn about a short one."""
    if token is None:
        return
    if not isinstance(token, str) or not token:
        raise ValueError(f"'{name}': the token must be a text, or None for no token")
    if len(token) < MIN_TOKEN_LENGTH:
        logger.warning(
            f"'{name}': the token is short and easy to guess, use at least "
            f"{MIN_TOKEN_LENGTH} characters"
        )


def set_heartbeat(socket: zmq.Socket) -> None:
    """Let ZMQ notice within seconds if the other end is gone."""
    socket.setsockopt(zmq.HEARTBEAT_IVL, HEARTBEAT_INTERVAL)
    socket.setsockopt(zmq.HEARTBEAT_TIMEOUT, HEARTBEAT_TIMEOUT)


class SameToken:
    """Accept only clients that have the keys of our token."""

    def __init__(self, public: bytes) -> None:
        self.public = public

    def callback(self, domain: str, key: bytes) -> bool:
        return key == self.public


class AppSocket:
    """Send messages to the App that uses the instrument, if there is one."""

    part_size = PART_SIZE

    def __init__(self, socket: zmq.Socket) -> None:
        self.socket = socket
        # report if the App is gone, and never wait for it
        socket.setsockopt(zmq.ROUTER_MANDATORY, 1)
        socket.setsockopt(zmq.SNDTIMEO, 0)
        # how ZMQ calls the connection to the App
        self.client: bytes | None = None
        # the App was not there anymore when we sent the last message
        self.lost = False

    def send_multipart(self, parts: list, copy: bool = True) -> None:
        if self.client is not None:
            self.lost = not self.send_to(self.client, parts, copy)

    def send_to(self, client: bytes, parts: list, copy: bool = True) -> bool:
        """Send a message to any client. Return False if it is gone."""
        try:
            self.socket.send_multipart([client, *parts], copy=copy)
        except zmq.Again:
            logger.warning("Too many messages wait for the app, dropping one")
        except zmq.ZMQError as e:
            if e.errno != zmq.EHOSTUNREACH:
                raise
            return False
        return True


class ZMQSingleInstrument:
    """Wraps an instrument so that another app can connect to it.

    This is meant to be run outside the app, e.g., on another computer. It opens the
    address and waits for an App that uses
    :meth:`~hardware_control.base.App.App.add_remote_instrument`. The App can be started
    before or after this program, and connects again if one of the two was restarted.

    Creating a :class:`ZMQSingleInstrument` runs the instrument and only returns when the
    connected App is closed, or with Ctrl-C.

    Without a token there is no protection: anyone who can reach the address can control
    the instrument, so only do this on a private network. With a token, only an App
    with the same token can connect, and all data is encrypted. The token itself is never
    sent.

    Parameters
    ----------
    instrument
        An instrument driver
    address
        The address to listen at, in "<ipaddress>:<portnumber>" format
    token
        A long random text that the App also needs, for example from
        ``python -c "import secrets; print(secrets.token_urlsafe())"``
    keep_running
        Wait for the next App when the App is closed, instead of returning
    dummy
        Run the instrument in dummy mode, with its simulator. Only an App in dummy mode
        can use it then, and only an App that is not in dummy mode can use it without.
    """

    def __init__(
        self,
        instrument: Instrument,
        address: str,
        token: str | None = None,
        keep_running: bool = False,
        dummy: bool = False,
    ) -> None:
        check_token(token, instrument.name)
        self.instrument = instrument
        self.name = instrument.name
        self.keep_running = keep_running
        self.dummy = dummy
        self.clock = Clock()
        # Apps of the other mode that were refused, to log this once for each
        self._refused_apps: set[str] = set()
        # errors of requests without an answer that were logged, to log them once
        self._simulation_errors: set[str] = set()
        if dummy:
            self._start_simulation()
        self.online = False
        self.next_connection_check = 0.0
        self.app_closed = False
        # the App that uses the instrument
        self.app = ""
        self._sent_descriptions: dict[str, Parameter] = {}
        # data of streams that waits for the App
        self.stream_data: dict[str, AppReceiver] = {}
        self._unsendable: set[str] = set()
        self._next_app_check = 0.0

        # Set process title for easier identification in process lists
        setproctitle(f"hardware-control-remote-{self.name}")

        # priority queues for incoming commands
        self.priority_queue = {0: [], 1: [], 2: []}

        self.zmq_context = zmq.Context()
        self.authenticator = None
        try:
            self.zmq_socket = self.zmq_context.socket(zmq.ROUTER)
            # some time to deliver the last messages
            self.zmq_socket.linger = 1000
            set_heartbeat(self.zmq_socket)
            if token is None:
                logger.info(
                    f"'{self.name}' has no token: anyone who can reach {address} can "
                    "control it"
                )
            else:
                self._use_token(token)
            self.zmq_publisher = AppSocket(self.zmq_socket)
            self.zmq_socket.bind(f"tcp://{address}")
            logger.info(f"'{self.name}' is waiting for an app at {address}")

            self.poller = zmq.Poller()
            self.poller.register(self.zmq_socket, zmq.POLLIN)
            while not self.app_closed or keep_running:
                adapter_step(self, self.poller)
                self._send_streams()
                self._send_descriptions()
                if self.app_closed:
                    self._disconnect_app()
        finally:
            safe_cleanup("Closing the instrument", self.instrument.close, self.name)
            self._cleanup_zmq_resources()

    def _start_simulation(self) -> None:
        self.instrument._dummy = True
        try:
            self.instrument.start_simulation(self.clock)
        except Exception as e:
            # it runs on, as in an App in dummy mode
            logger.error(f"{self.name}: runs without its simulator: {e}")
            self.instrument._clock = self.clock
            self.instrument._simulator = None

    def _clear_faults(self) -> None:
        """The faults and the world values belong to the App that started them."""
        now = self.clock.now()
        for fault_id in list(self.instrument.active_faults()):
            self.instrument.clear_fault(fault_id, now)
            logger.info(f"'{self.name}': fault {fault_id} of the last app was cleared")
        self.instrument.clear_world_values()

    @property
    def max_poll_timeout(self) -> int:
        """Milliseconds to wait for messages before looking for new data of a stream."""
        return STREAM_INTERVAL if self.stream_data else zmq_helper.POLL_TIMEOUT_MS

    def _use_token(self, token: str) -> None:
        public, secret = token_keys(token)
        self.authenticator = ThreadAuthenticator(self.zmq_context)
        self.authenticator.start()
        self.authenticator.configure_curve_callback(
            domain="*", credentials_provider=SameToken(public)
        )
        self.zmq_socket.curve_server = True
        self.zmq_socket.curve_publickey = public
        self.zmq_socket.curve_secretkey = secret

    def read_messages(self) -> None:
        """Handle new connections and add all other messages to the queue."""
        while not self.app_closed:
            try:
                client, first, *parts = self.zmq_socket.recv_multipart(
                    flags=zmq.NOBLOCK
                )
            except zmq.Again:
                return
            except ValueError:
                continue  # not from hardware-control
            if [first, *parts] == OLD_VERSION_QUESTION:
                continue
            try:
                message = messages.decode(parts, ToRemote)
            except VersionError as e:
                logger.error(f"'{self.name}': an app tried to connect, but {e}")
                # version 4 shows this in its log
                self.zmq_publisher.send_to(
                    client, [b"", b"this instrument uses version 5, please update"]
                )
                continue
            except MessageError as e:
                logger.error(f"'{self.name}' got a message it cannot read: {e}")
                continue
            if isinstance(message, Hello):
                self._connect_app(client, first, message)
            elif client != self.zmq_publisher.client:
                logger.debug(f"Got {message} from an app that was replaced")
            elif isinstance(message, Stop):
                self.app_closed = True
                self._stop_streams()
            elif isinstance(message, Subscribe):
                self._subscribe(message)
            elif isinstance(message, More):
                if message.stream in self.stream_data:
                    self.stream_data[message.stream].wanted += message.count
            elif isinstance(message, Simulation):
                self._simulate(client, message)
            else:
                add_ZMQ_message_to_queue(self, message)

    def _reply(self, client: bytes, message: Message) -> None:
        self.zmq_publisher.send_to(
            client, [messages.topic(self.name), *messages.encode(message)]
        )

    def _subscribe(self, message: Subscribe) -> None:
        """Send the data of a stream to the App, or stop it."""
        stream = self.instrument.streams.get(message.stream)
        if stream is None:
            logger.error(f"'{self.name}' has no stream '{message.stream}'")
            return
        # what is still on its way was already counted
        old = self._stop_stream(message.stream)
        if message.mode == "off":
            return
        receiver = AppReceiver(
            f"stream '{stream.name}' of '{self.name}'",
            message.mode == "every",
            self._wait_for_app,
        )
        if old is not None:
            receiver.wanted = old.wanted
            receiver.dropped = old.dropped
        self.stream_data[stream.name] = receiver
        stream.add(receiver)

    def _stop_stream(self, name: str) -> AppReceiver | None:
        receiver = self.stream_data.pop(name, None)
        if receiver is not None:
            self.instrument.streams[name].remove(receiver)
            receiver.close()
        return receiver

    def _stop_streams(self) -> None:
        """The App is gone. A driver that waits for it continues."""
        for name in list(self.stream_data):
            self._stop_stream(name)

    def _send_streams(self) -> None:
        """Send what the App has room for."""
        for name, receiver in list(self.stream_data.items()):
            while receiver.wanted > 0 and (data := receiver.take()) is not None:
                try:
                    messages.send(
                        self.zmq_publisher,
                        self.name,
                        Data(name, data, receiver.dropped),
                        copy_arrays=False,
                    )
                except MessageError as e:
                    if name not in self._unsendable:
                        logger.error(f"'{self.name}': {name}: {e}")
                        self._unsendable.add(name)
                    continue
                self._unsendable.discard(name)
                receiver.wanted -= 1
        if self.zmq_publisher.lost:
            self._stop_streams()

    def _wait_for_app(self) -> None:
        """Called while the driver has to wait until the App has room for more data."""
        self._send_streams()
        if self.poller.poll(timeout=zmq_helper.POLL_TIMEOUT_MS):
            self.read_messages()
        if time.monotonic() >= self._next_app_check:
            check_adapter_online(self, repeat=True)
            self._next_app_check = time.monotonic() + APP_CHECK_INTERVAL
        self._send_streams()

    def _connect_app(self, client: bytes, topic: bytes, hello: Hello) -> None:
        """Use a new App. This replaces an earlier one, e.g. one that crashed."""
        if topic != messages.topic(self.name):
            self._reply(
                client,
                Refused(f"the instrument there is '{self.name}'", dummy=self.dummy),
            )
            return
        if hello.dummy != self.dummy:
            self._refuse_other_mode(client, hello)
            return
        old = self.zmq_publisher.client
        if old is not None and hello.app != self.app:
            # the other App can have crashed, which we only notice when we send something
            check_adapter_online(self, repeat=True)
            if self.zmq_publisher.lost:
                logger.warning(f"'{self.name}': the app that used it is gone")
            elif not hello.replace:
                self._reply(
                    client, Refused("another app uses it", busy=True, dummy=self.dummy)
                )
                return
            else:
                logger.warning(
                    f"'{self.name}': another app connected, no longer listening to the first one"
                )
                self._reply(
                    old, Refused("another app uses it now", busy=True, dummy=self.dummy)
                )
        if client != old:
            # The App already reported these as failed when it lost the connection
            self.priority_queue = {0: [], 1: [], 2: []}
        self._stop_streams()
        if hello.app != self.app:
            self._clear_faults()
        self.zmq_publisher.client = client
        self.zmq_publisher.lost = False
        self.app = hello.app
        logger.info(f"'{self.name}': an app connected")

        self._sent_descriptions = dict(self.instrument.descriptions)
        reads, sets, commands = self.instrument.list_parameters()
        self._reply(
            client,
            Welcome(
                reads,
                sets,
                commands,
                self._describe(self._sent_descriptions),
                {
                    command: self._describe(arguments)
                    for command, arguments in self.instrument.command_arguments.items()
                },
                list(self.instrument.streams),
                dummy=self.dummy,
            ),
        )
        check_adapter_online(self, repeat=True)

    def _simulate(self, client: bytes, request: Simulation) -> None:
        """Answer a request of the App for the simulation, right away.

        A request with number 0 gets no answer, e.g. the values of a world.
        """
        if request.number == 0:
            try:
                self._simulation(request.action, request.arguments)
            except Exception as e:
                # e.g. many events of a world with a wrong fault: log it once
                error = f"{request.action}: {type(e).__name__}: {e}"
                if error not in self._simulation_errors:
                    self._simulation_errors.add(error)
                    logger.error(f"'{self.name}': error of the simulation: {error}")
            return
        try:
            reply = SimulationReply(
                request.number, self._simulation(request.action, request.arguments)
            )
        except ValueError as e:
            reply = SimulationReply(request.number, error=str(e))
        except Exception as e:
            logger.exception(f"'{self.name}': error of the simulation")
            reply = SimulationReply(request.number, error=f"{type(e).__name__}: {e}")
        try:
            self._reply(client, reply)
        except MessageError as e:
            error = f"the answer cannot be sent: {e}"
            self._reply(client, SimulationReply(request.number, error=error))

    def _simulation(self, action: str, arguments: dict[str, Any]) -> Any:
        """The result of a request for the simulation; ValueError if it fails."""
        if not self.dummy:
            raise ValueError("it does not run in dummy mode")
        instrument = self.instrument
        simulator = instrument._simulator
        now = self.clock.now()
        if action == "faults":
            return {
                name: {
                    "parameters": describe_fault(fault),
                    "description": fault.description,
                }
                for name, fault in instrument.simulation_faults().items()
            }
        if action == "active":
            return [
                [fault_id, name, params]
                for fault_id, (name, params) in instrument.active_faults().items()
            ]
        if action == "trigger":
            instrument.trigger_fault(
                int(arguments["fault_id"]),
                arguments["fault"],
                dict(arguments.get("parameters", {})),
                now,
            )
            return None
        if action == "clear":
            fault_id = arguments.get("fault_id")
            ids = instrument.active_faults() if fault_id is None else [int(fault_id)]
            for one in list(ids):
                instrument.clear_fault(one, now)
            return None
        if action == "world":
            for parameter in arguments.get("values", {}):
                known = (
                    parameter in instrument.read_commands
                    or parameter in instrument.dummy_returns
                    or parameter in instrument.descriptions
                )
                error = f"the world sets {parameter!r}, but {self.name} has no parameter {parameter!r}"
                if not known and error not in self._simulation_errors:
                    self._simulation_errors.add(error)
                    logger.warning(f"'{self.name}': {error}")
            instrument.set_world_values(
                dict(arguments.get("values", {})), replace=bool(arguments.get("clear"))
            )
            return None
        if action == "state":
            if simulator is None:
                return {}
            with simulator.lock:
                return simulator.state()
        if action == "settings":
            if simulator is None:
                raise ValueError(f"{self.name} has no simulator")
            if values := arguments.get("values"):
                simulator.update_settings(now, **values)
            with simulator.lock:
                return dict(simulator.settings)
        raise ValueError(f"unknown request {action!r} for the simulation")

    def _refuse_other_mode(self, client: bytes, hello: Hello) -> None:
        """An App of the other mode must not use the instrument; its App stays."""
        if self.dummy:
            reason = "it runs in dummy mode and the app does not"
        else:
            reason = "the app runs in dummy mode and it does not"
        if hello.app not in self._refused_apps:
            self._refused_apps.add(hello.app)
            logger.error(f"'{self.name}': refused an app, {reason}")
        self._reply(client, Refused(reason, dummy=self.dummy, dummy_differs=True))

    def _disconnect_app(self) -> None:
        logger.info(f"'{self.name}': the app was closed")
        finish_requests(self)
        self.zmq_publisher.client = None
        self.app = ""
        if self.keep_running:
            self.app_closed = False

    @staticmethod
    def _describe(descriptions: dict[str, Parameter]) -> dict[str, dict]:
        return {name: d.as_dict() for name, d in descriptions.items()}

    def _send_descriptions(self) -> None:
        """Tell the App if the driver changed something, e.g. a limit."""
        if self.instrument.descriptions == self._sent_descriptions:
            return
        self._sent_descriptions = dict(self.instrument.descriptions)
        if self.zmq_publisher.client is not None:
            self._reply(
                self.zmq_publisher.client,
                Descriptions(self._describe(self._sent_descriptions)),
            )

    def _cleanup_zmq_resources(self) -> None:
        """Clean up ZMQ sockets and context for the single instrument."""
        safe_cleanup("ZMQ socket cleanup", self.zmq_socket.close, self.name)
        if self.authenticator is not None:
            safe_cleanup("Token cleanup", self.authenticator.stop, self.name)
        safe_cleanup("ZMQ context cleanup", self.zmq_context.term, self.name)


class ZMQRemoteAdapter:
    """The app's connection to an instrument that runs in another program.

    The remote program does not need to be running: :meth:`check`, which the
    app calls regularly, connects as soon as it is available, notices when it
    is gone, and connects again when it comes back.

    If another App connects to the same instrument, it is offline for this App until the
    other one is closed or the remote program was started again.

    Parameters
    ----------
    name
        The name of the instrument
    address
        The "<ipaddress>:<port>" of the remote program
    context
        The ZMQ context of the app
    token
        The token of the remote program, None if it has none
    dummy
        True if the App runs in dummy mode. The instrument is only used if the remote
        program runs in the same mode; otherwise :attr:`dummy_differs` is True.

    Raises
    ------
    zmq.ZMQError
        If the address is not valid
    ValueError
        If the token is not valid
    """

    def __init__(
        self,
        name: str,
        address: str,
        context: Any,
        token: str | None = None,
        dummy: bool = False,
    ) -> None:
        check_token(token, name)
        self.name = name
        self.address = address
        self.context = context
        self.token = token
        self.dummy = dummy
        # the remote program runs in the other mode, so the App does not use it
        self.dummy_differs = False
        # a dummy App only takes the instrument from another App once it knows that
        # the remote program runs in dummy mode; version 5.0 may run real hardware
        self._remote_dummy = False
        # answers to Simulation, by number, and the numbers that are waited for
        self.simulation_replies: dict[int, SimulationReply] = {}
        self._expected: set[int] = set()
        self._number = 0
        # until then requests for the simulation fail at once, since one was too slow
        self.simulation_quiet_until = 0.0
        # the remote program can tell a lost connection from another App
        self.app = uuid.uuid4().hex

        self.connected = False
        self.replaced = False  # another app uses the instrument
        # names of the parameters to read, to set, and of the commands
        self.parameters: tuple[list[str], list[str], list[str]] | None = None
        self.descriptions: dict[str, Parameter] = {}
        self.arguments: dict[str, dict[str, Parameter]] = {}
        self.streams: list[str] = []
        # receives values from the remote instrument
        self.subscriber: zmq.Socket | None = None

        self._monitor: zmq.Socket | None = None
        self._lost = False
        self._handshake = False
        self._next_try = 0.0
        self._next_hello = 0.0
        self._ask_version = 0.0
        self._last_error = ""
        self._world_dropped = False
        self._start()

    def _start(self) -> None:
        """Open a new connection. ZMQ tries until the remote program is running."""
        self._close()
        self._handshake = False
        self._next_hello = 0.0
        # another program can run at the address now, e.g. version 5.0
        self._remote_dummy = False
        self.subscriber = self.context.socket(zmq.DEALER)
        self.subscriber.linger = 0
        # the GUI must never wait for the remote program
        self.subscriber.setsockopt(zmq.SNDTIMEO, 0)
        self.subscriber.setsockopt(zmq.RECONNECT_IVL, int(RETRY_INTERVAL * 1000))
        set_heartbeat(self.subscriber)
        if self.token is not None:
            public, secret = token_keys(self.token)
            self.subscriber.curve_serverkey = public
            self.subscriber.curve_publickey = public
            self.subscriber.curve_secretkey = secret
        self._monitor = self.subscriber.get_monitor_socket()
        try:
            self.subscriber.connect(f"tcp://{self.address}")
        except zmq.ZMQError:
            self._close()
            raise

    def _close(self, linger: int = 0) -> None:
        self.connected = False
        if self.subscriber is not None:
            self.subscriber.disable_monitor()
            self._monitor.close(0)
            self.subscriber.close(linger)
            self.subscriber = None

    def _retry_later(self, error: str = "", interval: float | None = None) -> None:
        """Log an error (only once) and connect again after some time."""
        if error and error != self._last_error:
            logger.error(f"Remote instrument '{self.name}' at {self.address}: {error}")
            self._last_error = error
        self._close()
        self._next_try = time.monotonic() + (
            RETRY_INTERVAL if interval is None else interval
        )

    def send(self, message: Message) -> None:
        """Send a message to the instrument. This does not wait.

        Raises
        ------
        zmq.Again
            If too many messages are waiting already
        """
        if self.subscriber is not None:
            messages.send(self.subscriber, self.name, message)

    def ask_simulation(self, action: str, arguments: dict[str, Any]) -> int:
        """Send a request for the simulation; the reply has the returned number.

        Raises
        ------
        RuntimeError
            If it cannot be sent
        """
        self._number += 1
        try:
            self.send(Simulation(self._number, action, arguments))
        except (zmq.ZMQError, MessageError) as e:
            raise RuntimeError(f"the request cannot be sent: {e}") from None
        self._expected.add(self._number)
        return self._number

    def tell_simulation(self, action: str, arguments: dict[str, Any]) -> None:
        """Send a request for the simulation that gets no answer.

        Raises
        ------
        RuntimeError
            If it cannot be sent
        """
        try:
            self.send(Simulation(0, action, arguments))
        except (zmq.ZMQError, MessageError) as e:
            raise RuntimeError(f"the request cannot be sent: {e}") from None

    def push_world(self, values: dict[str, Any], clear: bool = False) -> None:
        """Send the values of a world of the App, without an answer.

        ``clear`` forgets the values that were sent before. A value that
        cannot be sent, e.g. because too many messages wait, is dropped:
        the world sends new ones soon.
        """
        arguments: dict[str, Any] = {"values": values}
        if clear:
            arguments["clear"] = True
        try:
            self.send(Simulation(0, "world", arguments))
        except (zmq.ZMQError, MessageError) as e:
            # a warning once, the world tries again every step
            log = logger.debug if self._world_dropped else logger.warning
            log(f"'{self.name}': the values of the world were dropped: {e}")
            self._world_dropped = True
        else:
            self._world_dropped = False

    def forget_simulation(self, number: int) -> None:
        """Drop the reply to a request, also one that arrives later."""
        self._expected.discard(number)
        self.simulation_replies.pop(number, None)

    def check(self) -> bool:
        """Do the next step to connect, or to check the connection, without waiting.

        Returns
        -------
        bool
            True if :attr:`connected` changed
        """
        was_connected = self.connected
        now = time.monotonic()
        if self.subscriber is None:
            if now >= self._next_try:
                self._start()
            return False
        self._read_monitor()
        if self._lost:
            self._lost = False
            self.connected = False
        if self.connected or self.subscriber is None:
            return self.connected is not was_connected

        if self._handshake and now >= self._next_hello:
            # don't take the instrument back from the other app
            replace = not self.replaced and (self._remote_dummy or not self.dummy)
            self.send(Hello(self.app, replace=replace, dummy=self.dummy))
            self._next_hello = now + BUSY_INTERVAL if self.replaced else float("inf")
        if self._handshake and now >= self._ask_version:
            self.subscriber.send_multipart(OLD_VERSION_QUESTION)
            self._ask_version = float("inf")
        self._read_reply()
        return self.connected is not was_connected

    def _read_monitor(self) -> None:
        """Handle what ZMQ reports about the connection."""
        while self.subscriber is not None:
            try:
                event = recv_monitor_message(self._monitor, zmq.NOBLOCK)["event"]
            except zmq.Again:
                return
            if event == zmq.EVENT_HANDSHAKE_SUCCEEDED:
                self._handshake = True
                self._ask_version = time.monotonic() + OLD_VERSION_TIME
            elif event in (
                zmq.EVENT_HANDSHAKE_FAILED_NO_DETAIL,
                zmq.EVENT_HANDSHAKE_FAILED_PROTOCOL,
                zmq.EVENT_HANDSHAKE_FAILED_AUTH,
            ):
                self._retry_later("the token is different, or only set on one side")
            elif event == zmq.EVENT_DISCONNECTED:
                # messages that are still waiting must not arrive later
                self._retry_later()

    def _read_reply(self) -> None:
        """Handle the replies to Hello."""
        while not self.connected and self.subscriber is not None:
            try:
                _, parts = messages.receive(self.subscriber)
            except zmq.Again:
                return
            try:
                message = messages.decode(parts, FromRemote)
            except MessageError as e:
                self._retry_later(str(e))
                return
            self.handle(message)

    def handle(self, message: Message) -> None:
        """Handle a message about the connection."""
        if isinstance(message, Welcome | Refused) and message.dummy != self.dummy:
            if isinstance(message, Welcome) or message.dummy_differs:
                self._other_mode(message.dummy)
                return
        if isinstance(message, Welcome):
            self._remote_dummy = message.dummy
            self.dummy_differs = False
            self.parameters = (message.reads, message.sets, message.commands)
            self._describe(self.descriptions, message.descriptions)
            self.arguments = {
                command: self._describe({}, arguments)
                for command, arguments in message.arguments.items()
            }
            self.streams = message.streams
            self.connected = True
            self.replaced = False
            self._last_error = ""
        elif isinstance(message, Descriptions):
            self._describe(self.descriptions, message.descriptions)
        elif isinstance(message, SimulationReply):
            if message.number in self._expected:
                self._expected.discard(message.number)
                self.simulation_replies[message.number] = message
        elif (
            isinstance(message, Refused)
            and message.busy
            and message.dummy
            and self.dummy
            and not self._remote_dummy
        ):
            # the first Hello did not replace the other App, the next one does
            self._remote_dummy = True
            self._next_hello = 0.0
        elif isinstance(message, Refused) and message.busy:
            if not self.replaced:
                logger.error(
                    f"Another app now uses the remote instrument '{self.name}' at "
                    f"{self.address}: it is offline in this one"
                )
            self.replaced = True
            self._lost = self.connected
            self._next_hello = time.monotonic() + BUSY_INTERVAL
        elif isinstance(message, Refused):
            self._retry_later(message.reason)

    def _other_mode(self, remote_dummy: bool) -> None:
        """The remote program runs in the other mode: keep it offline."""
        self.dummy_differs = True
        if remote_dummy:
            error = "it runs in dummy mode and this App does not"
        else:
            error = "this App runs in dummy mode and it does not"
        self._retry_later(f"{error}, so it stays offline", BUSY_INTERVAL)

    @staticmethod
    def _describe(old: dict[str, Parameter], new: dict[str, dict]) -> dict:
        """Replace the descriptions in a dictionary that the App uses already."""
        old.clear()
        old.update({name: Parameter.from_dict(data) for name, data in new.items()})
        return old

    def join(self) -> None:
        """Duck type to make this class behave similar to a Thread.

        For normal instruments App keeps a list of threads and calls
        `.join` on all of them at the end of the program. We mimic
        this function, so that we can handle a remote instrument the
        same way. Here we tell the remote program that the App is closed.
        """
        if self.connected:
            logger.info(f"{self.name} stopping remote")
            try:
                self.send(Stop())
            except zmq.ZMQError as e:
                logger.warning(f"Error during remote stop for '{self.name}': {e}")
        # time to deliver it
        self._close(linger=1000)
