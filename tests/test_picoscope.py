"""Picoscope driver with a simulated device."""

import pytest

pytest.importorskip("picoscope")

from hardware_control.base.result import Status
from hardware_control.base.zmq_helper import run_request
from hardware_control.instruments import Picoscope


class FakeScope:
    error = None

    def _call(self, **kwargs):
        if self.error:
            raise OSError(self.error)
        self.last = kwargs

    setSimpleTrigger = setChannel = _call


def test_a_refused_value_is_reported_and_not_kept():
    scope = Picoscope("scope", "2000a", [0])
    scope.ps = FakeScope()
    scope._online = True

    def set_value(name, value):
        return run_request(scope, scope.set_value, name, value)

    volts = next(n for n in scope.set_commands if "VOLTS_DIV" in n)
    allowed = scope.descriptions[volts].choices
    before = dict(scope.channel_params[0])
    scope.ps.error = "not possible"
    assert set_value(volts, allowed[-1] if allowed else 5)[0] is Status.FAILED
    assert set_value("TRIGGER_LEVEL", 0.001)[0] is Status.FAILED
    assert scope.channel_params[0] == before
    assert scope.trigger_params["trigger_level"] == 1.0
    scope.ps.error = None
    assert set_value("TRIGGER_LEVEL", 1000)[0] is Status.REJECTED
    assert set_value("TRIGGER_LEVEL", 0.001)[0] is Status.DONE
    assert scope.trigger_params["trigger_level"] == 0.001


def test_a_scope_without_its_library_is_deleted_quietly():
    """The picoscope package sets ``handle`` only after it loaded its library."""
    import gc
    import sys

    from picoscope.picobase import _PicoscopeBase

    from hardware_control.instruments.picotech.Picoscope import open_scope

    class NoLibrary(_PicoscopeBase):
        def __init__(self):
            raise OSError("library not found")

    messages = []
    old_hook = sys.unraisablehook
    sys.unraisablehook = messages.append
    try:
        with pytest.raises(OSError):
            open_scope(NoLibrary)
        gc.collect()
    finally:
        sys.unraisablehook = old_hook
    assert messages == []


def test_a_time_base_that_the_scope_refuses_is_not_kept():
    class Refusing:
        def setSamplingInterval(self, interval, timebase):
            raise RuntimeError("refused")

    scope = Picoscope("scope", "2000a", [0])
    scope.ps = Refusing()
    before = scope.timebase
    with pytest.raises(RuntimeError):
        scope._set_timebase(1e-3)
    assert scope.timebase == before
