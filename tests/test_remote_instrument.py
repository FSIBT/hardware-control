"""Tests for instruments that run in another program (ZMQSingleInstrument)."""

import threading
import time

import pytest
import zmq

from hardware_control.base.Instrument import Instrument
from hardware_control.base.ZMQRemoteAdapter import ZMQRemoteAdapter, ZMQSingleInstrument
from hardware_control.remote import HardwareControlClient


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
    def __init__(self, context, address, name="PSU", **kwargs):
        self.publisher = context.socket(zmq.PUB)
        port = self.publisher.bind_to_random_port("tcp://127.0.0.1")
        self.remote = ZMQRemoteAdapter(
            name, address, context, f"tcp://127.0.0.1:{port}", **kwargs
        )
        self.subscriber = context.socket(zmq.SUB)
        self.subscriber.connect(
            f"tcp://{self.remote.instrument_ipaddress}:{self.remote.instrument_port}"
        )
        self.subscriber.subscribe("")
        time.sleep(0.3)


def wait_for(condition, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not condition():
        time.sleep(0.01)
    return condition()


def test_remote_instrument(context, remote):
    driver, address, thread = remote
    app = FakeApp(context, address)
    assert app.remote.list_parameters() == [["ONLINE"], ["V"], []]
    app.publisher.send_string("PSU 1 set V 5")
    app.publisher.send_string("PSU2 1 set V 6")
    assert wait_for(lambda: driver.calls)
    app.remote.join()
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert driver.calls == ["5"]
    assert driver.closed


def test_app_can_connect_again_after_a_crash(context, remote):
    driver, address, thread = remote
    first = FakeApp(context, address)
    first.publisher.send_string("PSU 1 set V 1")
    assert wait_for(lambda: driver.calls == ["1"])
    second = FakeApp(context, address)  # the first one did not send STOP
    second.publisher.send_string("PSU 1 set V 2")
    assert wait_for(lambda: driver.calls == ["1", "2"])
    first.publisher.send_string("PSU 1 set V 3")
    time.sleep(0.3)
    assert driver.calls == ["1", "2"]
    second.remote.join()
    thread.join(timeout=5)
    assert not thread.is_alive()


def test_unknown_request_gets_a_reply(context, remote):
    _, address, thread = remote
    app = FakeApp(context, address)
    assert app.remote._request("DANCE") == "Unknown command"
    app.remote.join()
    thread.join(timeout=5)


def test_no_remote_program_is_an_error_after_the_timeout(context):
    start = time.monotonic()
    with pytest.raises(ConnectionError, match="PSU"):
        ZMQRemoteAdapter("PSU", free_address(), context, "tcp://x:1", timeout=0.2)
    assert time.monotonic() - start < 2


def test_other_instrument_is_an_error(context, remote):
    with pytest.raises(ConnectionError, match="OTHER"):
        FakeApp(context, remote[1], name="OTHER")


def test_requests_work_again_after_a_timeout(context, remote):
    """The remote program can be slow, for example while its instrument is."""
    driver, address, thread = remote
    app = FakeApp(context, address)
    slow = threading.Event()
    driver.add_parameter("SLOW", set_command=lambda value: slow.wait(10))
    app.publisher.send_string("PSU 1 set SLOW 1")
    time.sleep(0.3)
    with pytest.raises(ConnectionError):
        app.remote._request("LIST_PARAMETERS", timeout=0.2)
    slow.set()
    assert "V" in app.remote.list_parameters()[1]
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
