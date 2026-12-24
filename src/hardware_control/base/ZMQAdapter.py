import logging
import threading
from typing import Any

import zmq
from setproctitle import setproctitle

from .zmq_helper import adapter_step, check_adapter_online
from .error_handling import safe_cleanup

logger = logging.getLogger(__name__)


class ZMQAdapter(threading.Thread):
    """Wraps an instrument driver into a thread and establishes ZMQ connections to the main app.

    ZMQAdapter takes an instrument driver argument, creates a thread, creates a
    ZMQ-publisher to publish any value changes, and listens to the
    ZMQ-app-publisher for requests.

    The run function gets executed when calling .start() on the thread
    and therefore hosts the custom event loop.
    """

    def __init__(
        self, instrument: Any, stopevent: Any, context: Any, publisher: str
    ) -> None:
        # a daemon thread, so that an instrument that never answers cannot
        # keep the program from ending
        super().__init__(name=instrument.name, daemon=True)
        self.instrument = instrument
        self.stop = stopevent
        self.name = instrument.name
        self.online = False
        self.next_connection_check = 0.0

        # priority queues for incoming commands
        self.priority_queue = {0: [], 1: [], 2: []}

        # subscribe to main app
        self.zmq_subscriber = context.socket(zmq.SUB)
        self.zmq_subscriber.connect(publisher)
        # ZMQ matches prefixes: without the space "PSU" also gets messages for "PSU2"
        self.zmq_subscriber.subscribe(f"{instrument.name} ")
        # +1 for extra whitespace after topic name
        self.zmq_topic_length = len(instrument.name) + 1

        # create our own publisher
        self.zmq_publisher_address = "tcp://" + self.get_address(publisher)
        self.zmq_publisher = context.socket(zmq.PUB)
        # time to deliver the last message, e.g. that the instrument is offline
        self.zmq_publisher.linger = 1000
        self.zmq_publisher_port = self.zmq_publisher.bind_to_random_port(
            self.zmq_publisher_address, min_port=4000, max_port=8000
        )

        logger.info(
            f"Set up ZMQ adapter for '{self.name}'. "
            f"listen to: {publisher} publishing at: {self.zmq_publisher_address}:{self.zmq_publisher_port}"
        )

    def get_address(self, ip_and_port: str) -> str:
        """Parses the ip address from the zmq connection string."""
        # strip 'tcp://'
        ip_and_port = ip_and_port[6:]
        ip, _ = ip_and_port.split(":")
        return ip

    def run(self) -> None:
        """Run custom event loop.

        Listens for ZMQ requests from the main app and if the
        instrument is not online, tries to reconnect to it.
        """
        # Set process title for easier identification in process lists
        setproctitle(f"hardware-control-{self.instrument.name}")

        # Set up ZMQ poller for efficient message handling
        poller = zmq.Poller()
        poller.register(self.zmq_subscriber, zmq.POLLIN)

        try:
            while not self.stop.is_set():
                adapter_step(self, poller)
        except Exception:
            logger.exception(f"The thread of instrument '{self.name}' stopped")
            self.instrument._online = False
            safe_cleanup(
                "Reporting as offline", lambda: check_adapter_online(self), self.name
            )
        finally:
            logger.debug(f"Closing the Instrument: {self.instrument.name}")
            safe_cleanup("Closing the instrument", self.instrument.close, self.name)
            # The app cannot close as long as these are open
            self._cleanup_zmq_resources()

    def _cleanup_zmq_resources(self) -> None:
        """Clean up ZMQ sockets when the adapter thread stops."""
        safe_cleanup("ZMQ subscriber cleanup", self.zmq_subscriber.close, self.name)
        safe_cleanup("ZMQ publisher cleanup", self.zmq_publisher.close, self.name)
