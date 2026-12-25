"""Tests for the queues of an adapter and how it handles a message."""

import numpy as np
import pytest

from hardware_control.base.messages import Command, Get, Set, Value, decode, topic
from hardware_control.base.zmq_helper import (
    add_ZMQ_message_to_queue,
    handle_ZMQ_message_from_app,
)


class Instrument:
    """Records what it is asked to do."""

    name = "PSU"
    shared_arrays = ("SHARED",)

    def __init__(self):
        self.calls = []
        self.values = {"A": 1, "NONE": None, "BAD": object()}
        self.values["COPY"] = self.values["SHARED"] = np.arange(3)
        self.read_commands = self.values

    def command(self, name):
        self.calls.append(name)

    def get_value(self, parameter):
        return self.values[parameter]

    def __setitem__(self, parameter, value):
        self.calls.append((parameter, value))


class Adapter:
    def __init__(self, messages=()):
        self.name = "PSU"
        self.priority_queue = {0: [], 1: [], 2: []}
        self.instrument = Instrument()
        self.zmq_publisher = self
        self.sent = []
        for message in messages:
            add_ZMQ_message_to_queue(self, message)

    def send_multipart(self, parts, copy):
        assert parts[0] == topic("PSU")
        self.sent.append(parts[1:])


def test_highest_priority_first():
    adapter = Adapter([Command("low", 0), Command("middle", 1), Command("high", 2)])
    for _ in range(4):  # once with nothing to do
        handle_ZMQ_message_from_app(adapter)
    assert adapter.instrument.calls == ["high", "middle", "low"]


@pytest.mark.parametrize("value", ["two words", 3, 1.5, True, "", [1, 2]])
def test_set_keeps_the_type(value):
    adapter = Adapter([Set("A", value)])
    handle_ZMQ_message_from_app(adapter)
    assert adapter.instrument.calls == [("A", value)]
    assert type(adapter.instrument.calls[0][1]) is type(value)


def test_get():
    adapter = Adapter([Get("A")])
    handle_ZMQ_message_from_app(adapter)
    assert decode(adapter.sent[0]) == Value("A", 1)


@pytest.mark.parametrize("parameter, shared", [("COPY", False), ("SHARED", True)])
def test_arrays_are_copied_unless_the_driver_says_otherwise(parameter, shared):
    adapter = Adapter([Get(parameter)])
    handle_ZMQ_message_from_app(adapter)
    result = decode(adapter.sent[0]).value
    assert np.shares_memory(result, adapter.instrument.values[parameter]) is shared


@pytest.mark.parametrize(
    "parameter, error", [("NONE", ""), ("BAD", "cannot send"), ("X", "not available")]
)
def test_get_without_a_value(parameter, error, caplog):
    adapter = Adapter([Get(parameter)])
    handle_ZMQ_message_from_app(adapter)
    assert adapter.sent == []
    assert error in caplog.text and bool(caplog.text) is bool(error)


@pytest.mark.parametrize("message", [Get("A", 3), Get("A", -1), Value("A", 1)])
def test_invalid_request_is_logged(message, caplog):
    adapter = Adapter([message])
    assert adapter.priority_queue == {0: [], 1: [], 2: []}
    assert "ERROR" in caplog.text


@pytest.mark.parametrize("priority", [0, 1])
def test_new_message_replaces_the_waiting_one(priority):
    def message(kind, *args):
        return kind(*args, priority)

    adapter = Adapter(
        [
            message(Set, "CH10", 1),
            message(Set, "CH1", np.arange(3)),
            message(Get, "CH1"),
            message(Command, "CH1"),
            message(Set, "CH1", 2),
            message(Get, "CH10"),
            message(Get, "CH1"),
            message(Command, "CH1"),
            message(Set, "CH10", 3),
        ]
    )
    assert adapter.priority_queue[priority] == [
        message(Get, "CH1"),
        message(Command, "CH1"),
        message(Set, "CH1", 2),
        message(Get, "CH10"),
        message(Set, "CH10", 3),
    ]


def test_highest_priority_is_never_dropped():
    adapter = Adapter([Set("A", 1, 2), Set("A", 1, 2), Get("A", 2), Get("A", 2)])
    assert len(adapter.priority_queue[2]) == 4
