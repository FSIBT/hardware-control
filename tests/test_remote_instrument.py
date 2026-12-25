"""Tests for instruments that run in another program (ZMQSingleInstrument)."""

import sys
import threading
import time

import pytest
import zmq

from hardware_control.base import messages, zmq_helper
from hardware_control.base.Instrument import Instrument
from hardware_control.base.messages import Command, Get, Set, Value
from hardware_control.base.parameter import Parameter
from hardware_control.base.ZMQRemoteAdapter import ZMQRemoteAdapter, ZMQSingleInstrument
from hardware_control.remote import HardwareControlClient

# the package has a class with the name of the module
MODULE = sys.modules[ZMQRemoteAdapter.__module__]
TOKEN = "a long text that nobody can guess"


def free_address():
    with zmq.Context() as context, context.socket(zmq.REP) as s:
        return f"127.0.0.1:{s.bind_to_random_port('tcp://127.0.0.1')}"


class Driver(Instrument):
    def __init__(self, name="PSU"):
        super().__init__(name, "127.0.0.1:1")
        self.calls = []
        self.closed = False
        self.release = threading.Event()
        self.add_parameter(
            "V", set_command=self.calls.append, type=float, unit="V", maximum=10
        )
        self.add_parameter("SLOW", set_command=self.wait, read_command=lambda: 1)
        self.add_command("MOVE", lambda *a: self.calls.append(a), {"to": int})

    def wait(self, value):
        self.release.wait(10)

    def establish_connection(self):
        return True

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(MODULE, "RETRY_INTERVAL", 0.05)
    monkeypatch.setattr(MODULE, "BUSY_INTERVAL", 0.05)


@pytest.fixture
def context():
    context = zmq.Context()
    context.linger = 0
    yield context
    context.destroy(linger=0)


class Remote:
    """A remote program, in a thread."""

    def __init__(self, address=None, driver=None, **kwargs):
        self.address = address or free_address()
        self.driver = driver or Driver()
        self.thread = threading.Thread(
            target=ZMQSingleInstrument,
            args=(self.driver, self.address),
            kwargs=kwargs,
            daemon=True,
        )
        self.thread.start()

    def ended(self):
        self.thread.join(timeout=5)
        return not self.thread.is_alive() and self.driver.closed


def adapter(context, remote, name="PSU", token=None):
    return ZMQRemoteAdapter(name, remote.address, context, token)


def connect(context, remote, **kwargs):
    remote_adapter = adapter(context, remote, **kwargs)
    assert wait_for(lambda: remote_adapter.check() and remote_adapter.connected)
    return remote_adapter


def received(remote_adapter):
    result = []
    while remote_adapter.subscriber.poll(300):
        _, parts = messages.receive(remote_adapter.subscriber)
        result.append(messages.decode(parts))
    return result


def wait_for(condition, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.mark.parametrize("token", [None, TOKEN])
def test_remote_instrument(context, token):
    remote = Remote(token=token)
    app = connect(context, remote, token=token)
    assert app.parameters == (["SLOW", "ONLINE"], ["V", "SLOW"], ["MOVE"])
    assert app.descriptions["V"] == Parameter(float, "V", maximum=10)
    assert app.arguments == {"MOVE": {"to": Parameter(int)}}
    # the online state arrives without waiting for the next connection check
    assert received(app)[0] == Value("ONLINE", True)
    app.send(Set("V", 5, number=1))
    app.send(Command("MOVE", arguments=[3], number=2))
    app.send(Get("SLOW"))
    answers = received(app)
    assert remote.driver.calls == [5, (3,)]
    assert [a.number for a in answers[:2]] == [1, 2]
    assert answers[2] == Value("SLOW", 1)
    app.join()
    assert remote.ended()
    app.send(Set("V", 1))  # does nothing


@pytest.mark.parametrize(
    "server, client", [(TOKEN, TOKEN + "."), (TOKEN, None), (None, TOKEN)]
)
def test_other_token(context, caplog, server, client):
    remote = Remote(token=server)
    app = adapter(context, remote, token=client)
    assert not wait_for(app.check, timeout=1)
    assert not app.connected
    assert caplog.text.count("the token is different, or only set on one side") == 1
    assert TOKEN not in caplog.text
    # it can still be used with the correct one
    good = connect(context, remote, token=server)
    good.join()
    app.join()
    assert remote.ended()


def test_checks_of_the_token(context, caplog):
    for token in ("", 5):
        with pytest.raises(ValueError, match="token"):
            ZMQRemoteAdapter("PSU", "127.0.0.1:4444", context, token)
        with pytest.raises(ValueError, match="token"):
            ZMQSingleInstrument(Driver(), free_address(), token=token)
    ZMQRemoteAdapter("PSU", "127.0.0.1:4444", context, "abc").join()
    assert "easy to guess" in caplog.text


@pytest.mark.parametrize("token", [None, TOKEN])
def test_app_can_connect_again_after_a_crash(context, token):
    remote = Remote(token=token)
    crashed = zmq.Context()
    first = connect(crashed, remote, token=token)
    first.send(Set("V", 1))
    assert wait_for(lambda: remote.driver.calls == [1])
    crashed.destroy(linger=0)  # without telling the remote program
    second = connect(context, remote, token=token)
    second.send(Set("V", 2))
    assert wait_for(lambda: remote.driver.calls == [1, 2])
    second.join()
    assert remote.ended()


def test_remote_program_is_restarted(context):
    remote = Remote()
    app = connect(context, remote)
    app.send(messages.Stop())
    assert remote.ended()
    assert wait_for(app.check) and not app.connected
    remote = Remote(remote.address)
    assert wait_for(app.check) and app.connected
    app.send(Set("V", 2))
    assert wait_for(lambda: remote.driver.calls == [2])


def test_keep_running(context):
    remote = Remote(keep_running=True)
    for value in (1, 2):
        app = connect(context, remote)
        app.send(Set("V", value))
        app.join()
        # what was sent before closing the App is still done
        assert wait_for(lambda value=value: remote.driver.calls[-1:] == [value])
    assert not remote.driver.closed


def test_other_instrument_is_an_error_logged_once(context, caplog):
    remote = Remote()
    app = adapter(context, remote, name="OTHER")
    assert not wait_for(app.check, timeout=0.5)
    assert not app.connected
    assert caplog.text.count("the instrument there is 'PSU'") == 1


def test_slow_program_keeps_the_connection(context, monkeypatch):
    """A program that waits for its instrument is still there."""
    monkeypatch.setattr(MODULE, "HEARTBEAT_INTERVAL", 50)
    monkeypatch.setattr(MODULE, "HEARTBEAT_TIMEOUT", 200)
    remote = Remote()
    app = connect(context, remote)
    app.send(Set("SLOW", 1, 2))
    app.send(Set("V", 7))
    assert not wait_for(app.check, timeout=1)
    assert app.connected and remote.driver.calls == []
    remote.driver.release.set()
    assert wait_for(lambda: remote.driver.calls == [7])
    app.join()
    assert remote.ended()


def test_new_limits_are_reported(context):
    remote = Remote()
    app = connect(context, remote)
    descriptions = app.descriptions
    remote.driver.descriptions["V"] = Parameter(float, "V", maximum=20)
    for message in received(app):
        if not isinstance(message, Value):
            app.handle(message)
    assert descriptions["V"].maximum == 20
    app.join()


def test_client_works_again_after_a_zmq_error(context, monkeypatch):
    client = HardwareControlClient("ipc:///tmp/does-not-exist", pid=1, timeout=100)
    monkeypatch.setattr(client, "is_alive", lambda: True)
    client.socket.send_string("a request that never got a reply")
    with pytest.raises(RuntimeError, match="communication error"):
        client.list_instruments()
    with pytest.raises(RuntimeError, match="Timeout"):
        client.list_instruments()
    client.close()


def test_an_app_that_was_replaced_goes_offline_and_gets_it_back(context, caplog):
    remote = Remote(keep_running=True)
    first = connect(context, remote)
    second = connect(context, remote)
    for message in received(first):  # done by the App
        if not isinstance(message, Value):
            first.handle(message)
    assert first.check() and not first.connected
    # it does not take the instrument back
    assert not wait_for(first.check, timeout=0.5)
    assert caplog.text.count("Another app now uses") == 1
    second.send(Set("V", 1))
    assert wait_for(lambda: remote.driver.calls == [1])
    # until the other one is closed
    second.join()
    assert wait_for(first.check) and first.connected
    first.send(Set("V", 2))
    assert wait_for(lambda: remote.driver.calls == [1, 2])


def test_messages_from_a_replaced_app_are_ignored(context):
    remote = Remote()
    first = connect(context, remote)
    second = connect(context, remote)
    first.send(Set("V", 1))
    first.join()
    time.sleep(0.3)
    assert remote.thread.is_alive() and remote.driver.calls == []
    second.join()
    assert remote.ended()


def test_version_4_app(context, caplog):
    remote = Remote()
    with context.socket(zmq.REQ) as old:
        old.rcvtimeo = 5000
        old.connect(f"tcp://{remote.address}")
        for _ in range(2):  # it always gets a reply
            old.send_string("APP tcp://127.0.0.1:1")
            assert "version 5" in old.recv_string()
    assert "runs version 4.x of hardware-control" in caplog.text
    connect(context, remote).join()
    assert remote.ended()


def test_version_4_remote_program(context, caplog, monkeypatch):
    monkeypatch.setattr(MODULE, "OLD_VERSION_TIME", 0.1)
    monkeypatch.setattr(MODULE, "RETRY_INTERVAL", 60)
    with context.socket(zmq.REP) as old:
        port = old.bind_to_random_port("tcp://127.0.0.1")
        app = ZMQRemoteAdapter("PSU", f"127.0.0.1:{port}", context)
        question = []

        def asked():
            app.check()
            try:
                question.append(old.recv_string(zmq.NOBLOCK))
            except zmq.Again:
                pass
            return question

        assert wait_for(asked)
        old.send_string("Unknown command")
        wait_for(app.check, timeout=0.5)
    assert "runs version 4.x of hardware-control" in caplog.text
    app.join()


@pytest.mark.parametrize("parts", [[], [b"x"], [b"PSU\x00", b"\x05", b"junk"], [b""]])
def test_strange_messages_do_not_stop_the_program(context, parts):
    remote = Remote()
    with context.socket(zmq.DEALER) as s:
        s.linger = 0
        s.connect(f"tcp://{remote.address}")
        s.send_multipart(parts or [b"", b"", b""])
        app = connect(context, remote)
        assert remote.thread.is_alive()
    app.join()
    assert remote.ended()


def test_finish_requests(monkeypatch):
    """After closing the App only what it asked for last is done, for a limited time."""

    class Adapter:
        name = "PSU"

    adapter = Adapter()
    adapter.instrument = driver = Driver()
    driver._online = True
    adapter.zmq_publisher = None
    queues = {
        0: [Get("SLOW")],
        1: [Get("SLOW"), Set("V", 1, read_back=True), Command("MOVE", 1, [2])],
        2: [Set("V", 9, 2)],
    }
    adapter.priority_queue = {k: list(v) for k, v in queues.items()}
    zmq_helper.finish_requests(adapter)
    assert driver.calls == [1, (2,)]
    monkeypatch.setattr(zmq_helper, "FINISH_TIME", 0)
    adapter.priority_queue = {k: list(v) for k, v in queues.items()}
    zmq_helper.finish_requests(adapter)
    assert len(driver.calls) == 2


def test_an_app_gets_the_instrument_back_after_the_other_one_crashed(context):
    remote = Remote(keep_running=True)
    first = connect(context, remote)
    second = connect(context, remote)
    for message in received(first):  # done by the App
        if not isinstance(message, Value):
            first.handle(message)
    assert first.check() and not first.connected
    second.subscriber.close(linger=0)  # without a message that it is gone
    assert wait_for(first.check, timeout=15) and first.connected
