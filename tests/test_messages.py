import datetime
import math

import msgspec
import numpy as np
import pytest
import zmq

from hardware_control.base import messages
from hardware_control.base.messages import (
    Command,
    Get,
    MessageError,
    Set,
    Value,
    VersionError,
    decode,
    encode,
)


def through(value):
    """Return a value after it was sent as part of a message."""
    return decode([bytes(part) for part in encode(Value("P", value))]).value


@pytest.fixture
def sockets():
    context = zmq.Context()
    publisher = context.socket(zmq.PUB)
    publisher.bind("inproc://test")
    subscriber = context.socket(zmq.SUB)
    subscriber.connect("inproc://test")
    yield publisher, subscriber
    context.destroy(linger=0)


@pytest.mark.parametrize(
    "value",
    [
        0,
        -5,
        2**63,
        1.0,
        0.1 + 0.2,
        1e-300,
        math.inf,
        True,
        False,
        "",
        "two words\nand µ",
        b"\x00\xff",
        [1, 2.5, "a", None],
        {"a": 1, "b": {"c": [True]}},
        {1: "a"},
        1 + 2j,
        datetime.datetime(2026, 12, 25, tzinfo=datetime.UTC),
    ],
)
def test_values_keep_their_type(value):
    result = through(value)
    assert result == value
    assert type(result) is type(value)


def test_nan():
    assert math.isnan(through(math.nan))


@pytest.mark.parametrize(
    "value, expected",
    [
        (np.float64(1.5), 1.5),
        (np.int16(3), 3),
        (np.bool_(True), True),
        (np.str_("a b"), "a b"),
        (np.complex128(1j), 1j),
        ((1, 2), [1, 2]),
    ],
)
def test_values_that_become_python_types(value, expected):
    result = through(value)
    assert result == expected
    assert type(result) is type(expected)


@pytest.mark.parametrize(
    "array",
    [
        np.arange(6, dtype=np.int16).reshape(2, 3),
        np.arange(6.0).reshape(2, 3).T,  # not contiguous
        np.arange(10)[::2],
        np.arange(3, dtype=">f4"),
        np.array([True, False]),
        np.array(["a", "bcd"]),
        np.array([1 + 1j]),
        np.array(["2026-12-25"], dtype="datetime64[D]"),
        np.array(3.0),
        np.empty((0, 2)),
        np.empty((3, 0)),
    ],
)
@pytest.mark.parametrize("copy_arrays", [True, False])
def test_arrays(array, copy_arrays):
    parts = encode(Value("P", array), copy_arrays)
    result = decode([bytes(part) for part in parts]).value
    assert result.dtype == array.dtype
    assert result.shape == array.shape
    np.testing.assert_array_equal(result, array)
    assert not result.flags.writeable


def test_several_arrays_in_a_dictionary():
    value = {"x": np.arange(3), "y": [np.arange(2.0), np.arange(4)], "n": 1}
    result = through(value)
    np.testing.assert_array_equal(result["x"], value["x"])
    np.testing.assert_array_equal(result["y"][0], value["y"][0])
    np.testing.assert_array_equal(result["y"][1], value["y"][1])
    assert result["n"] == 1


@pytest.mark.parametrize(
    "value",
    [object(), 2**70, np.array([object()]), np.zeros(1, dtype=[("a", int)]), "\ud800"],
)
def test_values_that_cannot_be_sent(value):
    with pytest.raises(MessageError):
        encode(Value("P", value))


@pytest.mark.parametrize("message", [Get("P", 0), Set("P", 1.5, 2), Command("C")])
def test_all_messages(message):
    assert decode(encode(message)) == message


@pytest.mark.parametrize("parts", [[], [b"PSU 1 get V"], [b"PSU V 1.0", b""]])
def test_message_from_version_4(parts):
    with pytest.raises(VersionError, match=r"4\.x.*update"):
        decode(parts)


@pytest.mark.parametrize("version, word", [(4, "older"), (6, "newer")])
def test_other_version(version, word):
    parts = encode(Get("P"))
    parts[0] = bytes([version])
    with pytest.raises(VersionError, match=word):
        decode(parts)


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"garbage",
        msgspec.msgpack.encode({"type": "unknown"}),
        msgspec.msgpack.encode({"type": "get"}),
        # an array without its memory
        encode(Value("P", np.arange(3)))[1],
    ],
)
def test_invalid_content(content):
    with pytest.raises(MessageError):
        decode([bytes([messages.VERSION]), content])


def test_array_with_wrong_size():
    version, content, memory = encode(Value("P", np.arange(3)))
    with pytest.raises(MessageError):
        decode([version, content, bytes(memory)[:-1]])


def test_unknown_field_is_ignored():
    """A later version can add fields."""
    content = msgspec.msgpack.encode({"type": "get", "parameter": "P", "new": 1})
    assert decode([bytes([messages.VERSION]), content]) == Get("P")


def test_topic_is_the_complete_name(sockets):
    publisher, subscriber = sockets
    subscriber.subscribe(messages.topic("PSU"))
    for name in ("PSU2", "PSU 2", "PSU"):
        messages.send(publisher, name, Get("P"))
    assert subscriber.poll(1000)
    name, parts = messages.receive(subscriber)
    assert (name, decode(parts)) == ("PSU", Get("P"))
    with pytest.raises(zmq.Again):
        messages.receive(subscriber)


def test_receive_message_from_version_4(sockets):
    publisher, subscriber = sockets
    subscriber.subscribe("")
    publisher.send_string("PSU V 1.0")
    assert subscriber.poll(1000)
    name, parts = messages.receive(subscriber)
    assert name == "PSU"
    with pytest.raises(VersionError):
        decode(parts)


@pytest.mark.parametrize("copy_arrays", [True, False])
def test_memory_is_only_shared_if_wanted(sockets, copy_arrays):
    publisher, subscriber = sockets
    subscriber.subscribe("")
    array = np.zeros(1_000_000)
    messages.send(publisher, "PSU", Value("P", array), copy_arrays)
    assert subscriber.poll(1000)
    _, parts = messages.receive(subscriber)
    result = decode(parts).value
    assert np.shares_memory(result, array) is not copy_arrays
    array[0] = 1
    assert result[0] == (0 if copy_arrays else 1)
    with pytest.raises(ValueError):
        result[0] = 2


@pytest.mark.parametrize("dtype", ["O", "(", "f8,O", "x" * 1000, "V8", "f8" + "," * 9])
def test_strange_types_of_arrays(dtype):
    info = msgspec.msgpack.encode((dtype, (1,), 0, 1))
    content = msgspec.msgpack.encode(
        {
            "type": "value",
            "parameter": "P",
            "value": msgspec.msgpack.Ext(messages.EXT_ARRAY, info),
        }
    )
    with pytest.raises(MessageError):
        decode([bytes([messages.VERSION]), content, b"12345678"])


def test_very_deep_message():
    start = msgspec.msgpack.encode({"type": "value", "parameter": "P", "value": 0})
    content = start[:-1] + b"\x91" * 100_000 + b"\x00"
    with pytest.raises(MessageError):
        decode([bytes([messages.VERSION]), content])
