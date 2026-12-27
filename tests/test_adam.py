"""ADAM modules talk UDP: they are only online while they answer."""

import socket
import threading

import pytest

from hardware_control.instruments import Adam_6015, Adam_6024


class FakeAdam:
    """A UDP socket on this computer that answers like an ADAM module, or not."""

    def __init__(self, answer: bool):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.settimeout(0.1)
        self.port = self.socket.getsockname()[1]
        self.answer = answer
        self.running = True
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while self.running:
            try:
                _, sender = self.socket.recvfrom(200)
            except TimeoutError:
                continue
            if self.answer:
                self.socket.sendto(
                    b">+01.000+02.000+03.000+04.000+05.000+06.000\r", sender
                )

    def close(self):
        self.running = False
        self.thread.join()
        self.socket.close()


@pytest.fixture
def adam_port(request):
    fake = FakeAdam(answer=request.param)
    yield fake.port
    fake.close()


def connect(adam):
    adam.try_connect()  # the first attempt is skipped while the program starts
    return adam.try_connect()


@pytest.mark.parametrize("adam_port", [True], indirect=True)
@pytest.mark.parametrize("cls", [Adam_6024, Adam_6015])
def test_an_adam_that_answers_is_online(adam_port, cls):
    adam = cls("adam", f"127.0.0.1:{adam_port}")
    assert connect(adam)
    assert adam.try_connect()


@pytest.mark.parametrize("adam_port", [False], indirect=True)
@pytest.mark.parametrize("cls", [Adam_6024, Adam_6015])
def test_an_adam_that_does_not_answer_stays_offline(adam_port, cls):
    adam = cls("adam", f"127.0.0.1:{adam_port}")
    assert not connect(adam)
    assert not adam._online


@pytest.mark.parametrize("cls", [Adam_6024, Adam_6015])
def test_an_unreachable_adam_stays_offline(cls):
    """A closed port is refused at once, the error must not escape."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    adam = cls("adam", f"127.0.0.1:{port}")
    assert not connect(adam)
    assert not connect(adam)
