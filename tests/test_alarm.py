"""Tests for alarms that trigger since there is no data."""

from pathlib import Path
import sys

import pytest

from hardware_control.base import alarm as alarm_module
from hardware_control.base.alarm import Alarm
from hardware_control.base.alarm_manager import AlarmManager


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(alarm_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(alarm_module.time, "time", lambda: now[0])
    return now


@pytest.fixture
def manager(clock):
    manager = AlarmManager(app=None)
    manager.fired = []
    return manager


def add(manager, **kwargs):
    alarm = Alarm("psu", "V", "HV", ">", 10, action=manager.fired.append, **kwargs)
    manager.add_alarm(alarm)
    return alarm


def test_off_by_default(manager, clock):
    add(manager)
    clock[0] += 1e6
    manager.check_no_data()
    assert manager.fired == []


def test_triggers_once_without_data(manager, clock, caplog):
    alarm = add(manager, no_data_after=30)
    clock[0] += 29
    manager.process_update("psu", "V", "1")
    clock[0] += 29
    manager.check_no_data()
    assert manager.fired == []
    clock[0] += 1
    manager.check_no_data()
    manager.check_no_data()
    assert manager.fired == [alarm]
    assert alarm.latched and alarm.no_data
    assert "no data" in caplog.text

    # clearing the alarm starts again
    manager.clear(alarm)
    manager.check_no_data()
    assert manager.fired == [alarm] and not alarm.no_data
    clock[0] += 30
    manager.check_no_data()
    assert manager.fired == [alarm, alarm]


@pytest.mark.parametrize("value", ["nan", "None", None, "error"])
def test_values_that_are_no_numbers_are_no_data(manager, clock, value):
    add(manager, no_data_after=30)
    clock[0] += 20
    manager.process_update("psu", "V", value)
    clock[0] += 10
    manager.check_no_data()
    assert len(manager.fired) == 1


def test_value_alarm_still_works(manager, clock):
    alarm = add(manager, no_data_after=30)
    manager.process_update("psu", "V", "11")
    assert manager.fired == [alarm] and not alarm.no_data
    clock[0] += 100
    manager.check_no_data()  # already active
    assert manager.fired == [alarm]


class FakeApp:
    """Only has the last values."""

    def __init__(self):
        self._data = {"psu": {}}
        self.read, self.set = {}, {}

    def is_parameter(self, instrument, parameter):
        return parameter in ("V", "V_SET")

    def get_name(self, instrument, parameter, default):
        return default

    def get_instrument_parameter(self, instrument, parameter, return_set_value=False):
        return (self.set if return_set_value else self.read).get(parameter)


@pytest.fixture
def deviation(manager):
    manager.app = FakeApp()
    alarm = Alarm(
        "psu",
        "V",
        compare_to="V_SET",
        threshold=0.5,
        duration=10,
        no_data_after=60,
        action=manager.fired.append,
    )
    manager.add_alarm(alarm)
    return alarm


def new_value(manager, parameter, value):
    manager.app.read[parameter] = value
    manager.process_update("psu", parameter, value)


def test_readback_that_does_not_follow_the_setpoint(manager, clock, deviation):
    new_value(manager, "V", 1.0)  # the setpoint is not known yet
    new_value(manager, "V_SET", 1.2)
    clock[0] += 20
    new_value(manager, "V", 1.3)
    assert manager.fired == []

    new_value(manager, "V_SET", 5)  # starts to ramp
    clock[0] += 9
    new_value(manager, "V", 3)
    assert manager.fired == []
    clock[0] += 1
    new_value(manager, "V", 3)
    assert manager.fired == [deviation]
    assert deviation.condition == "|psu:V - V_SET| > 0.5"
    assert deviation.times[0] == [clock[0] - 10, None] and deviation.is_met

    # the other direction counts as well
    new_value(manager, "V", 4.8)
    assert not deviation.is_met and deviation.latched
    manager.clear(deviation)
    new_value(manager, "V", 9)
    clock[0] += 10
    new_value(manager, "V", "9")
    assert manager.fired == [deviation, deviation]


def test_setpoint_that_cannot_be_read(manager, clock, deviation):
    manager.app.set["V_SET"] = 5
    new_value(manager, "V", 1)
    clock[0] += 10
    new_value(manager, "V", 1)
    assert manager.fired == [deviation]


def test_new_setpoint_is_not_new_data(manager, clock, deviation):
    new_value(manager, "V", 1)
    for _ in range(6):
        clock[0] += 10
        new_value(manager, "V_SET", 1)
    manager.check_no_data()
    assert manager.fired == [deviation] and deviation.no_data


def test_times_and_clearing(manager, clock):
    alarm = add(manager)
    for value in (11, 12, 5, 13):
        manager.process_update("psu", "V", value)
        clock[0] += 1
    # goes off once, but knows both times
    assert manager.fired == [alarm]
    assert list(alarm.times) == [[1000, 1002], [1003, None]]
    # it goes off again if the condition is still met
    manager.clear(alarm)
    assert alarm.is_met
    manager.process_update("psu", "V", 14)
    assert manager.fired == [alarm, alarm]
    assert list(alarm.times) == [[1000, 1002], [1003, None]]


def test_error_in_an_action_does_not_stop_other_alarms(manager, caplog):
    manager.add_alarm(Alarm("psu", "V", threshold=1, action=lambda alarm: 1 / 0))
    alarm = add(manager)
    manager.process_update("psu", "V", 11)
    assert manager.fired == [alarm]
    assert "Error in the action of alarm 'psu:V'" in caplog.text
    assert "Alarm 'HV': psu:V > 10" in caplog.text


@pytest.mark.parametrize(
    "arguments, message",
    [({"threshold": 1, "comparator": "=>"}, "'=>'"), ({}, "needs a threshold")],
)
def test_wrong_arguments(arguments, message):
    with pytest.raises(ValueError, match=message):
        Alarm("psu", "V", **arguments)


def test_other_names_for_comparators():
    assert Alarm("psu", "V", threshold=1, comparator=">=").evaluate(1)
    assert not Alarm("psu", "V", threshold=1, comparator="<=").evaluate(2)


def test_unknown_parameter_is_logged(manager, caplog):
    manager.app = FakeApp()
    manager.add_alarm(Alarm("other", "x", threshold=1))  # can be added later
    assert caplog.text == ""
    manager.add_alarm(Alarm("psu", "V", threshold=1, compare_to="V_SETT"))
    assert "'V_SETT', which 'psu' does not have" in caplog.text


@pytest.mark.parametrize("kind", [str, Path])
def test_sound_file(manager, monkeypatch, tmp_path, kind):
    file = tmp_path / "siren.wav"
    file.touch()
    played = []
    monkeypatch.setattr(manager, "play_sound", lambda alarm, name: played.append(name))
    manager.add_alarm(Alarm("psu", "V", threshold=1, action=kind(file)))
    manager.process_update("psu", "V", 11)
    assert played == [file]


def test_sound_without_audio_library(manager, monkeypatch, tmp_path, caplog):
    monkeypatch.setitem(sys.modules, "PyQt6.QtMultimedia", None)
    file = tmp_path / "siren.wav"
    file.touch()
    alarm = Alarm("psu", "V", threshold=1, action=file)
    manager.add_alarm(alarm)
    manager.process_update("psu", "V", 11)
    assert alarm.latched
    assert "Cannot play the sound of an alarm" in caplog.text


def test_threshold_as_text():
    alarm = Alarm("PSU", "V", threshold="5")
    assert alarm.evaluate(6)
    with pytest.raises(ValueError):
        Alarm("PSU", "V", threshold="high")
