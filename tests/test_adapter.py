"""Tests for the thread that connects an instrument driver to the App."""

import threading
import time

import pytest
import zmq

from hardware_control.base.Instrument import Instrument
from hardware_control.base.ZMQAdapter import ZMQAdapter


def wait_for(condition, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


class Driver(Instrument):
    """A driver without hardware that records what it is asked to do."""

    def __init__(self, name):
        super().__init__(name, "127.0.0.1:1")
        self.calls = []
        self.closed = False
        self.add_parameter(
            "V",
            read_command=lambda: 1,
            set_command=lambda value: self.calls.append(value),
        )

    def establish_connection(self):
        return True

    def close(self):
        self.closed = True


class Bench:
    """Stands in for the App: sends requests and collects what adapters publish."""

    def __init__(self):
        self.context = zmq.Context()
        self.context.linger = 0
        self.publisher = self.context.socket(zmq.PUB)
        port = self.publisher.bind_to_random_port("tcp://127.0.0.1")
        self.address = f"tcp://127.0.0.1:{port}"
        self.stop = threading.Event()
        self.adapters = []
        self.subscribers = {}

    def add(self, driver):
        adapter = ZMQAdapter(driver, self.stop, self.context, self.address)
        subscriber = self.context.socket(zmq.SUB)
        subscriber.connect(f"tcp://127.0.0.1:{adapter.zmq_publisher_port}")
        subscriber.subscribe("")
        self.subscribers[driver.name] = subscriber
        self.adapters.append(adapter)
        adapter.start()
        time.sleep(0.3)  # let the subscriptions settle
        return adapter

    def send(self, message):
        self.publisher.send_string(message)

    def received(self, name):
        messages = []
        while self.subscribers[name].poll(0):
            messages.append(self.subscribers[name].recv_string())
        return messages

    def close(self):
        self.stop.set()
        for adapter in self.adapters:
            adapter.join(timeout=5)
        for subscriber in self.subscribers.values():
            subscriber.close()
        self.publisher.close()
        self.context.term()


@pytest.fixture
def bench():
    b = Bench()
    yield b
    b.close()


@pytest.mark.parametrize("other", ["PSU2", "PSU10", "PSU_B"])
def test_messages_only_reach_the_instrument_they_name(bench, other):
    first, second = Driver("PSU"), Driver(other)
    bench.add(first)
    bench.add(second)
    bench.send(f"{other} 1 set V 42")
    assert wait_for(lambda: second.calls)
    time.sleep(0.2)
    assert second.calls == ["42"]
    assert first.calls == []
