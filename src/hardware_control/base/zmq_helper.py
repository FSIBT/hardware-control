"""Functions that are commonly used for ZMQ functionality; these are primarily used in `ZMQAdapter` and `ZMQRemoteAdapter`."""

import logging
import time
from typing import Any

import zmq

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
        adapter.zmq_publisher.send_string(
            f"{adapter.instrument.name} ONLINE {adapter.online}"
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
                msg = adapter.zmq_subscriber.recv_string(flags=zmq.NOBLOCK)
            except zmq.Again:
                break
            try:
                add_ZMQ_message_to_queue(adapter, msg)
            except ValueError:
                logger.error(f"'{adapter.name}' got an invalid message '{msg}'")

    try:
        handle_ZMQ_message_from_app(adapter)
    except Exception:
        logger.exception(f"'{adapter.name}': error while handling a message")
    check_adapter_online(adapter)
    return sockets


def add_ZMQ_message_to_queue(adapter: Any, msg: str) -> None:
    """Sort the messages into different queues that have different priorities.

    Since instruments can take a while to respond to a request, it can
    happen that there will be a large ZMQ message queue waiting for the
    instrument to handle the messages. In principle, this queue can also grow over
    time if the instrument is too slow to catch up. To avoid this we
    use different priorities for the ZMQ requests. A priority always
    needs to be defined for a request. The following options are
    possible:

    Priority options:
       - '0': if a new request for the same parameter arrives, the old
         one is dropped from the queue. These can be used for regular
         update requests of parameters from the instrument.
       - '1': if a new request for the same parameter arrives, the old
         one is dropped from the queue. These, however, are handled
         before any '0' priority item. These are used when a a user
         pushes a button on a UI.
       - '2': These are handled first and are never dropped from the
         queue. Usefule for automatted scanning.
    """
    logger.debug(f"{adapter.name} got ZMQ messages from App: {msg}")
    msg = msg[adapter.zmq_topic_length :]

    priority, msg_rest = msg.split(maxsplit=1)
    priority = int(priority)

    if priority in (0, 1):
        queue = adapter.priority_queue[priority]
        if msg_rest.startswith("set "):
            # a new value replaces the one that is still waiting
            target = msg_rest.split()[:2]
            for i, m in enumerate(queue):
                if m.split()[:2] == target:
                    queue.pop(i)
                    break
            queue.append(msg_rest)
        elif msg_rest not in queue:
            queue.append(msg_rest)
        return
    if priority == 2:
        adapter.priority_queue[2].append(msg_rest)
        return

    logger.error(
        f"'{adapter.name}' got invalid priority '{priority}' in message '{msg}'"
    )


def handle_ZMQ_message_from_app(adapter: Any) -> None:
    """Parse and handle a ZMQ messsage from the main app.

    The function first parses the message and then, depending on the message's content,
    executes a command, reads a value, or sets a value in the instrument.

    The possible messages have the following form:

    <instrument name> <priority> command <command name>
       This triggers a command

    <instrument name> <priority> get <parameter>
       This triggers a read request of the parameter

    <instrument name> <priority> set <parameter> <value>
       This set a parameter to a new value

    When arriving at this function the first two arguments are already
    taken care of and have been removed from the incoming msg.

    When reading a value, the return ZMQ message has the form:

    <instrument name> <parameter> <value>
       This returns a parameter value from the instrument

    Parameters
    ----------
    adapter
       the ZMQAdapter/ZMQRemoteAdapter for the instrument driver
    msg
       the ZMQ message received by the adapter
    """
    # get a message from the priority queue or return if nothing to do
    for priority in [2, 1, 0]:
        if adapter.priority_queue[priority]:
            msg = adapter.priority_queue[priority].pop(0)
            break
    else:
        # nothing to do, return immediately - polling timeout handles timing
        return

    # the different messages are whitespace separated, so we can easily parse them
    logger.debug(f"'{adapter.name}' working on ZMQ message: {msg}")
    request = msg
    msg = msg.split()
    if len(msg) == 2:
        command = msg[0]
        if command == "command":
            command_name = msg[1]
            logger.debug(
                f"'{adapter.name}' got command '{command_name}' [priority={priority}]"
            )
            adapter.instrument.command(command_name)
            return
        if command == "get":
            parameter = msg[1]
            logger.debug(
                f"'{adapter.name}' got get request '{parameter}' [priority={priority}]"
            )
            if (
                parameter != "ONLINE"
                and parameter not in adapter.instrument.read_commands
            ):
                logger.error(
                    f"'{parameter}' read command not available in instrument '{adapter.name}'"
                )
                return
            value = adapter.instrument.get_value(parameter)
            if value is None:
                logger.debug(f"'{adapter.name}' has no value for '{parameter}'")
                return
            # make sure that there is no whitespace in the value string
            # since the app expects exactly three white-space-separated strings
            text = "".join(f"{value}".split())
            if not text:
                logger.error(
                    f"'{adapter.name}' returned an empty value for '{parameter}', ignoring it"
                )
                return
            if text != f"{value}":
                logger.debug(
                    f"In {adapter.name} - {parameter}: Found a white space(s) in returned value. Removing them."
                )

            logger.debug(f"sending value '{text}' back for {parameter}")
            adapter.zmq_publisher.send_string(
                f"{adapter.instrument.name} {parameter} {text}"
            )
            return
    elif len(msg) == 3:
        command = msg[0]
        if command == "set":
            parameter = msg[1]
            value = msg[2]
            logger.debug(
                f"'{adapter.name}' setting '{parameter}' to '{value}' [priority={priority}]"
            )
            adapter.instrument[parameter] = value
            return

    logger.error(
        f"'{adapter.name}' ignores the request '{request}': it is unknown, or its value is empty or contains whitespace"
    )
