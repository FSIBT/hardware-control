"""The messages between the App and the instruments, and how they are sent.

A message is sent as several ZMQ parts:

- the topic (only for publishers): the name of the instrument and a zero byte,
- one byte with the version of the format,
- the content, one of the classes in this file, in the msgpack format,
- the memory of every array in the content, one part each.

Numbers, text, True and False, lists, dictionaries and numpy arrays arrive as what
they were sent; only a tuple becomes a list. Nothing in a message can run code when
it is read.
"""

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
    the instrument keeps it.
    """

    app: str
    replace: bool = True


class Welcome(msgspec.Struct, tag="welcome"):
    """The answer to :class:`Hello`: the parameters and commands of the instrument.

    The descriptions are from :meth:`.parameter.Parameter.as_dict`.
    """

    reads: list[str]
    sets: list[str]
    commands: list[str]
    descriptions: dict[str, dict] = {}
    arguments: dict[str, dict[str, dict]] = {}


class Descriptions(msgspec.Struct, tag="descriptions"):
    """An instrument in another program changed something, e.g. a limit."""

    descriptions: dict[str, dict]


class Refused(msgspec.Struct, tag="refused"):
    """The App cannot use the instrument, for ``busy`` since another App does."""

    reason: str
    busy: bool = False


class Stop(msgspec.Struct, tag="stop"):
    """The App was closed."""


FromInstrument = Value | Answer
FromRemote = FromInstrument | Welcome | Descriptions | Refused
ToRemote = Get | Set | Command | Hello | Stop
Message = FromRemote | ToRemote


def topic(name: str) -> bytes:
    """The topic of an instrument.

    ZMQ compares only the beginning: without the zero byte "PSU" also gets the
    messages for "PSU2".
    """
    return name.encode() + b"\x00"


def encode(message: Message, copy_arrays: bool = True) -> list:
    """Convert a message to the parts to send, without a topic.

    Parameters
    ----------
    message
       The message
    copy_arrays
       If False, the memory of an array is sent, or for a receiver in the same
       program shared, as it is. The sender must then never change it again.

    Raises
    ------
    MessageError
        If a value in the message cannot be sent
    """
    arrays = []

    def convert(value: Any) -> Any:
        if isinstance(value, np.ndarray):
            if value.dtype.kind in "OV":
                raise TypeError(f"arrays of type {value.dtype} cannot be sent")
            if copy_arrays or not value.flags.c_contiguous:
                value = np.array(value, order="C")
            arrays.append(value)
            info = (value.dtype.str, value.shape, len(arrays) - 1)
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
    # as bytes, since memoryview does not know all types, e.g. dates
    return [
        bytes([VERSION]),
        content,
        *(array.reshape(-1).view(np.uint8) for array in arrays),
    ]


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
            dtype, shape, index = msgspec.msgpack.decode(
                data, type=tuple[str, tuple[int, ...], int]
            )
            part = parts[2:][index]
            part = part.buffer if isinstance(part, zmq.Frame) else part
            array = np.frombuffer(part, dtype=np.dtype(dtype)).reshape(shape)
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
    except (msgspec.MsgspecError, ValueError, TypeError, IndexError) as e:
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
    # ZMQ copies small parts anyway, the others are not copied again
    socket.send_multipart([topic(name), *encode(message, copy_arrays)], copy=False)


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
