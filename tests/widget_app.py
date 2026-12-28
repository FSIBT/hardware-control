"""The functions of an App that every HC widget uses, for simple Apps in tests."""

from collections import defaultdict
from types import SimpleNamespace

from hardware_control.base.parameter import Parameter
from hardware_control.base.result import Result, Status


class WidgetApp:
    """An App with online instruments that have no descriptions and no alarms."""

    alarm_manager = SimpleNamespace(get_active=lambda *_: [])

    def is_parameter(self, instrument, parameter):
        return True

    def is_available(self, instrument):
        return True

    def has_hooks(self, instrument, parameter):
        return False

    def parameters_known(self, instrument):
        return True

    def get_name(self, instrument, parameter):
        return parameter

    def get_unit(self, instrument, parameter):
        return ""

    def get_limits(self, instrument, parameter):
        return None, None

    def get_parameter_description(self, instrument, parameter):
        return Parameter()


class RecordingApp(WidgetApp):
    """Records what is sent; ``show`` gives a parameter a value and updates."""

    def __init__(self, instruments=("psu",)):
        self.instruments = list(instruments)
        self.read = {}
        self.sent = []
        self.widgets = defaultdict(list)

    def get_instrument_parameters_and_commands(self, instrument):
        return list(self.read) + ["ONLINE"], list(self.read), []

    def add_widget(self, instrument, parameter, widget):
        if widget not in self.widgets[parameter]:
            self.widgets[parameter].append(widget)

    def add_hook(self, *args, **kwargs):
        pass

    def add_auto_update_instrument_parameter(self, *args):
        pass

    def add_skip_update_instrument_parameter(self, *args):
        pass

    def get_instrument_parameter(self, instrument, parameter, return_set_value=False):
        return self.read.get(parameter)

    def set_instrument_parameter(
        self, instrument, parameter, value, on_result=lambda _: None
    ):
        self.sent.append((parameter, value))
        on_result(Result(instrument, parameter, value, Status.DONE))

    def show(self, parameter, value):
        self.read[parameter] = value
        for widget in self.widgets[parameter]:
            widget.hc_update()
