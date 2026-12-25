"""Functions that are commonly used for ZMQ functionality; these are primarily used in `ZMQAdapter` and `ZMQRemoteAdapter`."""

import logging
import time
from typing import Any

import zmq

from . import messages
from .messages import Command, Get, Message, MessageError, Set, Value

logger = logging.getLogger(__name__)


# seconds between two connection checks (and attempts to reconnect)
CONNECTION_CHECK_INTERVAL = 5.0
# how long to wait for a new message if there is nothing to do
POLL_TIMEOUT_MS = 100


def check_adapter_online(adapter: Any, repeat: bool = False) -> None:
    """Report the online status to the app if it changed.

    With ``repeat`` it is also reported if it did not change. A message can
    get lost, for example if it is sent before the app has subscribed.
    """
    if repeat or adapter.instrument._online != adapter.online:
        adapter.online = adapter.instrument._online
        messages.send(
            adapter.zmq_publisher,
            adapter.instrument.name,
            Value("ONLINE", bool(adapter.online)),
        )


def adapter_step(adapter: Any, poller: zmq.Poller) -> dict:
    """Run the event loop of an adapter once.

    Checks the connection if it is time to do so, sorts all new messages into
    the queues, and handles a single message. Handling only one message makes
    sure that a new message with a higher priority overtakes waiting ones. An
    error in the instrument driver is logged and does not end the loop.

    Returns
    -------
    dict
        The sockets that have messages, for sockets the caller handles.
    """
    if time.monotonic() >= adapter.next_connection_check:
        try:
            adapter.instrument.try_connect()
        except Exception:
            logger.exception(f"'{adapter.name}': error while connecting")
            adapter.instrument._online = False
        check_adapter_online(adapter, repeat=True)
        adapter.next_connection_check = time.monotonic() + CONNECTION_CHECK_INTERVAL

    # don't wait for new messages while there is still work to do
    timeout = 0 if any(adapter.priority_queue.values()) else POLL_TIMEOUT_MS
    sockets = dict(poller.poll(timeout=timeout))
    if adapter.zmq_subscriber in sockets:
        while True:
            try:
                _, parts = messages.receive(adapter.zmq_subscriber)
            except zmq.Again:
                break
            try:
                add_ZMQ_message_to_queue(adapter, messages.decode(parts))
            except MessageError as e:
                logger.error(f"'{adapter.name}' got a message it cannot read: {e}")

    try:
        handle_ZMQ_message_from_app(adapter)
    except Exception:
        logger.exception(f"'{adapter.name}': error while handling a message")
    check_adapter_online(adapter)
    return sockets


def add_ZMQ_message_to_queue(adapter: Any, message: Message) -> None:
    """Sort the messages into different queues that have different priorities.

    Since instruments can take a while to respond to a request, it can
    happen that there will be a large ZMQ message queue waiting for the
    instrument to handle the messages. In principle, this queue can also grow over
    time if the instrument is too slow to catch up. To avoid this we
    use different priorities for the ZMQ requests. A priority always
    needs to be defined for a request. The following options are
    possible:

    Priority options:
       - 0: if a new request for the same parameter arrives, the old
         one is dropped from the queue. These can be used for regular
         update requests of parameters from the instrument.
       - 1: if a new request for the same parameter arrives, the old
         one is dropped from the queue. These, however, are handled
         before any '0' priority item. These are used when a a user
         pushes a button on a UI.
       - 2: These are handled first and are never dropped from the
         queue. Usefule for automatted scanning.
    """
    logger.debug("%s got a message from the App: %s", adapter.name, message)
    if not isinstance(message, Get | Set | Command):
        logger.error(f"'{adapter.name}' cannot handle the request {message}")
        return
    if message.priority not in adapter.priority_queue:
        logger.error(f"'{adapter.name}' got an invalid priority in {message}")
        return

    queue = adapter.priority_queue[message.priority]
    if message.priority == 2:
        queue.append(message)
    elif isinstance(message, Set):
        # a new value replaces the one that is still waiting
        for i, waiting in enumerate(queue):
            if isinstance(waiting, Set) and waiting.parameter == message.parameter:
                queue.pop(i)
                break
        queue.append(message)
    elif not any(
        # a Set cannot be compared, its value can be an array
        not isinstance(waiting, Set) and waiting == message
        for waiting in queue
    ):
        queue.append(message)


def handle_ZMQ_message_from_app(adapter: Any) -> None:
    """Handle the waiting message with the highest priority.

    Depending on the message this calls a command, reads a value and sends it to
    the App, or sets a value in the instrument.

    Parameters
    ----------
    adapter
       the ZMQAdapter/ZMQSingleInstrument for the instrument driver
    """
    for priority in [2, 1, 0]:
        if adapter.priority_queue[priority]:
            message = adapter.priority_queue[priority].pop(0)
            break
    else:
        # nothing to do, return immediately - polling timeout handles timing
        return

    logger.debug("'%s' working on %s", adapter.name, message)
    instrument = adapter.instrument
    if isinstance(message, Command):
        instrument.command(message.command)
        return
    if isinstance(message, Set):
        instrument[message.parameter] = message.value
        return

    parameter = message.parameter
    if parameter != "ONLINE" and parameter not in instrument.read_commands:
        logger.error(
            f"'{parameter}' read command not available in instrument '{adapter.name}'"
        )
        return
    value = instrument.get_value(parameter)
    if value is None:
        logger.debug(f"'{adapter.name}' has no value for '{parameter}'")
        return
    try:
        messages.send(
            adapter.zmq_publisher,
            instrument.name,
            Value(parameter, value),
            copy_arrays=parameter not in instrument.shared_arrays,
        )
    except MessageError as e:
        logger.error(f"'{adapter.name}': {parameter}: {e}")
