"""Tests for alarms that trigger since there is no data."""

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
