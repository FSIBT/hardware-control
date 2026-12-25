"""Tests for the thread that connects an instrument driver to the App."""

import threading
import time

import pytest
import zmq

from hardware_control.base import messages, zmq_helper
from hardware_control.base.Instrument import Instrument
from hardware_control.base.messages import Command, Get, Set, Value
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
        subscriber.connect(adapter.zmq_publisher_address)
        subscriber.subscribe("")
        self.subscribers[driver.name] = subscriber
        self.adapters.append(adapter)
        adapter.start()
        time.sleep(0.3)  # let the subscriptions settle
        return adapter

    def send(self, name, message):
        messages.send(self.publisher, name, message)

    def received(self, name):
        received = []
        while self.subscribers[name].poll(0):
            sender, parts = messages.receive(self.subscribers[name])
            assert sender == name
            received.append(messages.decode(parts))
        return received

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


@pytest.mark.parametrize("other", ["PSU2", "PSU10", "PSU_B", "PSU 2"])
def test_messages_only_reach_the_instrument_they_name(bench, other):
    first, second = Driver("PSU"), Driver(other)
    bench.add(first)
    bench.add(second)
    bench.send(other, Set("V", 42))
    assert wait_for(lambda: second.calls)
    time.sleep(0.2)
    assert second.calls == [42]
    assert first.calls == []


def test_driver_errors_do_not_stop_the_thread(bench):
    driver = Driver("PSU")

    def fail(*args):
        raise RuntimeError("driver bug")

    driver.add_parameter("BAD", read_command=fail, set_command=fail)
    adapter = bench.add(driver)
    for request in [Get("BAD"), Set("BAD", 1), Command("NO"), Value("V", 1)]:
        bench.send("PSU", request)
    bench.publisher.send_multipart([messages.topic("PSU"), b"nonsense"])
    bench.publisher.send_multipart([messages.topic("PSU"), b"\x05", b"nonsense"])
    bench.publisher.send_multipart([messages.topic("PSU")])
    bench.send("PSU", Set("V", 3))
    assert wait_for(lambda: driver.calls == [3])
    assert adapter.is_alive()


def test_error_while_connecting_is_offline_and_retried(bench, monkeypatch):
    monkeypatch.setattr(zmq_helper, "CONNECTION_CHECK_INTERVAL", 0.05)
    driver = Driver("PSU")
    adapter = bench.add(driver)
    assert driver._online

    def fail():
        raise OSError("no route")

    works, driver.try_connect = driver.try_connect, fail
    assert wait_for(lambda: not driver._online)
    driver.try_connect = works
    assert wait_for(lambda: driver._online)
    assert adapter.is_alive()


def test_dying_thread_reports_offline_and_closes(bench, monkeypatch):
    driver = Driver("PSU")
    adapter = bench.add(driver)
    assert driver._online
    bench.received("PSU")

    def fail(*args):
        raise RuntimeError("bug in the loop")

    monkeypatch.setattr(ZMQAdapter.run.__globals__["zmq"].Poller, "poll", fail)
    adapter.join(timeout=5)
    monkeypatch.undo()
    assert not adapter.is_alive()
    assert driver.closed
    assert adapter.zmq_subscriber.closed and adapter.zmq_publisher.closed
    time.sleep(0.1)
    assert bench.received("PSU")[-1] == Value("ONLINE", False)


def test_online_state_is_repeated(bench, monkeypatch):
    monkeypatch.setattr(zmq_helper, "CONNECTION_CHECK_INTERVAL", 0.05)
    bench.add(Driver("PSU"))
    time.sleep(0.3)
    received = bench.received("PSU")
    assert len(received) > 2
    assert all(message == Value("ONLINE", True) for message in received)


def test_lost_connection_is_reported_at_once(bench):
    driver = Driver("PSU")

    def lose(value):
        driver._online = False

    driver.add_parameter("LOSE", set_command=lose)
    bench.add(driver)
    bench.received("PSU")
    bench.send("PSU", Set("LOSE", 1))
    time.sleep(0.5)
    assert Value("ONLINE", False) in bench.received("PSU")


def test_waiting_messages_are_handled_without_delay(bench):
    driver = Driver("PSU")
    bench.add(driver)
    start = time.monotonic()
    for i in range(50):
        bench.send("PSU", Set("V", i, 2))
    assert wait_for(lambda: len(driver.calls) == 50)
    assert time.monotonic() - start < 2.5  # was 0.1 s for each message
    assert driver.calls == list(range(50))


def test_high_priority_overtakes_waiting_messages(bench):
    driver = Driver("PSU")

    def slow(value):
        time.sleep(0.05)
        driver.calls.append(value)

    names = [f"SLOW{i}" for i in range(20)]
    for name in names:
        driver.add_parameter(name, set_command=slow)
    bench.add(driver)
    for name in names:
        bench.send("PSU", Set(name, name, 0))
    time.sleep(0.1)
    bench.send("PSU", Set("V", "now", 2))
    assert wait_for(lambda: len(driver.calls) == 21)
    assert driver.calls.index("now") < 8


def test_busy_queue_does_not_check_the_connection_more_often(bench):
    driver = Driver("PSU")
    checks = []
    driver.check_connection = lambda: checks.append(1) or True
    bench.add(driver)
    checks.clear()
    for i in range(500):
        bench.send("PSU", Set("V", i, 2))
    assert wait_for(lambda: len(driver.calls) == 500)
    assert len(checks) <= 1
