"""Runs an instrument in a thread of its own and connects it to the App."""

import logging
import threading
from typing import Any

import zmq
from setproctitle import setthreadtitle

from . import messages
from .messages import MessageError
from .zmq_helper import (
    POLL_TIMEOUT_MS,
    add_ZMQ_message_to_queue,
    adapter_step,
    check_adapter_online,
    finish_requests,
)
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

    max_poll_timeout = POLL_TIMEOUT_MS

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
        self.zmq_subscriber.subscribe(messages.topic(instrument.name))

        # Create our own publisher. It is only for the App in this program, so that
        # large arrays don't need to be copied.
        self.zmq_publisher_address = f"inproc://instrument/{instrument.name}"
        self.zmq_publisher = context.socket(zmq.PUB)
        # time to deliver the last message, e.g. that the instrument is offline
        self.zmq_publisher.linger = 1000
        self.zmq_publisher.bind(self.zmq_publisher_address)

        logger.info(
            f"Set up ZMQ adapter for '{self.name}'. "
            f"listen to: {publisher} publishing at: {self.zmq_publisher_address}"
        )

    def run(self) -> None:
        """Run custom event loop.

        Listens for ZMQ requests from the main app and if the
        instrument is not online, tries to reconnect to it.
        """
        # For tools that list threads, e.g. "top -H". Linux shows 15 characters.
        setthreadtitle(self.instrument.name)

        # Set up ZMQ poller for efficient message handling
        poller = zmq.Poller()
        poller.register(self.zmq_subscriber, zmq.POLLIN)

        try:
            while not self.stop.is_set():
                adapter_step(self, poller)
            self.read_messages()
            finish_requests(self)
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

    def read_messages(self) -> None:
        """Add all new messages to the queues."""
        while True:
            try:
                _, parts = messages.receive(self.zmq_subscriber)
            except zmq.Again:
                return
            try:
                add_ZMQ_message_to_queue(self, messages.decode(parts))
            except MessageError as e:
                logger.error(f"'{self.name}' got a message it cannot read: {e}")

    def _cleanup_zmq_resources(self) -> None:
        """Clean up ZMQ sockets when the adapter thread stops."""
        safe_cleanup("ZMQ subscriber cleanup", self.zmq_subscriber.close, self.name)
        safe_cleanup("ZMQ publisher cleanup", self.zmq_publisher.close, self.name)
