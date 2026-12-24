"""Fake devices for driver tests: they record what is sent and return scripted replies."""

from hardware_control.base.Instrument import Instrument


class FakeVisa:
    """Stands in for a pyvisa resource."""

    def __init__(self, replies=None):
        self.replies = replies or {}
        self.sent = []

    def write(self, command):
        self.sent.append(command)

    def read(self, termination=None):
        return self.replies[self.sent[-1]]


class FakeSocket:
    """Stands in for a socket; ``replies`` maps a sent string to the reply bytes."""

    def __init__(self, replies=None, default=b""):
        self.replies = replies or {}
        self.default = default
        self.sent = []

    def sendall(self, data):
        self.sent.append(data.decode())

    send = sendall

    def recv(self, size):
        return self.replies.get(self.sent[-1], self.default)


def online(instrument, device):
    """Connect ``instrument`` to a fake device and return the instrument."""
    is_socket = isinstance(device, FakeSocket)
    instrument.connection_type = Instrument.SOCKET if is_socket else Instrument.VISA
    instrument.device = device
    instrument._online = True
    return instrument
