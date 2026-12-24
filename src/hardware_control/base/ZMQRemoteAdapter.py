"""Code to enable running and connecting to instruments on a different computer."""

import json
import logging
from typing import Any

import zmq
from setproctitle import setproctitle

from .error_handling import safe_cleanup
from .Instrument import Instrument
from .zmq_helper import adapter_step

logger = logging.getLogger(__name__)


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
                    running = self._handle_request(self.zmq_new.recv_string())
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
        if message == "STOP" and self.zmq_subscriber is not None:
            logger.info("Got STOP request")
            self.zmq_new.send_string("ACK")
            return False
        if message == "LIST_PARAMETERS" and self.zmq_subscriber is not None:
            logger.info("Got parameter list request")
            self.zmq_new.send_string(json.dumps(self.instrument.list_parameters()))
            return True

        words = message.split()
        if len(words) == 2 and words[0] == "APP":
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
    """A placeholder for a remote instrument that, for example, could be running on a remote computer.

    To be able to connect to an instrument on a remote computer. The
    program on that computer needs to wrap the instrument driver in
    the :class:`ZMQSingleInstrument`.

    :class:`ZMQRemoteAdapter` is used in the main app to connect to
    :class:`ZMQSingleInstrument` and will handle all the REQ/REP commands
    that are needed.

    This class then sets up the required communication by using a separate ZMQ REQ/REP channel.

    The REQ/REP channel implements the following commands

    APP <publisher ip:publisher port>
       The ZMQ address the remote instrument needs to subscribe to. The remote end needs to respond
       with the remote ZMQ publisher that the app needs to connect to
    LIST_PARAMETERS
       List all available read and set parameters and command names
    STOP
       Unsubscribe the remote end and close the connection
    """

    def __init__(
        self,
        name: str,
        address: str,
        context: Any,
        publisher: str,
        timeout: float = 10.0,
    ) -> None:
        """Connect to the remote instrument.

        Parameters
        ----------
        timeout
            Seconds to wait for the remote program

        Raises
        ------
        ConnectionError
            If there is no answer, or it is not from this instrument
        """
        self.name = name
        self.context = context
        self.address = address
        self.timeout = timeout
        self._connect()

        try:
            logger.info(f"{name} sending App publisher info to remote {address}")
            message = self._request(f"APP {publisher}")
            logger.info(
                f"{name} receiving remote zmq information, publisher at: {message}"
            )
            words = message.split()
            if len(words) != 3 or words[0] != name:
                raise ConnectionError(
                    f"expected instrument '{name}' at {address}, but got '{message}'"
                )
        except ConnectionError:
            self.req_rep_socket.close()
            raise
        _, self.instrument_ipaddress, self.instrument_port = words

    def _connect(self) -> None:
        """Create the REQ socket and connect it to the remote instrument."""
        self.req_rep_socket = self.context.socket(zmq.REQ)
        self.req_rep_socket.linger = 0
        self.req_rep_socket.connect(f"tcp://{self.address}")

    def _request(self, message: str, timeout: float | None = None) -> str:
        """Send a request and return the reply."""
        milliseconds = int(1000 * (self.timeout if timeout is None else timeout))
        self.req_rep_socket.setsockopt(zmq.SNDTIMEO, milliseconds)
        self.req_rep_socket.setsockopt(zmq.RCVTIMEO, milliseconds)
        try:
            self.req_rep_socket.send_string(message)
            return self.req_rep_socket.recv_string()
        except zmq.ZMQError as e:
            # a REQ socket cannot send again without receiving a reply, so
            # we need a new socket for the next request
            self.req_rep_socket.close()
            self._connect()
            raise ConnectionError(
                f"no answer from remote instrument '{self.name}' at {self.address}: {e}"
            ) from e

    def list_parameters(self) -> tuple[list[str], list[str], list[str]]:
        """Get a list of all available parameters from the remote instrument.

        Needed so that the instrument can be registered with the `app`
        and the necessary `app._data` entries can be created.
        """
        logger.info(f"{self.name} requesting parameter list")
        return json.loads(self._request("LIST_PARAMETERS"))

    def join(self) -> None:
        """Duck type to make this class behave similar to a Thread.

        At the end of the app, all instruments running in separate
        threads are ended and those threads are then joined back into
        the main app. This method provides the same interface and will
        disconnect the remote instrument from the app.
        """
        logger.info(f"{self.name} stopping remote")
        try:
            self._request("STOP", timeout=5)
        except ConnectionError as e:
            logger.warning(f"Error during remote stop for '{self.name}': {e}")
        safe_cleanup("ZMQ REQ/REP cleanup", self.req_rep_socket.close, self.name)
