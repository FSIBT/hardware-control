"""The messages between the App and the instruments, and how they are sent.

A message is sent as several ZMQ parts:

- the topic (only for publishers): the name of the instrument and a zero byte,
- one byte with the version of the format,
- the content, one of the classes in this file, in the msgpack format,
- the memory of every array in the content, one part each, or several for large arrays
  that are sent to another program.

Numbers, text, True and False, lists, dictionaries and numpy arrays arrive as what
they were sent; only a tuple becomes a list. Nothing in a message can run code when
it is read.
"""

import re
from typing import Any

import msgspec
import numpy as np
import zmq

from .result import Status

# Increase this only if an older version cannot understand a message anymore.
# Adding a field with a default value, or a new class, does not need that.
VERSION = 5

# our own data types inside the content
EXT_ARRAY = 1
EXT_COMPLEX = 2
# the types of arrays that can be sent, e.g. "<f8" or "<M8[ns]"
DTYPE = re.compile(r"[<>|=][biufcmMSU]\d+(\[\d*[a-zA-Z]+\])?")


class MessageError(ValueError):
    """A message that we cannot read, or a value that we cannot send."""


class VersionError(MessageError):
    """A message from another version of hardware-control."""


class Get(msgspec.Struct, tag="get"):
    """The App asks for the value of a parameter."""

    parameter: str
    priority: int = 1


class Set(msgspec.Struct, tag="set"):
    """The App sets a parameter.

    The answer to it has the same number, or there is none if the number is 0.
    With ``read_back`` the instrument also reports the value that it has then.
    """

    parameter: str
    value: Any
    priority: int = 1
    number: int = 0
    read_back: bool = False


class Command(msgspec.Struct, tag="command"):
    """The App calls a command. The number is the same as for :class:`Set`."""

    command: str
    priority: int = 1
    arguments: list = []
    number: int = 0


class Value(msgspec.Struct, tag="value"):
    """An instrument reports the value of a parameter."""

    parameter: str
    value: Any


class Answer(msgspec.Struct, tag="answer"):
    """An instrument reports what happened to a Set or a Command."""

    number: int
    status: Status
    message: str = ""


class Hello(msgspec.Struct, tag="hello"):
    """An App wants to use an instrument that runs in another program.

    ``app`` is different for every App. Without ``replace``, an App that already uses
    the instrument keeps it. ``dummy`` is True for an App in dummy mode; the remote
    program refuses an App whose mode is not its own.
    """

    app: str
    replace: bool = True
    dummy: bool = False


class Welcome(msgspec.Struct, tag="welcome"):
    """The answer to :class:`Hello`: the parameters and commands of the instrument.

    The descriptions are from :meth:`.parameter.Parameter.as_dict`. ``dummy`` is True
    if the remote program runs in dummy mode; version 5.0 does not send it, and counts
    as not in dummy mode.
    """

    reads: list[str]
    sets: list[str]
    commands: list[str]
    descriptions: dict[str, dict] = {}
    arguments: dict[str, dict[str, dict]] = {}
    streams: list[str] = []
    dummy: bool = False


class Descriptions(msgspec.Struct, tag="descriptions"):
    """An instrument in another program changed something, e.g. a limit."""

    descriptions: dict[str, dict]


class Refused(msgspec.Struct, tag="refused"):
    """The App cannot use the instrument, for ``busy`` since another App does.

    ``dummy`` is the mode of the remote program, and ``dummy_differs`` says that it is
    not the mode of the App.
    """

    reason: str
    busy: bool = False
    dummy: bool = False
    dummy_differs: bool = False


class Stop(msgspec.Struct, tag="stop"):
    """The App was closed."""


class Subscribe(msgspec.Struct, tag="subscribe"):
    """The App wants the data of a stream. The mode is "latest", "every" or "off"."""

    stream: str
    mode: str


class More(msgspec.Struct, tag="more"):
    """The App has room for more arrays of a stream."""

    stream: str
    count: int


class Data(msgspec.Struct, tag="data"):
    """An array of a stream. ``dropped`` counts all that were dropped until now."""

    stream: str
    value: Any
    dropped: int = 0


class Simulation(msgspec.Struct, tag="simulation"):
    """The App asks the simulation of an instrument in another program, in dummy mode.

    The actions are "faults", "active", "trigger" (with ``fault_id``, ``fault`` and
    ``parameters``), "clear" (with ``fault_id``, None for all), "state" and "settings"
    (with ``values``).
    """

    number: int
    action: str
    arguments: dict = {}


class SimulationReply(msgspec.Struct, tag="simulation_reply"):
    """The answer to :class:`Simulation`, with the same number: a result or an error."""

    number: int
    result: Any = None
    error: str = ""


FromInstrument = Value | Answer
FromRemote = FromInstrument | Data | Welcome | Descriptions | Refused | SimulationReply
ToRemote = Get | Set | Command | Subscribe | More | Hello | Stop | Simulation
Message = FromRemote | ToRemote


def topic(name: str) -> bytes:
    """The topic of an instrument.

    ZMQ compares only the beginning: without the zero byte "PSU" also gets the
    messages for "PSU2".
    """
    return name.encode() + b"\x00"


def encode(
    message: Message, copy_arrays: bool = True, part_size: int | None = None
) -> list:
    """Convert a message to the parts to send, without a topic.

    Parameters
    ----------
    message
       The message
    copy_arrays
       If False, the memory of an array is sent, or for a receiver in the same
       program shared, as it is. The sender must then never change it again.
    part_size
       Send larger arrays in parts of this many bytes. ZMQ checks between two parts if
       the other end is still there.

    Raises
    ------
    MessageError
        If a value in the message cannot be sent
    """
    memory = []

    def convert(value: Any) -> Any:
        if isinstance(value, np.ndarray):
            if not DTYPE.fullmatch(value.dtype.str):
                raise TypeError(f"arrays of type {value.dtype} cannot be sent")
            if copy_arrays or not value.flags.c_contiguous:
                value = np.array(value, order="C")
            # as bytes, since memoryview does not know all types, e.g. dates
            data = value.reshape(-1).view(np.uint8)
            size = part_size or max(1, data.size)
            parts = [data[i : i + size] for i in range(0, max(1, data.size), size)]
            info = (value.dtype.str, value.shape, len(memory), len(parts))
            memory.extend(parts)
            return msgspec.msgpack.Ext(EXT_ARRAY, msgspec.msgpack.encode(info))
        if isinstance(value, np.generic):
            return value.item()
        if isinstance(value, complex):
            parts = (value.real, value.imag)
            return msgspec.msgpack.Ext(EXT_COMPLEX, msgspec.msgpack.encode(parts))
        raise TypeError(f"values of type {type(value).__name__} cannot be sent")

    try:
        content = msgspec.msgpack.encode(message, enc_hook=convert)
    except (TypeError, ValueError, OverflowError, RecursionError) as e:
        raise MessageError(f"cannot send this value: {e}") from e
    return [bytes([VERSION]), content, *memory]


def decode(parts: list, message_type: Any = Message) -> Any:
    """Convert the parts that were received, without the topic, to a message.

    The arrays use the memory of the parts and are read-only.

    Raises
    ------
    VersionError
        If the message comes from another version of hardware-control
    MessageError
        If this is not a message
    """
    # up to version 4 a message was a single part with text
    version = bytes(parts[0]) if parts else b""
    if len(parts) < 2 or len(version) != 1:
        raise VersionError("it runs version 4.x of hardware-control, please update it")
    if version[0] != VERSION:
        which = "an older" if version[0] < VERSION else "a newer"
        raise VersionError(
            f"it runs {which} version of hardware-control, please use the same version"
        )

    def convert(code: int, data: memoryview) -> Any:
        if code == EXT_ARRAY:
            dtype, shape, index, count = msgspec.msgpack.decode(
                data, type=tuple[str, tuple[int, ...], int, int]
            )
            memory = [
                part.buffer if isinstance(part, zmq.Frame) else part
                for part in parts[2:][index : index + count]
            ]
            if len(memory) != count or count < 1:
                raise ValueError("a part of an array is missing")
            memory = memory[0] if count == 1 else b"".join(memory)
            if not DTYPE.fullmatch(dtype):
                raise ValueError(f"unknown type of an array: {dtype:.50}")
            array = np.frombuffer(memory, dtype=np.dtype(dtype)).reshape(shape)
            array.flags.writeable = False
            return array
        if code == EXT_COMPLEX:
            return complex(
                *msgspec.msgpack.decode(data, type=tuple[float, float]),
            )
        raise ValueError(f"unknown data type {code}")

    try:
        return msgspec.msgpack.decode(
            bytes(parts[1]), type=message_type, ext_hook=convert
        )
    except (
        msgspec.MsgspecError,
        ValueError,
        TypeError,
        IndexError,
        OverflowError,
        RecursionError,
    ) as e:
        raise MessageError(f"not a valid message: {e}") from e


def send(
    socket: zmq.Socket, name: str, message: Message, copy_arrays: bool = True
) -> None:
    """Publish a message to or from the instrument with this name.

    Raises
    ------
    MessageError
        If a value in the message cannot be sent
    """
    parts = encode(message, copy_arrays, getattr(socket, "part_size", None))
    # ZMQ copies small parts anyway, the others are not copied again
    socket.send_multipart([topic(name), *parts], copy=False)


def receive(socket: zmq.Socket) -> tuple[str, list]:
    """Return the name of the instrument and the parts of the next message.

    The parts are for :func:`decode`. This does not wait.

    Raises
    ------
    zmq.Again
        If there is no message
    """
    first, *parts = socket.recv_multipart(flags=zmq.NOBLOCK, copy=False)
    # up to version 4 everything is in one part, starting with the name
    separator = b"\x00" if parts else b" "
    name = bytes(first).split(separator, maxsplit=1)[0]
    return name.decode(errors="replace"), parts
