"""Small widgets for the status bar of a program.

Add them with :meth:`.HCMainWindow.add_to_status_bar`::

    window.add_to_status_bar(AlarmButton(app))
    window.add_to_status_bar(InstrumentsButton(app))
    window.add_to_status_bar(StatusValue(app, "gauge", "PRESSURE"))
"""

import logging
from pathlib import Path
import time

from PyQt6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from ...base.health import HealthMonitor
from ...base.status_button import StatusButton, StatusPopup, make_table
from .hc_widgets import HCLabel
from .health import STATE_HELP, HealthWidget
from .widget_state import format_value

__all__ = [
    "AlarmButton",
    "HealthButton",
    "InstrumentsButton",
    "SavingButton",
    "ScanButton",
    "StatusButton",
    "StatusPopup",
    "StatusValue",
]

logger = logging.getLogger(__name__)


def format_age(seconds: float) -> str:
    """Return a text for how long ago something was.

    >>> format_age(200)
    '3 min ago'
    """
    if seconds < 120:
        return f"{max(0, seconds):.0f} s ago"
    if seconds < 7200:
        return f"{seconds / 60:.0f} min ago"
    if seconds < 172800:
        return f"{seconds / 3600:.0f} h ago"
    return f"{seconds / 86400:.0f} days ago"


class AlarmButton(StatusButton):
    """Shows if there are alarms. A click opens a list where they can be cleared.

    This is the same as in the :class:`~.alarm_widgets.AlarmPanel`: an alarm that is
    cleared goes off again if its condition is still met.
    """

    def __init__(self, app, parent=None) -> None:
        super().__init__(parent=parent)
        self.app = app
        self.manager = app.alarm_manager
        for signal in (
            self.manager.alarms_changed,
            self.manager.alarm_triggered,
            self.manager.alarm_cleared,
        ):
            signal.connect(self.refresh)
        self.refresh()

    def active(self) -> list:
        """Return the alarms that went off and are not cleared."""
        return [alarm for alarm in self.manager.alarms if alarm.latched]

    def refresh(self, *_) -> None:
        """Called for every change of an alarm."""
        active = self.active()
        if active:
            text = "1 alarm" if len(active) == 1 else f"{len(active)} alarms"
            names = "\n".join(self.manager.get_name(alarm) for alarm in active)
            self.set_state("error", text, names)
        elif self.manager.alarms:
            self.set_state("ok", "Alarms OK", "No alarm went off")
        else:
            self.set_state("off", "No alarms", "No alarms are defined")
        self.update_popup()

    def _value_text(self, alarm) -> str:
        if alarm.no_data:
            return "no data"
        value = self.manager.get_value(alarm)
        if value is None:
            return "–"
        unit = self.app.get_unit(alarm.instrument, alarm.parameter)
        return format_value(value, unit)

    def _since_text(self, alarm) -> str:
        if alarm.triggered_at is None:
            return ""
        now = time.localtime()
        since = time.localtime(alarm.triggered_at)
        same_day = now[:3] == since[:3]
        return time.strftime(
            "since %H:%M:%S" if same_day else "since %Y-%m-%d %H:%M", since
        )

    def make_content(self) -> QWidget | None:
        """Return the list of active alarms with a button to clear each one."""
        active = self.active()
        if not active:
            return super().make_content()
        rows = []
        for alarm in active:
            button = QPushButton("Clear")
            button.clicked.connect(lambda _, alarm=alarm: self.manager.clear(alarm))
            rows.append(
                (
                    "error" if alarm.is_met else "off",
                    self.manager.get_name(alarm),
                    self._value_text(alarm),
                    alarm.condition,
                    self._since_text(alarm),
                    button,
                )
            )
        content = make_table(rows)
        if len(active) == 1:
            return content
        both = QWidget()
        layout = QVBoxLayout(both)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(content)
        clear_all = QPushButton("Clear all")
        clear_all.clicked.connect(self.clear_all)
        layout.addWidget(clear_all)
        return both

    def clear_all(self) -> None:
        """Clear all alarms that went off."""
        for alarm in self.active():
            self.manager.clear(alarm)


class InstrumentsButton(StatusButton):
    """Shows how many instruments are online. A click opens the list."""

    def __init__(self, app, interval: float = 1, parent=None) -> None:
        super().__init__(interval=interval, parent=parent)
        self.app = app

    def instruments(self) -> dict[str, bool]:
        """Return for each instrument if it is online.

        Virtual ones and the ones with the parameter "IGNORE" are left out.
        """
        return {
            name: self.app.is_online(name)
            for name in self.app.list_instruments()
            if name not in self.app.virtual_instruments
            and not self.app.get_instrument_parameter(name, "IGNORE")
        }

    def refresh(self) -> None:
        """Called every second."""
        instruments = self.instruments()
        offline = [name for name, online in instruments.items() if not online]
        if not instruments:
            self.set_state("off", "No instruments")
        else:
            count = len(instruments)
            self.set_state(
                "error" if offline else "ok",
                f"{count - len(offline)}/{count} online",
                f"Offline: {', '.join(offline)}" if offline else "",
            )
        self.update_popup()

    def make_content(self) -> QWidget | None:
        """Return the list of instruments."""
        now = time.monotonic()
        rows = []
        for name, online in self.instruments().items():
            last = self.app.last_messages.get(name)
            age = "never connected" if last is None else ""
            if last is not None and not online:
                age = f"last message {format_age(now - last)}"
            rows.append(
                ("ok" if online else "error", name, "online" if online else "offline")
                + (age,)
            )
        return make_table(rows) if rows else None


class SavingButton(StatusButton):
    """Shows if the datasets are saved to files. A click opens the list of files."""

    def __init__(self, app, interval: float = 1, parent=None) -> None:
        super().__init__(interval=interval, parent=parent)
        self.app = app

    def refresh(self) -> None:
        """Called every second."""
        saved, errors = 0, []
        for dataset in self.app.data_sets.values():
            targets = dataset.targets
            saved += bool(targets)
            errors += [f"{dataset.name}: {t.error}" for t in targets if t.error]
        if errors:
            self.set_state("error", "Saving failed", "\n".join(errors))
        elif not self.app.data_sets:
            self.set_state("off", "No data")
        elif saved < len(self.app.data_sets):
            self.set_state(
                "warning",
                f"Saving {saved} of {len(self.app.data_sets)}",
                "Some datasets have no history and no autosave",
            )
        else:
            self.set_state("ok", "Saving")
        self.update_popup()

    def make_content(self) -> QWidget | None:
        """Return the list of datasets and files."""
        rows = []
        for dataset in self.app.data_sets.values():
            if not dataset.targets:
                rows.append(("off", dataset.name, "not saved", ""))
            for target in dataset.targets:
                if target.error:
                    state, text = "error", target.error
                elif target.last_write is None:
                    state, text = "ok", "nothing written yet"
                else:
                    age = format_age(time.monotonic() - target.last_write)
                    state, text = "ok", f"written {age}"
                file = str(target.current_file or target.path)
                file = file.replace(str(Path.home()), "~", 1)
                rows.append((state, dataset.name, file, text))
        return make_table(rows) if rows else None


class ScanButton(StatusButton):
    """Shows the progress of a scan. A click shows more, and can stop it.

    Parameters
    ----------
    scan
        The :class:`~.scan_widget.ScanWidget`
    """

    def __init__(self, scan, interval: float = 1, parent=None) -> None:
        super().__init__(interval=interval, parent=parent)
        self.scan = scan

    def refresh(self) -> None:
        """Called every second."""
        scan = self.scan
        if scan.scanning:
            self.set_state(
                "ok",
                f"Scan {scan.scan_progress} %",
                f"{scan.scan_instrument}:{scan.scan_parameter}, "
                f"{scan.count} of {scan.number_of_values} values",
            )
        else:
            self.set_state("off", "No scan")
            self.popup.close()

    def make_content(self) -> QWidget | None:
        """Return the state of the scan with a button to stop it."""
        if not self.scan.scanning:
            return None
        button = QPushButton("Stop scan")
        button.clicked.connect(self.stop)
        return make_table([("ok", self.details, button)])

    def stop(self) -> None:
        """Stop the scan."""
        if self.scan.scanning:
            self.scan.button_stop_scan()
        self.refresh()


class HealthButton(StatusButton):
    """Shows if the program is slow, or if an instrument does not respond.

    A click opens the :class:`~.health.HealthWidget`.

    Parameters
    ----------
    app
        The main app
    slow
        Warn if the program did not react for this many seconds, e.g. since a function
        took long
    """

    # how long to warn
    REMEMBER = 30

    def __init__(self, app, slow: float = 0.5, parent=None) -> None:
        super().__init__(interval=1, parent=parent)
        self.app = app
        self.slow = slow
        self.monitor = HealthMonitor(app)
        self._last = None
        self._delays: list[tuple[float, float]] = []

    def refresh(self) -> None:
        """Called every second. If this is too late, the program was busy."""
        now = time.monotonic()
        if self._last is not None:
            delay = now - self._last - self.timer.interval() / 1000
            if delay > self.slow:
                self._delays.append((now, delay))
        self._last = now
        self._delays = [d for d in self._delays if now - d[0] < self.REMEMBER]

        problems = [
            (instrument.name, instrument.state)
            for instrument in self.monitor.collect()[1]
            # an instrument that is offline is not a problem of the program
            if instrument.state in ("not responding", "stopped")
        ]
        lines = [f"{name}: {STATE_HELP[state]}" for name, state in problems]
        if self._delays:
            longest = max(delay for _, delay in self._delays)
            lines.append(
                f"The program did not react for {longest:.1f} s. Functions that take "
                "long, e.g. in a hook, stop it."
            )
        if problems:
            name, state = problems[0]
            text = f"{name} {state}" if len(problems) == 1 else "Health: problems"
            self.set_state(
                "error" if "stopped" in dict(problems).values() else "warning",
                text,
                "\n".join(lines),
            )
        elif self._delays:
            self.set_state("warning", "Slow", "\n".join(lines))
        else:
            self.set_state("ok", "Health OK")

    def make_content(self) -> QWidget:
        """Return the widget with all numbers."""
        widget = HealthWidget(self.app)
        widget.setMinimumSize(560, 220)
        return widget


class StatusValue(HCLabel):
    """One value with its name and unit, e.g. "Pressure: 2.1 µTorr".

    The parameters are the same as for :class:`~.hc_widgets.HCLabel`.
    """

    def __init__(self, app, instrument: str, parameter: str, label=None, **kwargs):
        super().__init__(app, instrument, parameter, label, min_width=0, **kwargs)
        self.setContentsMargins(4, 0, 4, 0)
        self._value_text = "–"
        self._show_text(self._value_text)

    def _show_text(self, text: str) -> None:
        self._value_text = text
        super()._show_text(f"{self.name}{text}")

    def update_name(self) -> None:
        super().update_name()
        # this is also called before there is anything to show
        if hasattr(self, "_value_text"):
            self._show_text(self._value_text)

    def _infer_access_pattern(self) -> str:
        return "read"
