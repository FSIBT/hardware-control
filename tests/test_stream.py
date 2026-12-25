"""Tests for streams: pictures and traces that go directly to a function."""

import os
import subprocess
import sys
import threading
import time

import numpy as np
import pytest
import zmq

import hardware_control as hc
from hardware_control.base import messages, stream, zmq_helper
from hardware_control.base.App import App
from hardware_control.base.health import HealthMonitor
from hardware_control.base.Instrument import Instrument
from hardware_control.base.messages import Data, FromRemote, Hello, More, Subscribe
from hardware_control.base.stream import Receiver, RemoteStream
from hardware_control.gui.widgets.health import HealthWidget

OWN_PROCESS = "HC_TEST_APP_PROCESS"
needs_app = pytest.mark.skipif(
    OWN_PROCESS not in os.environ, reason="needs its own process"
)
no_app = pytest.mark.skipif(OWN_PROCESS in os.environ, reason="already tested")
REMOTE = sys.modules[hc.ZMQSingleInstrument.__module__]


@no_app
def test_in_own_process():
    """Only one QApplication can exist in a process, and other tests create one."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", __file__],
        env={**os.environ, OWN_PROCESS: "1", "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=90,
    )
    assert result.returncode == 0, result.stdout + result.stderr


class Camera(Instrument):
    """Counts its pictures. A command sends several traces."""

    def __init__(self, name="CAM", interval=0.01, size=4):
        super().__init__(name, "127.0.0.1:1")
        self.count = 0
        self.size = size
        self.sent = 0
        self.value = 0
        self.add_stream("IMAGE", self.read_image, interval, lambda: np.zeros(3))
        self.add_stream("TRACE", dummy_return="a trace")
        self.add_command("ACQUIRE", self.acquire, {"n": int})
        self.add_parameter("V", lambda: self.value, self.set_v, type=int)

    def set_v(self, value):
        self.value = value

    def read_image(self):
        self.count += 1
        return np.full(self.size, self.count)

    def acquire(self, n):
        for _ in range(n):
            self.send_stream("TRACE", np.full(self.size, self.sent))
            self.sent += 1

    def establish_connection(self):
        return True

    def close(self):
        pass


def online(driver):
    driver.try_connect()
    return driver


# --- without an App


@no_app
def test_latest_keeps_only_the_newest():
    receiver = Receiver("x", every=False, max_waiting=5)
    for i in range(4):
        receiver.put(i)
    assert receiver.waiting == 1 and receiver.dropped == 3
    assert receiver.take() == 3
    assert receiver.take() is None


@no_app
def test_every_waits_and_close_ends_the_waiting(monkeypatch, caplog):
    monkeypatch.setattr(stream, "SLOW_TIME", 0)
    receiver = Receiver("stream 'x'", every=True, max_waiting=2)
    thread = threading.Thread(target=lambda: [receiver.put(i) for i in range(5)])
    thread.start()
    time.sleep(0.05)
    assert receiver.waiting == 2 and receiver.dropped == 0
    assert [receiver.take(1) for _ in range(2)] == [0, 1]
    time.sleep(0.05)
    assert receiver.waiting == 2 and thread.is_alive()
    receiver.close()
    thread.join(1)
    assert not thread.is_alive()
    assert receiver.dropped == 3  # what did not reach anyone is counted
    with pytest.raises(ValueError, match="max_waiting"):
        Receiver("x", True, 0)


@no_app
def test_slow_function_is_reported_once(monkeypatch, caplog):
    monkeypatch.setattr(stream, "SLOW_TIME", 0)
    receiver = Receiver("stream 'x'", every=True, max_waiting=1)
    monkeypatch.setattr(receiver, "_wait", lambda: time.sleep(0.001))
    receiver.put(0)
    thread = threading.Thread(target=receiver.put, args=(1,))
    thread.start()
    time.sleep(0.05)
    receiver.take()
    thread.join(1)
    assert caplog.text.count("a function is slow") == 1


@no_app
def test_driver_sends_to_all_and_protects_the_array():
    driver = Camera()
    one, two = Receiver("x", True), Receiver("x", True)
    for receiver in (one, two):
        driver.streams["TRACE"].add(receiver)
    data = np.arange(3)
    driver.send_stream("TRACE", data)
    got = one.take()
    assert got.base is data and two.take() is got  # no copies
    with pytest.raises(ValueError):
        got[0] = 1
    data[0] = 5  # the driver can still use its own array
    driver.streams["TRACE"].remove(two)
    driver.send_stream("TRACE", data)
    assert one.waiting == 1 and two.waiting == 0


@no_app
def test_functions_of_the_instrument_change_the_data(caplog):
    driver = Camera()
    receiver = Receiver("x", True, 9)
    driver.streams["TRACE"].add(receiver)
    saved = []

    def save(data):
        saved.append(data)
        if len(data) == 1:
            raise OSError("disk full")
        return data[::2] if len(data) > 2 else None

    driver.on_data("TRACE", save)
    driver.on_data("TRACE", lambda data: f"{len(data)} points")
    driver.send_stream("TRACE", np.arange(10))
    driver.send_stream("TRACE", np.arange(2))
    assert receiver.take() == "5 points" and receiver.take() is None
    assert len(saved) == 2
    for _ in range(3):
        driver.send_stream("TRACE", np.arange(1))
    assert receiver.take() is None
    assert caplog.text.count("Error in the function 'save'") == 1
    assert "stream 'TRACE' of 'CAM'" in caplog.text


@no_app
def test_wrong_names(caplog):
    driver = Camera()
    for call in (
        lambda: driver.send_stream("NO", 1),
        lambda: driver.on_data("NO", print),
        lambda: driver.is_stream_used("NO"),
    ):
        with pytest.raises(ValueError, match="'CAM' has no stream 'NO'"):
            call()
    driver.add_stream("IMAGE")
    assert "already exists" in caplog.text


@no_app
def test_reads_only_if_used_online_and_due(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(zmq_helper.time, "monotonic", lambda: now[0])
    driver = Camera(interval=0.5)
    zmq_helper.read_streams(driver)
    driver._online = True
    zmq_helper.read_streams(driver)
    assert driver.count == 0  # nobody needs it
    driver.on_data("IMAGE", lambda data: None)
    assert driver.is_stream_used("IMAGE") and not driver.is_stream_used("TRACE")
    for _ in range(3):
        zmq_helper.read_streams(driver)
    assert driver.count == 1
    now[0] += 0.5
    zmq_helper.read_streams(driver)
    assert driver.count == 2
    driver._online = False
    now[0] += 0.5
    zmq_helper.read_streams(driver)
    assert driver.count == 2


@no_app
def test_dummy_mode():
    driver = Camera()
    driver._dummy = True
    online(driver)
    got = []
    driver.on_data("IMAGE", got.append)
    driver.on_data("TRACE", got.append)
    zmq_helper.read_streams(driver)
    zmq_helper.read_streams(driver)
    assert len(got) == 2 and got[0].size == 3 and got[1] == "a trace"
    assert driver.count == 0
    streams = driver.streams
    assert streams["IMAGE"].next_read < streams["TRACE"].next_read - 0.5


@no_app
def test_error_while_reading_is_logged_once(monkeypatch, caplog):
    now = [100.0]
    monkeypatch.setattr(zmq_helper.time, "monotonic", lambda: now[0])
    driver = Instrument("CAM", "127.0.0.1:1")
    driver._online = True
    answers = [OSError("no camera")] * 3 + [1, None, OSError("again")]

    def read():
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    driver.add_stream("IMAGE", read)
    got = []
    driver.on_data("IMAGE", got.append)
    while answers:
        zmq_helper.read_streams(driver)
        now[0] += 2
    assert got == [1]
    assert caplog.text.count("cannot read 'IMAGE'") == 2


@no_app
@pytest.mark.parametrize("size", [0, 1, 99, 100, 101, 1000])
def test_large_arrays_are_sent_in_parts(size):
    data = np.arange(size, dtype=np.uint8)
    pair = {"a": data, "b": np.arange(200.0).reshape(20, 10)}
    parts = messages.encode(Data("X", pair), part_size=100)
    assert all(len(part) <= 100 for part in parts[2:])
    got = messages.decode([bytes(part) for part in parts], FromRemote).value
    assert np.array_equal(got["a"], data) and np.array_equal(got["b"], pair["b"])
    with pytest.raises(messages.MessageError):
        messages.decode([bytes(part) for part in parts[:-1]], FromRemote)


@no_app
def test_remote_stream_asks_for_what_it_has_room_for():
    remote = RemoteStream("X")
    sent = []

    def update():
        sent.clear()
        remote.update(sent.append)
        return list(sent)

    assert update() == []
    latest = Receiver("x", every=False)
    remote.add(latest)
    assert update() == [Subscribe("X", "latest"), More("X", 2)]
    assert update() == []
    remote.handle(Data("X", 1, dropped=7))
    assert update() == []  # one waits here, one is on its way
    latest.take()
    assert update() == [More("X", 1)]
    assert remote.dropped == 7

    every = Receiver("x", every=True, max_waiting=3)
    remote.add(every)
    assert update() == [Subscribe("X", "every"), More("X", 1)]
    for i in range(3):
        remote.handle(Data("X", i, dropped=7))
    assert update() == [] and every.waiting == 3
    assert latest.waiting == 1 and remote.dropped == 9
    every.take()
    assert update() == [More("X", 1)]

    remote.connected()  # the other program was restarted
    remote.handle(Data("X", 9, dropped=1))
    assert remote.dropped >= 10
    every.close()
    assert update()[0] == Subscribe("X", "every")
    remote.remove(every)
    remote.remove(latest)
    assert update() == [Subscribe("X", "off")]


# --- a remote program and a simple App


class RemoteProgram:
    """A remote program in a thread, and a socket that acts as the App."""

    def __init__(self, driver, context):
        with zmq.Context() as c, c.socket(zmq.REP) as s:
            address = f"127.0.0.1:{s.bind_to_random_port('tcp://127.0.0.1')}"
        self.driver = driver
        self.address = address
        self.context = context
        self.thread = threading.Thread(
            target=hc.ZMQSingleInstrument, args=(driver, address), daemon=True
        )
        self.thread.start()
        self.connect()

    def connect(self, app="a"):
        self.socket = self.context.socket(zmq.DEALER)
        self.socket.connect(f"tcp://{self.address}")
        self.send(Hello(app))
        assert self.get(messages.Welcome).streams == ["IMAGE", "TRACE"]

    def send(self, message):
        messages.send(self.socket, self.driver.name, message)

    def get(self, kind, timeout=5):
        """Return the next message of this kind, or None."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if self.socket.poll(20):
                _, parts = messages.receive(self.socket)
                message = messages.decode(parts, FromRemote)
                if isinstance(message, kind):
                    return message
        return None


@pytest.fixture
def program():
    context = zmq.Context()
    programs = []

    def start(driver):
        programs.append(RemoteProgram(driver, context))
        return programs[-1]

    yield start
    for p in programs:
        p.send(messages.Stop())
        p.thread.join(5)
        assert not p.thread.is_alive()
    context.destroy(linger=0)


@no_app
def test_remote_program_sends_only_what_was_asked_for(program):
    remote = program(Camera())
    remote.send(Subscribe("IMAGE", "latest"))
    assert remote.get(Data, 0.2) is None
    remote.send(More("IMAGE", 2))
    first, second = remote.get(Data), remote.get(Data)
    assert first.stream == "IMAGE" and second.value[0] > first.value[0]
    assert remote.get(Data, 0.2) is None
    remote.send(More("IMAGE", 1))
    third = remote.get(Data)
    assert third.dropped > 0 and third.value[0] > second.value[0] + 1
    remote.send(Subscribe("IMAGE", "off"))
    remote.send(Subscribe("NO", "every"))
    remote.send(More("NO", 1))
    time.sleep(0.1)
    count = remote.driver.count
    time.sleep(0.1)
    assert remote.driver.count == count


@no_app
def test_remote_driver_that_waits_still_gets_messages(program):
    """The thread that sends the data is the one that handles the connection."""
    remote = program(Camera())
    remote.send(Subscribe("TRACE", "every"))
    remote.send(messages.Command("ACQUIRE", 1, [6], number=1))
    assert remote.get(Data, 0.2) is None
    got = []
    for _ in range(6):
        remote.send(More("TRACE", 1))
        got.append(remote.get(Data | messages.Answer))
    got.append(remote.get(Data | messages.Answer))
    assert [m.value[0] for m in got if isinstance(m, Data)] == list(range(6))
    assert [m.status for m in got if not isinstance(m, Data)] == ["done"]


@no_app
def test_remote_driver_does_not_wait_for_an_app_that_is_gone(program, monkeypatch):
    monkeypatch.setattr(REMOTE, "APP_CHECK_INTERVAL", 0.05)
    remote = program(Camera())
    remote.send(Subscribe("TRACE", "every"))
    remote.send(messages.Command("ACQUIRE", 1, [50]))
    time.sleep(0.2)
    assert remote.driver.sent < 3
    remote.socket.close(0)  # as in a crash
    end = time.monotonic() + 5
    while remote.driver.sent < 50 and time.monotonic() < end:
        time.sleep(0.01)
    assert remote.driver.sent == 50
    assert not remote.driver.is_stream_used("TRACE")
    remote.connect("b")
    remote.send(messages.Get("V"))
    assert remote.get(messages.Value).parameter in ("V", "ONLINE")


@no_app
def test_remote_waiting_driver_and_an_app_that_is_closed(program):
    remote = program(Camera())
    remote.send(Subscribe("TRACE", "every"))
    remote.send(messages.Command("ACQUIRE", 1, [50]))
    time.sleep(0.2)
    assert remote.driver.sent < 3
    remote.send(messages.Stop())
    remote.thread.join(5)
    assert not remote.thread.is_alive() and remote.driver.sent == 50


@no_app
def test_remote_data_from_another_thread_and_large_arrays(program, monkeypatch):
    monkeypatch.setattr(REMOTE.AppSocket, "part_size", 1000)
    remote = program(Camera(size=10_000))
    remote.send(Subscribe("TRACE", "every"))
    remote.send(More("TRACE", 5))
    time.sleep(0.1)
    thread = threading.Thread(target=remote.driver.acquire, args=(5,))
    thread.start()
    for i in range(5):
        assert np.array_equal(remote.get(Data).value, np.full(10_000, i))
    thread.join(1)


@no_app
def test_remote_data_that_cannot_be_sent(program, caplog):
    remote = program(Camera())
    remote.send(Subscribe("TRACE", "every"))
    remote.send(More("TRACE", 1))
    time.sleep(0.1)
    for value in (object(), object(), 5):
        remote.driver.send_stream("TRACE", value)
    assert remote.get(Data).value == 5
    assert caplog.text.count("cannot send this value") == 1


# --- with an App


@pytest.fixture(scope="module")
def app():
    """All tests use the same App, and the last one closes it."""
    return App(app_name="test_stream")


def wait_until(app, predicate, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.002)
    return False


@needs_app
def test_latest_in_the_gui_thread(app):
    driver = Camera("LATEST")
    app.add_instrument(driver)
    got, threads = [], set()

    def slow(data):
        got.append(int(data[0]))
        threads.add(threading.get_ident())
        time.sleep(0.02)

    receiver = app.on_data("LATEST", "IMAGE", slow)
    assert wait_until(app, lambda: len(got) > 5)
    assert got == sorted(set(got)) and got[-1] > len(got)
    assert threads == {threading.get_ident()}
    assert app.get_dropped_data("LATEST") == receiver.dropped > 0
    health = HealthMonitor(app).collect()[1][0]
    assert health.dropped > 0
    widget = HealthWidget(app)
    widget.refresh()
    assert int(widget.table.item(0, 5).text()) > 0

    receiver.stop()
    receiver.stop()
    number = len(got)
    assert not wait_until(app, lambda: len(got) > number + 1, timeout=0.1)
    time.sleep(0.1)
    count = driver.count
    time.sleep(0.1)
    assert driver.count == count  # it is not read anymore


@needs_app
@pytest.mark.parametrize("in_thread", [False, True])
def test_every_gets_all(app, in_thread):
    name = f"every-{in_thread}"
    app.add_instrument(Camera(name))
    got, latest = [], []

    def slow(data):
        time.sleep(0.002)
        got.append(int(data[0]))

    receiver = app.on_data(name, "TRACE", slow, mode="every", in_thread=in_thread)
    app.on_data(name, "TRACE", latest.append)
    assert wait_until(app, lambda: app.is_online(name))
    app.call_instrument_command(name, "ACQUIRE", args=[40])
    assert wait_until(app, lambda: len(got) == 40)
    assert got == list(range(40)) and receiver.dropped == 0
    assert wait_until(app, lambda: latest and latest[-1][0] == 39)


@needs_app
def test_values_are_set_during_a_live_picture(app):
    app.add_instrument(Camera("VALUES"))
    app.on_data("VALUES", "IMAGE", lambda data: None)
    assert wait_until(app, lambda: app.is_online("VALUES"))
    results = []
    app.set_instrument_parameter("VALUES", "V", 3, on_result=results.append)
    assert wait_until(app, lambda: results, timeout=1)
    assert results[0].status == "done"


@needs_app
def test_errors_and_wrong_names(app, caplog):
    app.add_instrument(Camera("ERRORS"))
    app.add_virtual_instrument("virtual", ["x"])
    assert app.list_streams("ERRORS") == ["IMAGE", "TRACE"]
    for arguments, text in (
        (("NO", "IMAGE", print), "unknown instrument 'NO'"),
        (("ERRORS", "NO", print), "'ERRORS' has no stream 'NO'"),
        (("virtual", "x", print), "no stream"),
        (("ERRORS", "IMAGE", print, "all"), "unknown mode 'all'"),
    ):
        with pytest.raises(ValueError, match=text):
            app.on_data(*arguments)
    calls = []

    def broken(data):
        calls.append(1)
        raise RuntimeError("no idea")

    app.on_data("ERRORS", "IMAGE", broken)
    assert wait_until(app, lambda: len(calls) > 3)
    assert caplog.text.count("Error in the function 'broken'") == 1


@needs_app
def test_remote_instrument_and_restart(app, monkeypatch, caplog):
    """The App subscribes before the program runs, and again after it was restarted."""
    monkeypatch.setattr(REMOTE, "RETRY_INTERVAL", 0.05)
    with zmq.Context() as c, c.socket(zmq.REP) as s:
        address = f"127.0.0.1:{s.bind_to_random_port('tcp://127.0.0.1')}"

    def start(driver):
        thread = threading.Thread(
            target=hc.ZMQSingleInstrument, args=(driver, address), daemon=True
        )
        thread.start()
        return thread

    app.add_remote_instrument("REMOTE", address, timeout=0)
    images, traces, latest = [], [], []
    app.on_data("REMOTE", "IMAGE", images.append)
    app.on_data("REMOTE", "TRACE", traces.append, mode="every", in_thread=True)
    app.on_data("REMOTE", "TRACE", latest.append)
    wrong = app.on_data("REMOTE", "NO", print)

    driver = Camera("REMOTE", size=400_000)  # more than one part
    driver.on_data("TRACE", lambda data: data[:3])
    thread = start(driver)
    assert wait_until(app, lambda: len(images) > 5)
    assert app.list_streams("REMOTE") == ["IMAGE", "TRACE"]
    assert "'REMOTE' has no stream 'NO'" in caplog.text and wrong.closed
    assert images[-1].shape == (400_000,) and (images[-1] == images[-1][0]).all()
    app.call_instrument_command("REMOTE", "ACQUIRE", args=[30])
    assert wait_until(app, lambda: len(traces) == 30)
    assert [int(t[0]) for t in traces] == list(range(30))
    assert traces[0].shape == (3,)
    assert wait_until(app, lambda: app.get_dropped_data("REMOTE") > 0)
    with pytest.raises(ValueError, match="no stream"):
        app.on_data("REMOTE", "NO", print)

    app._remote_instruments["REMOTE"].send(messages.Stop())  # ends the program
    thread.join(5)
    assert wait_until(app, lambda: not app.is_online("REMOTE"), timeout=15)
    images.clear()
    thread = start(Camera("REMOTE"))
    assert wait_until(app, lambda: len(images) > 5, timeout=15)
    assert images[-1].shape == (4,)


@needs_app
def test_closing_saves_what_waits_and_does_not_block(app):
    driver = Camera("CLOSE")
    app.add_instrument(driver)
    saved = []

    def save(data):
        time.sleep(0.05)
        saved.append(int(data[0]))

    app.on_data("CLOSE", "TRACE", save, mode="every", in_thread=True, max_waiting=5)
    # nothing handles this one after the App was closed
    app.on_data("CLOSE", "TRACE", lambda data: None, mode="every")
    assert wait_until(app, lambda: app.is_online("CLOSE"))
    app.call_instrument_command("CLOSE", "ACQUIRE", args=[8])
    time.sleep(0.2)
    start = time.monotonic()
    app.close()
    assert time.monotonic() - start < 3
    assert not any(t.is_alive() for t in app.threads if hasattr(t, "is_alive"))
    assert saved == list(range(8))
