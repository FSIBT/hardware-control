"""Restore the settings of the instruments after a crash of the program."""

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from functools import partial
import json
import logging
import math
from pathlib import Path
import re
import shutil
import time
from typing import TYPE_CHECKING, Any

from platformdirs import user_state_dir
from PyQt6.QtCore import QLockFile, QTimer

from .config import restore_config, save_restore_mode, write_file
from .hooks import keeps_unit
from .parameter import to_json
from .result import Result, Status

if TYPE_CHECKING:
    from .App import App

logger = logging.getLogger(__name__)

FORMAT = 1
# older files that are kept, one for each start of the program
OLD_FILES = 5
# milliseconds until new settings are written, together with others
WRITE_DELAY = 1000
# milliseconds between two notes in the file that the program still runs
ALIVE_INTERVAL = 60_000
# milliseconds to wait for the present values of an instrument
READ_TIMEOUT = 5000

# parameters that turn something on or off, e.g. CH1_ENABLE. They are never restored.
OUTPUT_SWITCH = re.compile(r"(^|_)(ENABLE|ACTIVE|RUN|ON|ON_OFF)$")
# limits are set before the values that they limit
LIMIT = re.compile(r"(^|_)(MAX|MIN|PROT|LIMIT)$")


class RestoreMode(StrEnum):
    """What to do with the settings after a crash."""

    OFF = "off"
    """Don't save any settings."""
    ASK = "ask"
    """Show the settings and ask."""
    ALWAYS = "always"
    """Restore them without asking, unless they are too old."""


@dataclass
class Setting:
    """A value that was sent to an instrument.

    Parameters
    ----------
    given
        The value before the pre-set hooks, as the user entered it
    value
        The value that was sent
    hooks
        False if the hooks were skipped
    """

    given: Any
    value: Any
    hooks: bool = True


Settings = dict[str, Setting]


@dataclass
class Job:
    """An instrument that is being restored."""

    # parameters that we wait for, to know which ones are different
    waiting: set[str] = field(default_factory=set)
    read: set[str] = field(default_factory=set)
    started: bool = False
    unanswered: int = 0
    failed: set[str] = field(default_factory=set)


def is_same(value: Any, setting: Any) -> bool:
    """Return True if an instrument already has a setting."""
    if isinstance(value, bool) or isinstance(setting, bool):
        return value is setting
    if isinstance(value, int | float) and isinstance(setting, int | float):
        return math.isclose(value, setting, rel_tol=1e-6)
    return type(value) is type(setting) and value == setting


class SettingsRestore:
    """Save what was set, and set it again if the program did not end normally.

    Only values that a driver sent to its instrument are saved. The App creates this
    object as ``app.settings_restore``.

    Parameters
    ----------
    app
        The App with the instruments
    program
        The name of the program, for its configuration file and its saved settings
    """

    def __init__(self, app: "App", program: str) -> None:
        self.app = app
        self.program = program
        config = restore_config(program)
        self.mode = RestoreMode(config.get("mode", RestoreMode.OFF))
        self.max_age = 3600 * config.get("max_age_hours", 24)
        self.directory = (
            Path(user_state_dir("hardware-control", "lbnl")) / "settings" / program
        )
        # by instrument: what was set since the start, and what is still to restore
        self.current: dict[str, Settings] = {}
        self.pending: dict[str, Settings] = {}
        # when the settings to restore were still in use
        self.alive: dict[str, float] = {}
        # instruments where the user, or the mode, decided to restore the settings
        self.accepted: set[str] = set()
        self.dialog = None
        self._jobs: dict[str, Job] = {}
        # instruments where some values failed, to set them when it is online again
        self._failed: set[str] = set()
        self._lock: QLockFile | None = None
        self._closed = False

        self._write_timer = QTimer(app)
        self._write_timer.setSingleShot(True)
        self._write_timer.setInterval(WRITE_DELAY)
        self._write_timer.timeout.connect(self._write_later)
        self._alive_timer = QTimer(app)
        self._alive_timer.setInterval(ALIVE_INTERVAL)
        self._alive_timer.timeout.connect(self._write_later)

        if self.mode is RestoreMode.OFF:
            self._delete()
        elif self._open():
            self._load()
            if self.pending and self.mode is RestoreMode.ASK:
                # when the program has its instruments and windows
                QTimer.singleShot(0, self.show_dialog)

    @property
    def filename(self) -> Path:
        """The file with the settings."""
        return self.directory / "settings.json"

    @property
    def is_saving(self) -> bool:
        """True if settings are saved."""
        return self._lock is not None

    def set_mode(self, mode: RestoreMode | str) -> None:
        """Change the mode, also for the next start. Off deletes the saved settings.

        Raises
        ------
        ConfigError
            If the configuration file cannot be changed. The mode is then the old one.
        """
        mode = RestoreMode(mode)
        save_restore_mode(self.program, mode)
        self.mode = mode
        logger.info(f"Restore the settings after a crash: {mode}")
        if mode is not RestoreMode.OFF:
            if not self.is_saving and self._open():
                self._write_later()
            return
        self.pending.clear()
        self.accepted.clear()
        self._failed.clear()
        self._jobs.clear()
        self._close_dialog()
        self._delete()

    # Files

    def _open(self) -> bool:
        """Lock the directory and return True if settings can be saved."""
        if self.app.dummy:  # nothing is set
            return False
        if not self._get_lock():
            logger.warning(
                f"The settings are not saved, since another program '{self.program}' "
                f"is running, or {self.directory} cannot be written"
            )
            return False
        self._alive_timer.start()
        return True

    def _get_lock(self) -> bool:
        if self._lock is not None:
            return True
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        lock = QLockFile(str(self.directory / "lock"))
        # only the end of the other program makes a lock invalid, not its age
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            return False
        self._lock = lock
        return True

    def _delete(self) -> None:
        """Delete all saved settings, unless another program uses them."""
        self._write_timer.stop()
        self._alive_timer.stop()
        if not self.directory.is_dir() or not self._get_lock():
            return
        self.app.writer.wait()
        try:
            for path in self.directory.glob("settings*.json*"):
                path.unlink()
            self._unlock()
            self.directory.rmdir()
        except OSError as e:
            logger.warning(f"Cannot delete the settings in {self.directory}: {e}")
            self._unlock()

    def _unlock(self) -> None:
        if self._lock is not None:
            self._lock.unlock()
            self._lock = None

    def _load(self) -> None:
        """Read the settings of the last run, if it did not end normally."""
        try:
            data = json.loads(self.filename.read_text(encoding="utf-8"))
            if data["format"] != FORMAT:
                raise ValueError(f"unknown format {data['format']}")
            for name, entry in {} if data["closed"] else data["instruments"].items():
                settings = {p: Setting(**s) for p, s in entry["settings"].items()}
                if settings:
                    self.alive[name] = float(entry["alive"])
                    self.pending[name] = settings
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            logger.error(f"Cannot restore the settings in {self.filename}: {e!r}")
            self.pending.clear()
        self._keep_old_file()
        if self.pending:
            logger.warning(
                "The program did not end normally the last time. There are settings "
                f"to restore for {', '.join(self.pending)}"
            )

    def _keep_old_file(self) -> None:
        def old(number: int) -> Path:
            return self.directory / f"settings.{number}.json"

        try:
            for number in range(OLD_FILES - 1, 0, -1):
                if old(number).exists():
                    old(number).replace(old(number + 1))
            shutil.copy2(self.filename, old(1))
        except OSError as e:
            logger.warning(f"Cannot keep the old settings: {e}")

    def _as_text(self, closed: bool = False) -> str:
        now = time.time()
        instruments = {}
        for name in {**self.pending, **self.current}:
            # What is not restored yet stays, in case the program crashes again
            settings = {**self.current.get(name, {}), **self.pending.get(name, {})}
            instruments[name] = {
                "alive": self.alive[name] if name in self.pending else now,
                "settings": {p: asdict(s) for p, s in settings.items()},
            }
        data = {"format": FORMAT, "closed": closed, "instruments": instruments}
        return json.dumps(data, default=to_json, indent=1)

    def _write_later(self) -> None:
        """Write the settings in another thread."""
        if self.is_saving and not self._closed:
            self.app.writer.run(partial(self._write, self._as_text()))

    def _write(self, text: str) -> None:
        try:
            write_file(self.filename, text)
        except OSError as e:
            logger.error(f"Cannot save the settings to {self.filename}: {e}")

    def close(self) -> None:
        """Note that the program ended normally, so that nothing is restored."""
        if self._closed:
            return
        self._closed = True
        self._write_timer.stop()
        self._alive_timer.stop()
        self._close_dialog()
        if self.is_saving:
            self.app.writer.wait()
            self._write(self._as_text(closed=True))
            self._unlock()

    # What the App reports

    def record(self, instrument: str, parameter: str, setting: Setting) -> None:
        """Keep a value that was sent to the instrument."""
        settings = self.current.setdefault(instrument, {})
        # the last one at the end, to restore them in the same order
        settings.pop(parameter, None)
        settings[parameter] = setting
        if instrument in self._failed:  # newer than what we still want to restore
            self.pending.get(instrument, {}).pop(parameter, None)
        if self.is_saving and not self._write_timer.isActive():
            self._write_timer.start()

    def instrument_online(self, instrument: str) -> None:
        """Restore the settings of an instrument that came online."""
        if instrument not in self.pending:
            return
        if instrument not in self.accepted and self.mode is RestoreMode.ALWAYS:
            # a clock that is wrong gives a negative age
            if 0 <= time.time() - self.alive[instrument] <= self.max_age:
                self.accepted.add(instrument)
            else:
                logger.warning(f"The settings of '{instrument}' are old, asking first")
                self.show_dialog()
        if instrument in self.accepted:
            self._start(instrument)
            return
        for parameter in self.pending[instrument]:  # to show them
            self._ask_for_value(instrument, parameter)

    def value_read(self, instrument: str, parameter: str) -> None:
        """Note that the present value of a parameter is known."""
        job = self._jobs.get(instrument)
        if job is None or parameter not in job.waiting:
            return
        job.waiting.discard(parameter)
        job.read.add(parameter)
        if not job.waiting:
            self._apply(instrument, job)

    # The user

    def undecided(self) -> dict[str, Settings]:
        """Return the settings from before the crash that nobody decided about."""
        return {n: s for n, s in self.pending.items() if n not in self.accepted}

    def can_restore(self, instrument: str, parameter: str) -> bool | None:
        """Return if a parameter can be restored, None if we don't know it yet."""
        app = self.app
        if OUTPUT_SWITCH.search(parameter):
            return False
        if instrument not in app._data or not app.parameters_known(instrument):
            return None
        _, sets, _ = app.get_instrument_parameters_and_commands(instrument)
        return (
            parameter in sets
            and app.get_parameter_description(instrument, parameter).restore
        )

    def show_dialog(self) -> None:
        """Show the settings from before the crash and ask, without blocking."""
        from .restore_gui import RestoreDialog

        if self._closed or not self.undecided():
            return
        if self.dialog is None:
            self.dialog = RestoreDialog(self, getattr(self.app, "main_window", None))
        self.dialog.refresh()
        self.dialog.show()
        self.dialog.raise_()

    def _close_dialog(self) -> None:
        if self.dialog is not None:
            self.dialog.hide()
            self.dialog.deleteLater()
            self.dialog = None

    def accept(self, not_wanted: set[tuple[str, str]] = frozenset()) -> None:
        """Restore the settings, now or when the instrument is online.

        Parameters
        ----------
        not_wanted
            Pairs of instrument and parameter to leave out
        """
        for name, settings in self.undecided().items():
            for parameter in list(settings):
                if (name, parameter) in not_wanted:
                    del settings[parameter]
            self.accepted.add(name)
            if self.app.is_available(name):
                self._start(name)
        self._close_dialog()
        self._write_later()

    def decline(self) -> None:
        """Forget the settings from before the crash."""
        for name in self.undecided():
            del self.pending[name]
        logger.info("The settings from before the crash are not restored")
        self._close_dialog()
        self._write_later()

    # Restore an instrument

    def _is_readable(self, instrument: str, parameter: str) -> bool:
        reads, _, _ = self.app.get_instrument_parameters_and_commands(instrument)
        return parameter in reads

    def _ask_for_value(self, instrument: str, parameter: str) -> None:
        if self._is_readable(instrument, parameter):
            self.app.update_instrument_parameter(instrument, parameter)

    def _start(self, instrument: str) -> None:
        """Ask for the present values, to set only the ones that are different."""
        if instrument in self._jobs:
            return
        job = self._jobs[instrument] = Job()
        # A value that is set right now, e.g. by a function for on_online, can arrive
        # after we have read the old one: these are always set
        changing = set(self.current.get(instrument, {})) | {
            request.result.name
            for request in self.app._requests.values()
            if request.result.instrument == instrument
        }
        for parameter in self.pending[instrument]:
            if (
                self.can_restore(instrument, parameter)
                and parameter not in changing
                and self._is_readable(instrument, parameter)
            ):
                job.waiting.add(parameter)
        for parameter in list(job.waiting):
            self.app.update_instrument_parameter(instrument, parameter)
        if job.waiting:
            QTimer.singleShot(READ_TIMEOUT, lambda: self._apply(instrument, job))
        else:
            self._apply(instrument, job)

    def _apply(self, instrument: str, job: Job) -> None:
        """Set all values that are different, limits first."""
        if self._closed or job.started or self._jobs.get(instrument) is not job:
            return
        job.started = True
        settings = self.pending[instrument]
        to_set = []
        for parameter in sorted(settings, key=lambda p: not LIMIT.search(p)):
            if not self.can_restore(instrument, parameter):
                logger.warning(
                    f"'{instrument}-{parameter}' was {settings[parameter].given} "
                    "before the crash, this is not restored"
                )
                continue
            present = self.app._data[instrument][parameter]["read_value"]
            if parameter not in job.read or not is_same(
                present, settings[parameter].given
            ):
                to_set.append(parameter)

        job.unanswered = len(to_set) + 1
        for parameter in to_set:
            self._set(instrument, parameter, settings[parameter], job)
        self._answered(instrument, job)

    def _set(self, instrument: str, parameter: str, setting: Setting, job: Job) -> None:
        hooks = self.app._data[instrument][parameter]["pre_set_hooks"]
        # With hooks, so that limits and ramps are used. If the value was sent without
        # them, it has the unit of the driver, and a hook must not change it.
        use_hooks = setting.hooks or all(
            keeps_unit(hook) or getattr(hook, "defers_set", False) for hook in hooks
        )
        value = setting.given if use_hooks else setting.value
        logger.info(f"Restoring '{instrument}-{parameter}': {value}")

        def on_result(result: Result) -> None:
            if result.is_problem:
                logger.error(f"Cannot restore {result.text}")
            if result.status in (Status.FAILED, Status.NO_ANSWER):
                job.failed.add(parameter)
            self._answered(instrument, job)

        try:
            self.app.set_instrument_parameter(
                instrument,
                parameter,
                value,
                skip_hooks=not use_hooks,
                on_result=on_result,
            )
        except Exception:  # in a hook of the user: still set the others
            logger.exception(f"Cannot restore '{instrument}-{parameter}'")
            self._answered(instrument, job)

    def _answered(self, instrument: str, job: Job) -> None:
        """Finish when there is a result for everything."""
        job.unanswered -= 1
        if job.unanswered or self._jobs.get(instrument) is not job:
            return
        del self._jobs[instrument]
        old = self.pending.pop(instrument, {})
        # What was set since the start is newer
        self.current[instrument] = {
            **{p: s for p, s in old.items() if p not in job.failed},
            **self.current.get(instrument, {}),
        }
        if job.failed:
            # e.g. offline again: once more when it is back
            self.pending[instrument] = {p: old[p] for p in old if p in job.failed}
            self._failed.add(instrument)
        else:
            self._failed.discard(instrument)
            logger.info(f"The settings of '{instrument}' are restored")
        self._write_later()
