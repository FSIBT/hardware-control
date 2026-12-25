"""Code to enable running and connecting to instruments on a different computer."""

import json
import logging
import time
from typing import Any

import zmq
from setproctitle import setproctitle

from .error_handling import safe_cleanup
from .Instrument import Instrument
from .zmq_helper import CONNECTION_CHECK_INTERVAL, adapter_step, check_adapter_online

logger = logging.getLogger(__name__)

# seconds without any sign of life until a remote instrument is offline. A
# program that is waiting for a slow instrument does not answer.
REMOTE_TIMEOUT = 30.0
# seconds until a new subscription receives messages
SUBSCRIBE_TIME = 0.2


class ZMQSingleInstrument:
    """Wraps an instrument so that another app can connect to it.

    This is meant to be run outside the app, e.g., on another
    computer. The instrument driver in this case will create its own
    publisher, and we need to have the remote app subscribe to it and
    also subscribe to the publisher of the remote app.

    To solve the problems of subscribing to a remote app, we add a
    request/reply ZMQ channel with a fixed port. The remote app can
    then use this channel to supply this class with the ip address and
    port to be used to listen to commands.

    :class:`ZMQSingleInstrument` is meant to wrap a single
    instrument driver. It creates a single REQ/REP channel that a main App
    can use to establish connection. It then creates the standard ZMQ
    publisher and subscriber to talk to the remote App.

    A :class:`ZMQSingleInstrument` instance ends when the connected app
    sends a STOP request. Before an app connects, one needs to exit via Ctrl-C.

    There is no authentication: anyone who can reach the address can
    connect and control the instrument, so only use it on a trusted network.

    Parameters
    ----------
    instrument
        An instrument driver
    address
        The ZMQ address for a REQ/REP socket that is used to estable the
        communication with a remote app. Should be in "<ipaddress>:<portnumber>" format
    """

    def __init__(self, instrument: Instrument, address: str) -> None:
        self.instrument = instrument
        self.name = instrument.name
        self.online = False
        self.next_connection_check = 0.0

        # Set process title for easier identification in process lists
        setproctitle(f"hardware-control-remote-{self.name}")

        # priority queues for incoming commands
        self.priority_queue = {0: [], 1: [], 2: []}

        self.zmq_context = zmq.Context()

        ipaddress, port = address.split(":")

        # socket to receive requests to connect
        logger.info(f"Setting up ZMQ REP/REQ at {ipaddress}:{port}")
        self.zmq_new = self.zmq_context.socket(zmq.REP)
        self.zmq_new.bind(f"tcp://{ipaddress}:{port}")

        # publisher to announce values and status
        self.zmq_publisher_address = f"tcp://{ipaddress}"
        self.zmq_publisher = self.zmq_context.socket(zmq.PUB)
        self.zmq_publisher_port = self.zmq_publisher.bind_to_random_port(
            self.zmq_publisher_address, min_port=4000, max_port=8000
        )
        logger.info(
            f"Setting up ZMQ publisher at {ipaddress}:{self.zmq_publisher_port}"
        )

        self.zmq_topic_length = len(self.name) + 1
        self.zmq_subscriber = None
        self.app_publisher = ""
        self.poller = zmq.Poller()
        self.poller.register(self.zmq_new, zmq.POLLIN)

        try:
            self.instrument.try_connect()
            running = True
            while running:
                # before an app connects there is nothing else to do
                request = self.zmq_subscriber is None or (
                    self.zmq_new in adapter_step(self, self.poller)
                )
                if request:
                    running = self._handle_request(
                        self.zmq_new.recv().decode(errors="replace")
                    )
        finally:
            safe_cleanup("Closing the instrument", self.instrument.close, self.name)
            self._cleanup_zmq_resources()

    def _handle_request(self, message: str) -> bool:
        """Answer a request on the REQ/REP socket, which always needs a reply.

        Returns
        -------
        bool
            False if the app asked us to stop.
        """
        words = message.split()
        command, app = [*words, "", ""][:2]
        if (
            command in ("STOP", "LIST_PARAMETERS")
            and self.zmq_subscriber is not None
            and app not in ("", self.app_publisher)
        ):
            logger.debug(f"Got {command} from an app that was replaced")
            self.zmq_new.send_string("REPLACED")
            return True
        if command == "STOP" and self.zmq_subscriber is not None:
            logger.info("Got STOP request")
            self.zmq_new.send_string("ACK")
            return False
        if command == "LIST_PARAMETERS" and self.zmq_subscriber is not None:
            logger.info("Got parameter list request")
            self.zmq_new.send_string(json.dumps(self.instrument.list_parameters()))
            # the app has already subscribed, so that this arrives
            check_adapter_online(self, repeat=True)
            return True

        if len(words) == 2 and command == "APP":
            try:
                self._subscribe_to(words[1])
            except zmq.ZMQError as e:
                logger.error(f"Cannot connect to the app at '{words[1]}': {e}")
            else:
                # let app know where to subscribe to
                ipaddress = self.zmq_publisher_address.removeprefix("tcp://")
                self.zmq_new.send_string(
                    f"{self.name} {ipaddress} {self.zmq_publisher_port}"
                )
                logger.info("Got remote request and sent ZMQ info")
                return True
        self.zmq_new.send_string("Unknown command")
        return True

    def _subscribe_to(self, publisher: str) -> None:
        """Listen to an app. This replaces an earlier app, e.g. one that crashed."""
        if publisher == self.app_publisher:
            # the same app lost the connection, but we are still subscribed
            self.next_connection_check = 0.0
            return
        subscriber = self.zmq_context.socket(zmq.SUB)
        try:
            subscriber.connect(publisher)
        except zmq.ZMQError:
            subscriber.close()
            raise
        # ZMQ matches prefixes: without the space "PSU" also gets messages for "PSU2"
        subscriber.subscribe(f"{self.name} ")
        if self.zmq_subscriber is not None:
            logger.warning(
                f"'{self.name}': another app connected, no longer listening to the first one"
            )
            self.poller.unregister(self.zmq_subscriber)
            self.zmq_subscriber.close()
            # requests of the first app
            self.priority_queue = {0: [], 1: [], 2: []}
        self.zmq_subscriber = subscriber
        self.app_publisher = publisher
        self.poller.register(subscriber, zmq.POLLIN)
        # report the online status to the new app at once
        self.next_connection_check = 0.0

    def _cleanup_zmq_resources(self) -> None:
        """Clean up ZMQ sockets and context for the single instrument."""
        if self.zmq_subscriber is not None:
            safe_cleanup("ZMQ subscriber cleanup", self.zmq_subscriber.close, self.name)
        safe_cleanup(
            "ZMQ publisher cleanup", lambda: self.zmq_publisher.close(0), self.name
        )
        # allow some time to deliver the reply to STOP
        safe_cleanup("ZMQ REQ/REP cleanup", lambda: self.zmq_new.close(1000), self.name)
        safe_cleanup("ZMQ context cleanup", self.zmq_context.term, self.name)


class ZMQRemoteAdapter:
    """The app's connection to an instrument that runs in another program.

    The remote program does not need to be running: :meth:`check`, which the
    app calls regularly, connects as soon as it is available, notices when it
    is gone, and connects again when it comes back.

    The following requests are sent to the remote end, a
    :class:`ZMQSingleInstrument`:

    APP <address>
       Subscribe to the publisher of our app. The reply is the name of the
       instrument and the ip address and port of its publisher.

    LIST_PARAMETERS <address>
       Get the available parameters and commands. This is also used to check
       that the remote end is still there. The address is the one sent with APP.

    STOP <address>
       End the remote program

    The reply to the last two is REPLACED if another app has connected since.
    The instrument is then offline for this app, until the remote program is
    started again.

    Parameters
    ----------
    name
        The name of the instrument
    address
        The "<ipaddress>:<port>" of the remote program
    context
        The ZMQ context of the app
    publisher
        The address of the app's publisher

    Raises
    ------
    zmq.ZMQError
        If the address is not valid
    """

    def __init__(self, name: str, address: str, context: Any, publisher: str) -> None:
        self.name = name
        self.address = address
        self.context = context
        self.publisher = publisher

        self.connected = False
        self.replaced = False  # another app uses the instrument
        # read parameters, set parameters and commands of the remote instrument
        self.parameters: tuple[list[str], list[str], list[str]] | None = None
        # receives values from the remote instrument
        self.subscriber: zmq.Socket | None = None

        self.req_rep_socket: zmq.Socket | None = None
        self._waiting_for_reply = False
        self._next_request = 0.0
        # the remote end was still there at this time
        self._last_seen = 0.0
        self._last_error = ""
        self._start()

    def _new_socket(self) -> None:
        """Create a new REQ socket: an old one is stuck if a reply never came."""
        if self.req_rep_socket is not None:
            self.req_rep_socket.close(0)
        self.req_rep_socket = self.context.socket(zmq.REQ)
        self.req_rep_socket.linger = 0
        try:
            self.req_rep_socket.connect(f"tcp://{self.address}")
        except zmq.ZMQError:
            self.req_rep_socket.close()
            raise

    def _send(self, message: str) -> None:
        self.req_rep_socket.send_string(message)
        self._waiting_for_reply = True

    def _start(self) -> None:
        """Ask the remote end to connect. ZMQ delivers this once it is running."""
        self._disconnect()
        self.replaced = False
        self._new_socket()
        self._last_seen = time.monotonic()
        self._send(f"APP {self.publisher}")

    def _disconnect(self) -> None:
        self.connected = False
        if self.subscriber is not None:
            self.subscriber.close(0)
            self.subscriber = None

    def _retry_later(self, error: str) -> None:
        """Log an unexpected reply (only once) and try again after some time."""
        if error != self._last_error:
            logger.error(f"Remote instrument '{self.name}' at {self.address}: {error}")
            self._last_error = error
        self._next_request = time.monotonic() + CONNECTION_CHECK_INTERVAL

    def seen(self) -> None:
        """Note that we got a message from the remote instrument."""
        self._last_seen = time.monotonic()

    def check(self) -> bool:
        """Do the next step to connect, or to check the connection, without waiting.

        Returns
        -------
        bool
            True if :attr:`connected` changed
        """
        now = time.monotonic()
        if self._waiting_for_reply:
            try:
                reply = self.req_rep_socket.recv_string(flags=zmq.NOBLOCK)
            except zmq.Again:
                if now - self._last_seen < REMOTE_TIMEOUT:
                    return False
                if self.replaced:
                    # don't take the instrument back from the other app
                    self._new_socket()
                    self._last_seen = now
                    self._send(f"LIST_PARAMETERS {self.publisher}")
                    return False
                was_connected = self.connected
                self._start()
                return was_connected
            self._waiting_for_reply = False
            self._last_seen = now
            return self._handle_reply(reply)

        if now >= self._next_request:
            if self.subscriber is not None or self.replaced:
                self._send(f"LIST_PARAMETERS {self.publisher}")
            else:
                self._start()
        return False

    def _handle_reply(self, reply: str) -> bool:
        if reply == "REPLACED":
            was_connected = self.connected
            if not self.replaced:
                logger.error(
                    f"Another app now uses the remote instrument '{self.name}' at "
                    f"{self.address}: it is offline in this one"
                )
            self._disconnect()
            self.replaced = True
            self._next_request = time.monotonic() + CONNECTION_CHECK_INTERVAL
            return was_connected
        if self.replaced:
            # the remote program was started again and does not know any app
            self._start()
            return False
        if self.subscriber is None:
            # the reply to APP
            words = reply.split()
            if len(words) != 3 or words[0] != self.name:
                self._retry_later(f"expected this instrument, but got '{reply}'")
                return False
            self.subscriber = self.context.socket(zmq.SUB)
            self.subscriber.subscribe("")
            try:
                self.subscriber.connect(f"tcp://{words[1]}:{words[2]}")
            except zmq.ZMQError as e:
                self.subscriber.close()
                self.subscriber = None
                self._retry_later(f"cannot connect to '{reply}': {e}")
                return False
            # The reply to the next request comes with the online state. Give the
            # subscription some time, otherwise that message gets lost.
            self._next_request = time.monotonic() + SUBSCRIBE_TIME
            return False

        try:
            reads, sets, commands = json.loads(reply)
        except ValueError:
            # a restarted program does not know us
            was_connected = self.connected
            self._start()
            return was_connected
        self._next_request = time.monotonic() + CONNECTION_CHECK_INTERVAL
        if self.connected:
            return False
        self.parameters = (reads, sets, commands)
        self.connected = True
        self._last_error = ""
        return True

    def join(self) -> None:
        """Duck type to make this class behave similar to a Thread.

        For normal instruments App keeps a list of threads and calls
        `.join` on all of them at the end of the program. We mimic
        this function, so that we can handle a remote instrument the
        same way. Here we call STOP on the remote site.
        """
        try:
            if self.connected:
                logger.info(f"{self.name} stopping remote")
                self._new_socket()
                self.req_rep_socket.setsockopt(zmq.RCVTIMEO, 5000)
                self.req_rep_socket.send_string(f"STOP {self.publisher}")
                self.req_rep_socket.recv_string()
        except zmq.ZMQError as e:
            logger.warning(f"Error during remote stop for '{self.name}': {e}")
        self.connected = False
        safe_cleanup("ZMQ REQ/REP cleanup", self.req_rep_socket.close, self.name)
        if self.subscriber is not None:
            safe_cleanup("ZMQ subscriber cleanup", self.subscriber.close, self.name)
