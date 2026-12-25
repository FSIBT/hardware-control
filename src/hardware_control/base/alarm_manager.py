"""Keeps the list of all alarms, checks them, and plays their sounds."""

from typing import Any
import logging

from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal, QUrl

from .alarm import Alarm

logger = logging.getLogger(__name__)


class AlarmManager(QObject):
    """The alarms of an App, available as ``app.alarm_manager``.

    It checks every new value, and calls the action of an alarm that goes off: a sound
    file is played until the alarm is cleared, and a function is called with the alarm::

        app.alarm_manager.add_alarm(
            hc.Alarm("gauge", "PRESSURE", "vacuum", ">", 1e-5, action="siren.wav")
        )

    A cleared alarm goes off again if its condition is still met. See
    :class:`~hardware_control.gui.widgets.alarm_widgets.AlarmPanel` for a table with all
    alarms, and :class:`~hardware_control.gui.widgets.status_bar.AlarmButton` for a small
    button in the status bar.
    """

    alarm_triggered = pyqtSignal(Alarm)
    """Emitted when an alarm has been triggered."""

    alarm_cleared = pyqtSignal(Alarm)
    """Emitted when an alarm has been cleared."""

    alarms_changed = pyqtSignal()
    """Emitted when an alarm has been added or removed."""

    def __init__(self, app: Any) -> None:
        super().__init__()
        self.app = app
        self.alarms: list[Alarm] = []

        # keep track of players, so that we can stop sound and lean up
        self._active_sounds = {}

    def process_update(self, instrument: str, parameter: str, value: Any) -> None:
        """Function to check if an alarm got triggered.

        This is used in the main app whenever a new value arrives from an instrument.

        Note that there might be multiple alarms for the same
        inst/parameter combination, e.g., a high/low alarm.
        """
        # an action can add or remove alarms
        for a in list(self.alarms):
            is_value = (a.instrument, a.parameter) == (instrument, parameter)
            if a.reference is None:
                triggered = is_value and a.evaluate(value)
            elif is_value or a.reference == (instrument, parameter):
                triggered = a.evaluate(self._difference(a), new_data=is_value)
            else:
                continue
            if triggered:
                self._trigger(a)

    def _difference(self, alarm: Alarm) -> float | None:
        """Return how far the two parameters of an alarm are apart."""
        try:
            value = float(self._last_value(alarm.instrument, alarm.parameter))
            return abs(value - float(self._last_value(*alarm.reference)))
        except (KeyError, TypeError, ValueError):
            return None  # one of the two is not known yet, or is not a number

    def _last_value(self, instrument: str, parameter: str) -> Any:
        """Return the last value, or the last one that was set if it cannot be read."""
        value = self.app.get_instrument_parameter(instrument, parameter)
        if value is None:
            value = self.app.get_instrument_parameter(instrument, parameter, True)
        return value

    def get_value(self, alarm: Alarm) -> Any:
        """Return the value that an alarm compares with its threshold, or None."""
        if alarm.reference is not None:
            return self._difference(alarm)
        return self.app.get_instrument_parameter(alarm.instrument, alarm.parameter)

    def get_name(self, alarm: Alarm) -> str:
        """Return the name of an alarm for people.

        This is its alias, or the name of the parameter from :meth:`.App.set_name`.
        """
        if alarm.alias:
            return alarm.alias
        default = f"{alarm.instrument}:{alarm.parameter}"
        if self.app is None:
            return default
        return self.app.get_name(alarm.instrument, alarm.parameter, default)

    def get_active(self, instrument: str, parameter: str) -> list[Alarm]:
        """Return the alarms of a parameter that went off and are not cleared."""
        return [
            a
            for a in self.alarms
            if a.latched and (a.instrument, a.parameter) == (instrument, parameter)
        ]

    def check_no_data(self) -> None:
        """Trigger alarms that have not received data for too long.

        The main app calls this regularly.
        """
        for a in list(self.alarms):
            if a.evaluate_no_data():
                logger.warning(
                    f"Alarm '{self.get_name(a)}': no data from {a.instrument}:{a.parameter} for {a.no_data_after} s"
                )
                self._trigger(a)

    def add_alarm(self, alarm: Alarm) -> None:
        """Add an alarm. A parameter that does not exist is logged as an error."""
        self._check_parameter(alarm.instrument, alarm.parameter)
        if alarm.reference is not None:
            self._check_parameter(*alarm.reference)
        self.alarms.append(alarm)
        self.alarms_changed.emit()

    def _check_parameter(self, instrument: str, parameter: str) -> None:
        # the instrument can also be added after the alarm
        if instrument in getattr(self.app, "_data", {}):
            if not self.app.is_parameter(instrument, parameter):
                logger.error(
                    f"An alarm uses '{parameter}', which '{instrument}' does not have"
                )

    def remove_alarm(self, alarm: Alarm) -> None:
        try:
            self.alarms.remove(alarm)
        except ValueError:
            logger.debug(f"Alarm {alarm} not in active list - already removed")
        else:
            self.alarms_changed.emit()

    def clear(self, alarm: Alarm) -> None:
        """Clear an alarm.

        If a sounds was played, stop playing and clean up.
        """
        alarm.clear()
        if alarm.alarm_id in self._active_sounds:
            p, a = self._active_sounds[alarm.alarm_id]
            p.stop()
            p.deleteLater()
            a.deleteLater()
            del self._active_sounds[alarm.alarm_id]
        self.alarm_cleared.emit(alarm)

    def _trigger(self, alarm: Alarm) -> None:
        """Call the action on the alarm.

        If the action is a text or a path, it is a sound file that is played.
        """
        if not alarm.no_data:
            logger.warning(f"Alarm '{self.get_name(alarm)}': {alarm.condition}")
        if isinstance(alarm.action, str | Path):
            file = Path(alarm.action)
            if file.exists():
                self.play_sound(alarm, file)
            else:
                logger.error(
                    f"Alarm '{self.get_name(alarm)}': there is no sound file {file}"
                )
        elif callable(alarm.action):
            try:
                alarm.action(alarm)
            except Exception:
                # the other alarms must still work
                logger.exception(
                    f"Error in the action of alarm '{self.get_name(alarm)}'"
                )
        self.alarm_triggered.emit(alarm)

    def play_sound(self, alarm: Alarm, filename: Path) -> None:
        """Play a sound file until the alarm is cleared."""
        # Imported here, since it needs an audio library of the system that small
        # computers may not have. Everything except the sound works without it.
        try:
            from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
        except ImportError as e:
            logger.error(f"Cannot play the sound of an alarm: {e}")
            return
        player = QMediaPlayer(self)
        audio = QAudioOutput(self)
        player.setAudioOutput(audio)
        player.setLoops(QMediaPlayer.Loops.Infinite)

        player.setSource(QUrl.fromLocalFile(str(filename.absolute())))
        audio.setVolume(1.0)

        player.play()

        # save information, so that we can clean up later
        self._active_sounds[alarm.alarm_id] = (player, audio)
