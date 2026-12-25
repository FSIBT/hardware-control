"""An App for tests, without a QApplication and ZMQ sockets."""

import inspect
import itertools
import threading
from unittest.mock import Mock

from hardware_control.base.alarm_manager import AlarmManager
from hardware_control.base.App import App
from hardware_control.base.messages import decode
from hardware_control.base.remote_access import RemoteAccess
from hardware_control.base.result import Status


class Publisher:
    """Record the messages that the App sends to the instruments."""

    closed = False

    def __init__(self):
        self.messages = []

    def send_multipart(self, parts, copy):
        name = parts[0].removesuffix(b"\x00").decode()
        self.messages.append((name, decode(parts[1:])))


class FakeApp:
    """Use the App methods without a QApplication and ZMQ sockets."""

    app_name = "fake"
    WRITE_COMMANDS = App.WRITE_COMMANDS

    def __getattr__(self, name):
        method = inspect.getattr_static(App, name)
        return method.__get__(self, type(self))

    def __init__(self, dummy=False, directory=None):
        self.dummy = dummy
        self.remote_access = RemoteAccess(self.app_name, directory)
        self.zmq_publisher = Publisher()
        self.stop_threads_event = threading.Event()
        self.continuous_commands = set()
        self._unknown_parameters = {}
        self._numbers = itertools.count(1)
        self._requests = {}
        self._waiting_replies = []
        self._handling_value = False
        self._remote_instruments = {}
        self._online_states = {"PSU": True}
        self._create_user_settings()
        self.settings_restore = Mock()
        self.alarm_manager = AlarmManager(self)
        self.virtual_instruments = set()
        self.request_updates = set()
        self._data = {"PSU": self._instrument()}

    @staticmethod
    def _instrument():
        def parameter():
            return {
                "read_value": None,
                "set_value": None,
                "post_read_hooks": [],
                "pre_set_hooks": [],
                "widgets": [],
            }

        return {
            "__capabilities__": {
                "read_parameters": ["V_READ", "V_SET", "ONLINE"],
                "set_parameters": ["V_SET"],
                "commands": ["ON"],
            },
            "V_READ": parameter(),
            "V_SET": parameter(),
            "ONLINE": parameter(),
            "ON": {"pre_call_hooks": [], "widgets": []},
            "IGNORE": False,
        }

    def answer(self, status=Status.DONE, message=""):
        """Answer everything that was sent, like the instruments would."""
        for number in list(self._requests):
            self._handle_answer(number, status, message)

    def set_one(self, parameter="V_SET", value="1", instrument="PSU", **answer):
        update = {"instrument": instrument, "parameter": parameter, "value": value}
        result = self._handle_set_parameters([update])["data"][0]
        self.answer(**answer)
        return result
