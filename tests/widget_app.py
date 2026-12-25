"""The functions of an App that every HC widget uses, for simple Apps in tests."""

from types import SimpleNamespace

from hardware_control.base.parameter import Parameter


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
