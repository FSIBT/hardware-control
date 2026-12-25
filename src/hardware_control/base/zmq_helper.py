"""Functions that are commonly used for ZMQ functionality; these are primarily used in `ZMQAdapter` and `ZMQRemoteAdapter`."""

from collections.abc import Callable
import logging
import math
import time
from typing import Any

import zmq

from . import messages
from .messages import Answer, Command, Get, Message, MessageError, Set, Value
from .result import Status
from .stream import Stream

logger = logging.getLogger(__name__)


# seconds between two connection checks (and attempts to reconnect)
CONNECTION_CHECK_INTERVAL = 5.0
# how long to wait for a new message if there is nothing to do
POLL_TIMEOUT_MS = 100
# seconds to handle the requests that are waiting when the App is closed
FINISH_TIME = 3.0
# from this many waiting requests on, a newer one always replaces an older one
MAX_REPEATED_REQUESTS = 100
# seconds between two arrays of a stream in dummy mode, if the driver does not read them
DUMMY_INTERVAL = 1.0
# seconds until a stream is read again if there was no data
NO_DATA_INTERVAL = 0.005
# seconds until a stream is read again after an error
READ_ERROR_INTERVAL = 1.0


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


def adapter_step(adapter: Any, poller: zmq.Poller) -> None:
    """Run the event loop of an adapter once.

    Checks the connection if it is time to do so, sorts all new messages into
    the queues, and handles a single message. Handling only one message makes
    sure that a new message with a higher priority overtakes waiting ones. An
    error in the instrument driver is logged and does not end the loop.
    """
    if time.monotonic() >= adapter.next_connection_check:
        try:
            adapter.instrument.try_connect()
        except Exception:
            logger.exception(f"'{adapter.name}': error while connecting")
            adapter.instrument._online = False
        check_adapter_online(adapter, repeat=True)
        adapter.next_connection_check = time.monotonic() + CONNECTION_CHECK_INTERVAL

    if poller.poll(timeout=poll_timeout(adapter)):
        adapter.read_messages()

    try:
        handle_ZMQ_message_from_app(adapter)
    except Exception:
        logger.exception(f"'{adapter.name}': error while handling a message")
    read_streams(adapter.instrument)
    check_adapter_online(adapter)


def poll_timeout(adapter: Any) -> int:
    """Milliseconds to wait for new messages, 0 while there is still work to do."""
    if any(adapter.priority_queue.values()):
        return 0
    longest = adapter.max_poll_timeout
    instrument = adapter.instrument
    due = [s.next_read for s in instrument.streams.values() if is_read(instrument, s)]
    if not due:
        return longest
    wait = math.ceil(1000 * (min(due) - time.monotonic()))
    return min(max(0, wait), longest)


def is_read(instrument: Any, stream: Stream) -> bool:
    """Return True if we have to read the data of a stream now and then."""
    if not stream.is_used or not instrument._online:
        return False
    if instrument._dummy and stream.dummy_return is not None:
        return True
    return stream.read is not None


def read_streams(instrument: Any) -> None:
    """Read and send the next data of all streams where it is time to do so."""
    for stream in instrument.streams.values():
        now = time.monotonic()
        if not is_read(instrument, stream) or now < stream.next_read:
            continue
        interval = DUMMY_INTERVAL if stream.read is None else stream.interval
        read = stream.dummy_return if instrument._dummy else stream.read
        stream.next_read = now + interval
        try:
            if read is None:
                raise ValueError("it has no dummy_return")
            data = read() if callable(read) else read
            if data is None:
                stream.next_read = now + max(interval, NO_DATA_INTERVAL)
            else:
                instrument.send_stream(stream.name, data)
            stream.read_failed = False
        except Exception:
            if not stream.read_failed:
                logger.exception(f"'{instrument.name}': cannot read '{stream.name}'")
            stream.read_failed = True
            stream.next_read = now + max(interval, READ_ERROR_INTERVAL)


def finish_requests(adapter: Any) -> None:
    """Do what was asked for before the App was closed, e.g. to turn an output off.

    This includes neither updates nor what has priority 2, e.g. the rest of a scan.
    """
    end = time.monotonic() + FINISH_TIME
    queue = [m for m in adapter.priority_queue[1] if not isinstance(m, Get)]
    for message in queue:
        if isinstance(message, Set):
            message.read_back = False
    if left_out := len(adapter.priority_queue[2]):
        logger.warning(
            f"'{adapter.name}': the App was closed, {left_out} values of a scan or ramp"
            " are not set"
        )
    adapter.priority_queue = {0: [], 1: queue, 2: []}
    while queue and time.monotonic() < end:
        try:
            handle_ZMQ_message_from_app(adapter)
        except Exception:
            logger.exception(f"'{adapter.name}': error while handling a message")
    if queue:
        logger.warning(f"'{adapter.name}': no time for {len(queue)} requests")


def send_answer(adapter: Any, message: Message, status: Status, text: str = "") -> None:
    """Tell the App what happened to a message, if it wants to know."""
    if message.number:
        messages.send(
            adapter.zmq_publisher,
            adapter.instrument.name,
            Answer(message.number, status, text),
        )


def replaces(message: Message, waiting: Message) -> bool:
    """Return True if a waiting message is not needed anymore."""
    if type(message) is not type(waiting):
        return False
    if isinstance(message, Set | Get):
        return message.parameter == waiting.parameter
    # arguments can be arrays, which cannot simply be compared
    return message.command == waiting.command and not (
        message.arguments or waiting.arguments
    )


def order_matters(message: Message, later: list) -> bool:
    """Return True if a waiting message has to stay, because of what comes after it.

    An example is on, off, and on again, or a value that is set before a command and one
    that is set after it.
    """
    kinds = Command if isinstance(message, Set) else Command | Set
    return any(isinstance(m, kinds) for m in later)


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
         pushes a button on a UI. The old one stays if the order matters, e.g.
         for off, on, and off again.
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
        return
    for i, waiting in reversed(list(enumerate(queue))):
        if not replaces(message, waiting):
            continue
        if isinstance(message, Get):
            return  # the waiting one is sooner
        if len(queue) < MAX_REPEATED_REQUESTS and order_matters(
            message, queue[i + 1 :]
        ):
            break
        queue.pop(i)
        queue.append(message)
        send_answer(adapter, waiting, Status.REPLACED, "a newer one was waiting")
        return
    queue.append(message)


def run_request(instrument: Any, function: Callable, *args) -> tuple[Status, str]:
    """Let a driver set a value or call a command and return what happened."""
    instrument.problem = None
    try:
        function(*args)
    except Exception as e:
        logger.exception(f"'{instrument.name}': error while handling a message")
        return Status.FAILED, f"{type(e).__name__}: {e}"
    if instrument.problem is not None:
        return instrument.problem
    if not instrument._online:
        return Status.FAILED, "the instrument is offline"
    return Status.DONE, ""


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
        result = run_request(
            instrument, instrument.command, message.command, *message.arguments
        )
        send_answer(adapter, message, *result)
        return
    if isinstance(message, Set):
        result = run_request(
            instrument, instrument.set_value, message.parameter, message.value
        )
        send_answer(adapter, message, *result)
        if message.read_back and message.parameter in instrument.read_commands:
            # after other values that are waiting, so that this is the last one
            add_ZMQ_message_to_queue(adapter, Get(message.parameter, message.priority))
        return

    parameter = message.parameter
    if parameter != "ONLINE" and parameter not in instrument.read_commands:
        logger.error(
            f"'{parameter}' read command not available in instrument '{adapter.name}'"
        )
        return
    value = instrument.get_value(parameter)
    if value is None and not instrument.is_unknown(parameter):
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
