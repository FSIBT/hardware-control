"""Tests for instruments that run in another program (ZMQSingleInstrument)."""

import sys
import threading
import time

import pytest
import zmq

from hardware_control.base import messages
from hardware_control.base.Instrument import Instrument
from hardware_control.base.messages import Set, Value
from hardware_control.base.ZMQRemoteAdapter import ZMQRemoteAdapter, ZMQSingleInstrument
from hardware_control.remote import HardwareControlClient

# the package has a class with the name of the module
ZMQRemoteAdapter_module = sys.modules[ZMQRemoteAdapter.__module__]


def free_address():
    with zmq.Context() as context, context.socket(zmq.REP) as s:
        return f"127.0.0.1:{s.bind_to_random_port('tcp://127.0.0.1')}"


class Driver(Instrument):
    def __init__(self, name="PSU"):
        super().__init__(name, "127.0.0.1:1")
        self.calls = []
        self.closed = False
        self.add_parameter("V", set_command=self.calls.append)

    def establish_connection(self):
        return True

    def close(self):
        self.closed = True


@pytest.fixture
def context():
    context = zmq.Context()
    context.linger = 0
    yield context
    context.destroy(linger=0)


@pytest.fixture
def remote():
    driver, address = Driver(), free_address()
    thread = threading.Thread(
        target=ZMQSingleInstrument, args=(driver, address), daemon=True
    )
    thread.start()
    return driver, address, thread


class FakeApp:
    def __init__(self, context, address, name="PSU"):
        self.publisher = context.socket(zmq.PUB)
        port = self.publisher.bind_to_random_port("tcp://127.0.0.1")
        self.remote = ZMQRemoteAdapter(
            name, address, context, f"tcp://127.0.0.1:{port}"
        )

    def send(self, name, message):
        messages.send(self.publisher, name, message)

    def connect(self):
        assert wait_for(lambda: self.remote.check() or self.remote.connected)
        time.sleep(0.3)
        return self


def wait_for(condition, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_remote_instrument(context, remote):
    driver, address, thread = remote
    app = FakeApp(context, address).connect()
    assert app.remote.parameters == (["ONLINE"], ["V"], [])
    # the online state arrives without waiting for the next connection check
    name, parts = messages.receive(app.remote.subscriber)
    assert (name, messages.decode(parts)) == ("PSU", Value("ONLINE", True))
    app.send("PSU", Set("V", 5))
    app.send("PSU2", Set("V", 6))
    assert wait_for(lambda: driver.calls)
    app.remote.join()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert driver.calls == [5]
    assert driver.closed


def test_app_can_connect_again_after_a_crash(context, remote):
    driver, address, thread = remote
    first = FakeApp(context, address).connect()
    first.send("PSU", Set("V", 1))
    assert wait_for(lambda: driver.calls == [1])
    # the first one did not send STOP
    second = FakeApp(context, address).connect()
    second.send("PSU", Set("V", 2))
    assert wait_for(lambda: driver.calls == [1, 2])
    first.send("PSU", Set("V", 3))
    time.sleep(0.3)
    assert driver.calls == [1, 2]
    second.remote.join()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_unknown_request_gets_a_reply(context, remote):
    _, address, thread = remote
    app = FakeApp(context, address).connect()
    app.remote._new_socket()
    app.remote.req_rep_socket.setsockopt(zmq.RCVTIMEO, 5000)
    app.remote.req_rep_socket.send_string("DANCE")
    assert app.remote.req_rep_socket.recv_string() == "Unknown command"
    app.remote.join()
    thread.join(timeout=5)


def test_other_instrument_is_an_error_logged_once(context, remote, monkeypatch, caplog):
    monkeypatch.setattr(ZMQRemoteAdapter_module, "CONNECTION_CHECK_INTERVAL", 0.05)
    app = FakeApp(context, remote[1], name="OTHER")
    assert not wait_for(app.remote.check, timeout=0.5)
    assert not app.remote.connected
    assert caplog.text.count("expected this instrument") == 1


def test_slow_program_loses_the_connection_and_comes_back(context, remote, monkeypatch):
    """A program that waits for its instrument does not answer."""
    monkeypatch.setattr(ZMQRemoteAdapter_module, "CONNECTION_CHECK_INTERVAL", 0.05)
    monkeypatch.setattr(ZMQRemoteAdapter_module, "REMOTE_TIMEOUT", 0.5)
    driver, address, thread = remote
    app = FakeApp(context, address).connect()
    slow = threading.Event()
    driver.add_parameter("SLOW", set_command=lambda value: slow.wait(10))
    app.send("PSU", Set("SLOW", 1))
    app.send("PSU", Set("V", 7))
    assert wait_for(app.remote.check)
    assert not app.remote.connected
    slow.set()
    app.connect()
    assert "SLOW" in app.remote.parameters[1]
    # the same app connected again, so its requests are not dropped
    assert wait_for(lambda: driver.calls == [7])
    app.send("PSU", Set("V", 8))
    assert wait_for(lambda: driver.calls == [7, 8])
    app.remote.join()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_client_works_again_after_a_zmq_error(context, monkeypatch):
    client = HardwareControlClient("ipc:///tmp/does-not-exist", pid=1, timeout=100)
    monkeypatch.setattr(client, "is_alive", lambda: True)
    client.socket.send_string("a request that never got a reply")
    with pytest.raises(RuntimeError, match="communication error"):
        client.list_instruments()
    with pytest.raises(RuntimeError, match="Timeout"):
        client.list_instruments()
    client.close()


def test_an_app_that_was_replaced_goes_offline(context, monkeypatch, caplog):
    monkeypatch.setattr(ZMQRemoteAdapter_module, "CONNECTION_CHECK_INTERVAL", 0.05)
    address = free_address()

    def start():
        driver = Driver()
        thread = threading.Thread(
            target=ZMQSingleInstrument, args=(driver, address), daemon=True
        )
        thread.start()
        return thread

    thread = start()
    first = FakeApp(context, address).connect()
    second = FakeApp(context, address).connect()
    assert wait_for(lambda: first.remote.check() and not first.remote.connected)
    # it does not take the instrument back, also not after a time without a reply
    monkeypatch.setattr(ZMQRemoteAdapter_module, "REMOTE_TIMEOUT", 0.0)
    for _ in range(50):
        first.remote.check()
        time.sleep(0.01)
    monkeypatch.setattr(ZMQRemoteAdapter_module, "REMOTE_TIMEOUT", 30.0)
    assert not first.remote.connected
    assert caplog.text.count("Another app now uses") == 1
    assert not wait_for(lambda: second.remote.check(), timeout=0.3)
    assert second.remote.connected

    # the program goes on if the first app is closed before it noticed
    first.remote.connected = True
    first.remote.join()
    time.sleep(0.2)
    assert thread.is_alive()
    second.remote.join()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_an_app_that_was_replaced_uses_a_restarted_program(context, monkeypatch):
    monkeypatch.setattr(ZMQRemoteAdapter_module, "CONNECTION_CHECK_INTERVAL", 0.05)
    address = free_address()
    threads = []

    def start():
        thread = threading.Thread(
            target=ZMQSingleInstrument, args=(Driver(), address), daemon=True
        )
        thread.start()
        threads.append(thread)

    start()
    first = FakeApp(context, address).connect()
    second = FakeApp(context, address).connect()
    assert wait_for(lambda: first.remote.check() and not first.remote.connected)
    second.remote.join()
    threads[0].join(timeout=5)
    start()
    assert wait_for(lambda: first.remote.check() and first.remote.connected)
    first.remote.join()
    threads[1].join(timeout=5)
    assert not threads[1].is_alive()
