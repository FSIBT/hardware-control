"""Collect values over time, for plots and files."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
import datetime
import logging
import math
from pathlib import Path
import time
from typing import TYPE_CHECKING, Any

import numpy as np

from PyQt6.QtCore import QObject, QTimer

from . import storage
from .config import safe_filename
from .storage import TIME, Column, Info, Table
from .storage.sqlite import Part, read_info
from .storage.target import Target, older_parts, read_older

if TYPE_CHECKING:
    import pandas as pd

logger = logging.getLogger(__name__)

# how often the history is written, in seconds. A crash loses at most this much
HISTORY_INTERVAL = 10
Time = float | datetime.datetime

ALIAS_REMOVED = (
    "a dataset has no names of its own since version 5. Use "
    "app.set_name(instrument, parameter, name), which is used everywhere"
)


def to_seconds(value: Time | None) -> float | None:
    """Return a time in seconds since 1970."""
    if isinstance(value, datetime.datetime):
        return value.timestamp()
    return value


class Dataset(QObject):
    """Collect values from different instrument parameters over time.

    A Dataset object collects the values of each instrument parameter in a given list
    of parameters once per a given time interval in the Dataset's self.data dictionary. For
    each parameter, self.data has a key (of the format 'instrument:parameter')
    which accesses a list with the returned values for the given parameter. self.data
    also has a key ('time:time') with the times at which the values were returned, in
    seconds since 1970.

    self.data only has the latest rows, at most ``max_rows`` (100,000 by default, or about
    a day with a new row every second), and less if they have large arrays. Older ones are in the history of the App, see
    :class:`~hardware_control.base.storage.target.History`. Use :meth:`read` or
    :meth:`to_pandas` to get these too.

    The values are taken from app._data, meaning that they are not taken
    directly from the instrument; a Dataset therefore does not communicate
    with any actual hardware. It is assumed that the user has set up a
    timer that pulls new values from the hardware into the app._data
    dictionary periodically. This setup can create small discrepancies between the actual
    data in the instrument and what is recorded in the Dataset, but in practice this has
    not been an issue for our experiments.

    A single Dataset can be used to group together certain instrument-parameter combinations
    that are useful to log into a file or display in a single plot.

    The Dataset object can automate saving self.data to disc in different
    formats and enables other widgets to easily display the whole dataset or
    certain columns versus time.

    Use :meth:`.App.set_name` to give the parameters names for plots, tables, and files.
    """

    _built_in_save_formats = tuple(storage.FORMAT_NAMES)

    def __init__(self, name: str, app=None) -> None:
        super().__init__()

        self.name = name
        self.app = app

        # The autosave option appends the latest data to the output file
        self.autosave_enabled = False
        self.autosave_interval = 10.0  # in seconds
        self.autosave_format = "SQLITE"
        self.autosave_filename = Path(f"autosave_{self.name}")
        # where the rows are written, and which ones are still missing there
        self._autosave_target: Target | None = None
        self._history_target: Target | None = None
        # all files of the autosave since the start of the program
        self._targets: dict[tuple, Target] = {}
        # files that are no longer used, but the last rows could not be written yet
        self._finishing: list[Target] = []

        # the number of rows to keep in memory
        self.max_rows = 100_000
        # bytes for arrays, e.g. traces, before the oldest rows are removed from memory
        self.max_array_memory = 500_000_000
        self._array_memory = 0
        # The number of the first row in self.data. Rows are counted from the start of the
        # program, and rows before this one are no longer in memory.
        self._first_row = 0
        # the first row, and the time, from which on data belongs to this run
        self._start_row = 0
        self._start_time: float | None = None
        # the latest time of the rows that are no longer in memory
        self._latest_removed = -math.inf
        # the columns of a dataset that was loaded from a file
        self._loaded_columns: dict[str, Column] = {}

        self.instruments = []
        self.update_interval = 10.0  # in seconds

        # Dictionary of datapoints. Each key follows the <instrument>:<parameter>
        # naming scheme. Every value is a list and all lists need to have the
        # same length
        self.data = defaultdict(list)

        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self.autosave)

        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self.update_data)

        self.history_timer = QTimer(self)
        self.history_timer.timeout.connect(self.write_history)

    def __repr__(self) -> str:
        return f"Dataset {self.name} @ {hex(id(self))}"

    def __str__(self) -> str:
        return f"Dataset {self.name}"

    def __len__(self) -> int:
        """Returns the number of rows in self.data."""
        if len(self.data.keys()) == 0:
            return 0

        first_key = list(self.data.keys())[0]

        return len(self.data[first_key])

    @property
    def first_row(self) -> int:
        """The number of the first row in self.data, counted from the start."""
        return self._first_row

    @property
    def start_time(self) -> float | None:
        """The time of the oldest row since the start, or since :meth:`clear`."""
        return self._start_time

    def older_parts(
        self, start: float | None = None, before: bool = True
    ) -> Callable[[], list[Part]] | None:
        """Return a function for the parts of files with rows that are not in memory.

        The function looks at the files and can run in another thread. This is None if
        nothing is saved, or if all rows since the start time are in memory.

        Parameters
        ----------
        start
            In seconds since 1970. By default all rows.
        before
            Also return the rows from before the start of the program
        """
        if start is not None and start > self._latest_removed:
            times = self.data.get(TIME)
            if times and times[0] <= start:
                return None
        targets = [self._history(), *self._targets.values()]
        if (history := getattr(self.app, "history", None)) and history.directory:
            targets.append(self._app_history())
        targets = list(dict.fromkeys(t for t in targets if t is not None))
        if not targets:
            return None
        rows = (0 if before else self._start_row), self._first_row
        return lambda: older_parts(targets, self.name, *rows, before)

    def clear(self) -> None:
        """Delete all data, also the history of the App.

        Files that were saved, or that autosave writes to, are not changed. Autosave
        first writes the rows that are still missing in its file.
        """
        if self._autosave_target is not None:
            self._finish(self._autosave_target)
        self._latest_removed = -math.inf
        self._first_row += len(self)
        self._start_row, self._start_time = self._first_row, None
        self.data = defaultdict(list)
        self._array_memory = 0
        if (target := self._history_target) is not None:

            def delete():
                target.leftover, target.segments = [], []
                for file in target.files(self.name):
                    storage.sqlite.delete_all(file)

            # after what is still being written
            self._run(delete)

    def track_instrument(
        self,
        instrument: str,
        parameter: str | None = None,
        plot_ax: int | None = 1,
        auto_update=True,
        alias: None = None,
    ) -> None:
        """Add a parameter from an instrument to the dataset.

        Parameters
        ----------
        instrument
            The instrument name
        parameter
            The parameter that should be tracked. If None, all read parameters
            in the instrument are tracked.
        plot_ax
            Axis – either 1 or 2 – the parameter(s) should be plotted on.
            Default is 1.
        auto_update
            Add the variable to the list the list of variables in the app_settings
            that gets automatically updated. A reason to set this to `False` would
            be to have this on a different update schedule than the default app one.
        alias
            Not available since version 5, use :meth:`.App.set_name`.
        """
        if alias is not None or isinstance(plot_ax, str):
            raise TypeError(ALIAS_REMOVED)
        if instrument not in self.app._data:
            logger.error(f"{instrument} not found in App.")
            return

        # If a parameter is specified, only track that parameter
        if parameter is not None:
            if not self.app.is_parameter(instrument, parameter):
                logger.error(f"{parameter} not available for {instrument}.")
                return

            self.instruments.append((instrument, parameter, plot_ax))
            if auto_update:
                self.app.add_auto_update_instrument_parameter(instrument, parameter)
        elif not self.app.parameters_known(instrument):
            # a remote instrument that has not connected yet
            self.app.when_parameters_known(
                instrument,
                lambda: self.track_instrument(
                    instrument, plot_ax=plot_ax, auto_update=auto_update
                ),
            )
        else:
            for p in self.app.list_instrument_parameters(instrument):
                # Never track the special "IGNORE" parameter
                if p != "IGNORE":
                    # Only track parameters (not commands)
                    # All parameters have a "read_value" key while commands do not
                    if "read_value" in self.app._data[instrument][p].keys():
                        self.instruments.append((instrument, p, plot_ax))
                        if auto_update:
                            self.app.add_auto_update_instrument_parameter(instrument, p)

    def define_alias(self, original_name: str, alias: str) -> None:
        """Not available since version 5, use :meth:`.App.set_name`."""
        raise TypeError(ALIAS_REMOVED)

    def get_name(self, key: str) -> str:
        """Return the name of a column for people.

        This is the one from :meth:`.App.set_name`, or else ``instrument:parameter``.
        """
        if key == TIME:
            return "Time"
        if key in self._loaded_columns:
            return self._loaded_columns[key].name or key
        if self.app is None:
            return key
        return self.app.get_name(*key.split(":", 1), default=key)

    def last(self, key: str) -> Any:
        """Return the last value of a column, or None if there is none.

        Parameters
        ----------
        key
            "instrument:parameter", or "time:time"
        """
        column = self.data.get(key)
        return column[-1] if column else None

    def columns(self) -> list[Column]:
        """Return the name, unit, and type of all columns."""
        return [self.get_column(key) for key in self.data]

    def get_column(self, key: str) -> Column:
        """Return the name, unit, and type of a column."""
        if key in self._loaded_columns:
            return self._loaded_columns[key]
        if key == TIME:
            return Column(key, "Time", "s", "float")
        unit, value_type = "", None
        if ":" in key and hasattr(self.app, "get_parameter_description"):
            instrument, parameter = key.split(":", 1)
            unit = self.app.get_unit(instrument, parameter)
            description = self.app.get_parameter_description(instrument, parameter)
            value_type = description.as_dict()["type"]
        return Column(key, self.get_name(key), unit, value_type)

    def start_autosave(
        self,
        interval: float | None = None,
        file_format: str = "SQLITE",
        filename: str | Path | None = None,
        new_file: str | None = None,
    ) -> None:
        """Save new rows to a file from now on.

        This also writes the rows that are already in memory. If you call it again with
        the same file, it goes on with the first row that is not in the file.

        An existing file is never replaced: the new rows are added to it. If it belongs
        to something else, or cannot take the columns, "-2" is added to the filename.
        The same happens if a column has another unit than before.

        Parameters
        ----------
        interval
            Time between saving in seconds. By default 10 for SQLite and 120 for others.
        file_format
            SQLITE, CSV, HDF5, PARQUET, JSON, PICKLE, or NPY, see :meth:`save`
        filename
            By default ``autosave_<name of the dataset>``. The ending is added.
        new_file
            "daily" to start a new file every day at midnight, with the date in the name,
            or "never". By default "daily" for Parquet, and "never" for all others.

        Raises
        ------
        ValueError
            If the format is not known
        ImportError
            If the format needs a package that is not installed
        """
        if new_file not in (None, "daily", "never"):
            raise ValueError(f"new_file must be 'daily' or 'never', not '{new_file}'")
        file_format = self._check_format(file_format)
        if interval is None:
            interval = HISTORY_INTERVAL if file_format == "SQLITE" else 120
        if filename is None:
            filename = f"autosave_{safe_filename(self.name)}"
        self.stop_autosave()
        self.autosave_format = file_format
        self.autosave_filename = Path(filename)
        if file_format in storage.FORMATS:
            daily = new_file == "daily" or (
                new_file is None and file_format == "PARQUET"
            )
            self._autosave_target = self._get_target(file_format, daily)
        elif new_file == "daily":
            raise ValueError(f"new_file is not possible for the format {file_format}")
        self.autosave_enabled = True
        self.set_save_interval(interval)
        self.autosave_timer.start()

        logger.debug(
            f"Dataset {self.name} activated autosave."
            f" Interval: {self.autosave_interval} s"
        )

    def _get_target(self, file_format: str, daily: bool) -> Target:
        """Return where to write, and which rows are already there."""
        new = Target(file_format, self.autosave_filename, daily, self._first_row)
        key = (file_format, new.path.resolve(), daily)
        old = self._targets.get(key)
        if old is not None and (
            old.current_file is None or old.leftover or old.current_file.exists()
        ):
            return old
        self._targets[key] = new
        return new

    def stop_autosave(self) -> None:
        """Save the last rows and stop saving."""
        if self._autosave_target is not None:
            self._finish(self._autosave_target)
        elif self.autosave_enabled:
            self.autosave()
        self.autosave_enabled = False
        self.autosave_timer.stop()
        self._autosave_target = None

    def _check_format(self, file_format: str) -> str:
        """Return the name of a format, or raise an error that says what is wrong."""
        name = file_format.upper()
        if name == "TXT":
            logger.warning(
                "The format TXT is no longer available, using CSV (dataset"
                f" '{self.name}')"
            )
        if name in storage.FORMAT_NAMES:
            name = storage.FORMAT_NAMES[name]
            # raises an ImportError if a package is missing
            getattr(storage.FORMATS[name], "require", lambda: None)()
            return name
        for added in getattr(self.app, "additional_save_formats", {}):
            if added.upper() == name:
                return added
        raise ValueError(
            f"Unknown file format '{file_format}', use one of"
            f" {', '.join(storage.FORMATS)}"
        )

    def start_updates(self, interval: float = 10) -> None:
        """Start automaticaly logging data every `interval` seconds."""
        self.update_interval = interval

        self.update_timer.start(int(1_000 * self.update_interval))

        logger.debug(
            f"Dataset {self.name} started update mode."
            f" Interval: {self.update_interval} s"
        )

    def set_save_interval(self, interval: float) -> None:
        """Set the autosave interval in seconds."""
        self.autosave_interval = interval
        self.autosave_timer.setInterval(int(1_000 * self.autosave_interval))

    def set_update_interval(self, interval: float) -> None:
        """Set the update interval (when a new row is added) in seconds."""
        self.update_interval = interval
        self.update_timer.setInterval(int(1_000 * self.update_interval))

    def autosave(self) -> None:
        """Save the new rows to the file of :meth:`start_autosave`."""
        if not self.autosave_enabled:
            return
        logger.debug(f"Dataset {self.name} autosaving to file {self.autosave_filename}")
        if self._autosave_target is not None:
            self._write(self._autosave_target)
            return
        try:  # a format that was added to the App
            self.save(self.autosave_filename, self.autosave_format)
        except Exception:
            # this runs from a timer, where an exception ends the program
            logger.exception(f"Autosave of dataset '{self.name}' failed")

    def write_history(self) -> None:
        """Save the new rows to the history of the App.

        This is not needed if autosave writes SQLite files, which are then the history.
        """
        self._finishing = [t for t in self._finishing if t.leftover]
        for target in self._finishing:
            if not target.busy:  # it did not work before
                target.busy = True
                self._run(target.write)
        target = self._history()
        if target is not None and target is self._history_target:
            self._write(target)
            self._run(self.app.history.limit_size)

    def _history(self) -> Target | None:
        """The files with the older rows, or None if there are none."""
        target = self._autosave_target
        if target is not None and target.file_format == "SQLITE":
            return target
        history = getattr(self.app, "history", None)
        if history is None or history.directory is None:
            return None
        return self._app_history()

    def _app_history(self) -> Target:
        """The files in the history of the App, which needs a directory."""
        if self._history_target is None:
            path = self.app.history.directory / safe_filename(self.name)
            self._history_target = Target("SQLITE", path, next_row=self._first_row)
        return self._history_target

    def close(self) -> None:
        """Save the last rows, called by the App at the end."""
        targets = list(self._finishing)
        if self._autosave_target is None:
            self.autosave()  # a format that was added to the App
        if self.data:
            targets += self.targets
        for target in dict.fromkeys(targets):
            self._finish(target)
            self._run(lambda target=target: self._report_unsaved(target))
        if self._history_target in targets:
            self._run(self.app.history.limit_size)
        for timer in (self.update_timer, self.history_timer, self.autosave_timer):
            timer.stop()

    def _report_unsaved(self, target: Target) -> None:
        """Say what is lost at the end of the program. Runs in the thread."""
        if target.leftover:
            first, table = target.leftover[-1]
            count = first + len(table) - max(target.next_row, target.leftover[0][0])
            logger.error(
                f"The last {count} rows of dataset '{self.name}' could not be saved to"
                f" {target.path}: {target.error}"
            )

    def _run(self, job: Callable[[], None]) -> None:
        """Run a function in the thread of the App that writes files."""
        writer = getattr(self.app, "writer", None)
        if writer is None:
            job()
        else:
            writer.run(job)

    def _write(self, target: Target) -> None:
        """Write the rows that are not in a file yet."""
        if target.busy:
            return
        first_row, table = self._missing_rows(target)
        if not len(table) and not target.leftover:
            return
        target.busy = True
        self._run(lambda: target.write(table, first_row))

    def _missing_rows(self, target: Target, first_row: int = 0) -> tuple[int, Table]:
        """Return the rows that are not in a file yet, and the number of the first."""
        first_row = max(target.next_row, self._first_row, first_row)
        start = min(first_row - self._first_row, len(self))
        return first_row, self._in_memory().part(start, len(self))

    def _finish(self, target: Target) -> None:
        """Write all rows so far, also if the dataset forgets them after this.

        If this fails, it is tried again together with the history.
        """
        # the thread removes what it has written, and what is written twice
        waiting = list(target.leftover)
        end = waiting[-1][0] + len(waiting[-1][1]) if waiting else 0
        first_row, table = self._missing_rows(target, end)
        if len(table):
            target.leftover.append((first_row, table))
        if target.leftover:
            if target not in self._finishing:
                self._finishing.append(target)
            target.busy = True
            self._run(target.write)
            if not self.history_timer.isActive():
                self.history_timer.start(1_000 * HISTORY_INTERVAL)

    def _in_memory(self) -> Table:
        """Return the rows in self.data."""
        length = len(self)
        # a column can be shorter if the program changes self.data
        data = {
            key: values
            if len(values) == length
            else (values + [None] * length)[:length]
            for key, values in self.data.items()
        }
        runs = []
        if hasattr(self.app, "get_run_info"):
            runs.append(self.app.get_run_info())
        return Table(Info(self.name, self.columns(), runs), data)

    def read(
        self,
        start: Time | None = None,
        end: Time | None = None,
        columns: Iterable[str] | None = None,
    ) -> Table:
        """Return the rows between two times, also those that are no longer in memory.

        Parameters
        ----------
        start
            A datetime, or seconds since 1970. This can be before the start of the
            program, if there is still data in the history. By default all rows since the
            program was started, or since the last :meth:`clear`.
        end
            By default now
        columns
            Only return these keys

        Returns
        -------
        Table
            ``.data`` has a list for each column, like ``Dataset.data``
        """
        start, end = to_seconds(start), to_seconds(end)
        columns = None if columns is None else set(columns)
        parts = self._older_parts(start)
        return storage.merge_tables(self._tables(parts, start, end, columns))

    def _older_parts(self, start: float | None = None) -> list[Part]:
        """Return the parts of files for the rows since a time that are not in memory."""
        if start is None and self._first_row == self._start_row:
            return []
        before = start is not None
        if before and self._start_time is not None and start >= self._start_time:
            before = False
        older = self.older_parts(start, before)
        return [] if older is None else older()

    def _tables(
        self,
        parts: list[Part],
        start: float | None = None,
        end: float | None = None,
        columns: set[str] | None = None,
    ) -> Iterator[Table]:
        """Return the rows from the files and from memory, the oldest first."""
        memory = self._in_memory()
        yield from read_older(parts, start, end, columns)
        yield memory.between(start, end).only(columns)

    def save(self, filename: str | Path, file_format: str | None = None) -> None:
        """Save all rows since the start of the program to a new file.

        An old file with this name is replaced once the new one is complete.

        Parameters
        ----------
        filename
            The ending is added if needed
        file_format
            One of these, upper and lower case are the same. By default from the ending
            of the filename. All of them can be read with :meth:`load` and return the
            same values and types.

            | SQLITE: a database, the default for autosave
            | CSV: text, for all other programs
            | HDF5: needs ``pip install "hardware-control[hdf5]"``
            | PARQUET: needs ``pip install "hardware-control[parquet]"``
            | JSON, PICKLE, NPY: for small datasets, since these files are read and
              written completely each time

        Raises
        ------
        ValueError
            If the format is not known, or autosave uses this file
        """
        if file_format is None:
            file_format = storage.format_of(filename)
        file_format = self._check_format(file_format)
        if file_format not in storage.FORMATS:
            self.app.additional_save_formats[file_format](self, filename)
        else:
            path = storage.complete_path(filename, file_format).resolve()
            target = self._autosave_target
            if target is not None and path in (target.path, target.current_file):
                raise ValueError(f"autosave uses {path}, choose another filename")
            parts = self._older_parts()
            # all columns, since some may have been added later
            info = Info(self.name)
            for file in dict.fromkeys(part.file for part in parts):
                info = storage.merge_info(info, read_info(file), same_units=False)
            info = storage.merge_info(info, self._in_memory().info, same_units=False)
            storage.save(file_format, path, self._tables(parts), info)
        logger.debug(f"Saved dataset {self.name} to {filename} as {file_format}.")

    @classmethod
    def load(
        cls, filename: str | Path, start: Time | None = None, end: Time | None = None
    ) -> "Dataset":
        """Read a file that was written by autosave or :meth:`save`.

        Parameters
        ----------
        filename
            The format is taken from the ending
        start, end
            Only read the rows between these times

        Returns
        -------
        Dataset
            With the name and columns from the file. It is not part of an App.

        Raises
        ------
        ValueError
            If the file is damaged or not a dataset
        """
        table = storage.load(filename, to_seconds(start), to_seconds(end))
        dataset = cls(table.info.dataset or Path(filename).stem)
        dataset.data.update(table.data)
        dataset._loaded_columns = {column.key: column for column in table.info.columns}
        return dataset

    def update_data(self) -> None:
        """Log values from the specified instruments in the Dataset.

        The value is None if the instrument is offline, since the App then
        still has the last value from before.

        This is normally called by the internal timer.
        """
        logger.debug(f"Updating data in Dataset {self.name}.")

        now = time.time()
        # it can also be earlier, if the clock of the computer was set back
        if self._start_time is None or now < self._start_time:
            self._start_time = now
        self.data[TIME].append(now)

        for instrument, parameter, plot_ax in self.instruments:
            value = self.app.get_instrument_parameter(instrument, parameter)
            if parameter != "ONLINE" and self._is_offline(instrument):
                value = None
            if isinstance(value, np.ndarray):
                # a driver can use the memory of its arrays again
                value = value.copy()
                self._array_memory += value.nbytes
            column = self.data[f"{instrument}:{parameter}"]
            # all columns need the same length, also if they were added later
            column.extend([None] * (len(self) - 1 - len(column)))
            column.append(value)
        self._forget_old_rows()
        if not self.history_timer.isActive() and self._history() is not None:
            self.history_timer.start(1_000 * HISTORY_INTERVAL)

    def _forget_old_rows(self) -> None:
        """Delete the oldest rows from memory, but only if they are in a file."""
        count = len(self) - self.max_rows
        # not every time, since this moves all the others
        if count <= self.max_rows // 10:
            count = 0
        if self._array_memory > self.max_array_memory:
            count = max(count, math.ceil(len(self) / 4))
        if count == 0:
            return
        history = self._history()
        active = self._active_targets()
        saved = min((t.next_row for t in active), default=self._first_row + count)
        count = min(count, saved - self._first_row)
        if count <= 0:
            return
        if history is None and self._first_row == self._start_row:
            logger.warning(
                f"Dataset '{self.name}' only keeps the last {len(self) - count} rows, since"
                " the App has no history"
            )
        removed = [t for t in self.data.get(TIME, [])[:count] if t is not None]
        self._latest_removed = max([self._latest_removed, *removed])
        for column in self.data.values():
            self._array_memory -= sum(
                value.nbytes
                for value in column[:count]
                if isinstance(value, np.ndarray)
            )
            del column[:count]
        self._first_row += count

    @property
    def targets(self) -> list[Target]:
        """Where the rows are saved: the file of the autosave, and the history.

        This also has the files of an earlier autosave that could not be finished.
        """
        targets = self._active_targets()
        return targets + [
            t for t in self._finishing if t.leftover and t.error and t not in targets
        ]

    def _active_targets(self) -> list[Target]:
        """The files that get new rows."""
        history, autosave = self._history(), self._autosave_target
        # the file of the autosave can also be the history
        targets = [autosave] if autosave is history else [autosave, history]
        return [t for t in targets if t is not None]

    def _is_offline(self, instrument: str) -> bool:
        """Virtual instruments are never offline."""
        if instrument in self.app.virtual_instruments:
            return False
        return self.app.get_instrument_parameter(instrument, "ONLINE") is False

    def get_columns(self, columns: list) -> dict:
        """Return a subset of columns. Columns that don't exist are left out.

        Parameters
        ----------
        columns
            Keys in self.data that should be returned

        Returns
        -------
        dict
            dictionary of requested columns
        """
        out = {}
        for name in columns:
            if name in self.data:
                out[name] = self.data[name]
            # nothing to report if no data has been taken yet
            elif len(self) > 0:
                logger.error(f"{name} does not exist in data set {self.name}.")
        return out

    def to_pandas(
        self,
        columns: list | None = None,
        cleanup: bool = True,
        start: Time | None = None,
        end: Time | None = None,
    ) -> "pd.DataFrame":
        """Return a subset of columns as a pandas dataframe and optionally clean it up.

        Parameters
        ----------
        columns
            Keys in self.data that should be returned
        cleanup
            Remove all rows in which any of the columns has no value
        start, end
            Only return the rows between these times, see :meth:`read`

        Returns
        -------
        pd.DataFrame
            Uses the time as the index if it is one of the columns
        """
        if columns is not None:
            # logs the ones that don't exist
            columns = list(self.get_columns(columns))
        data = self.read(start, end, columns).data

        # takes a while to import, and is only needed here
        import pandas as pd

        df = pd.DataFrame.from_dict(data)

        def is_scalar(value):
            return not isinstance(value, np.ndarray | dict | list)

        # what is not a number, e.g. text or an array, has no value here
        for key in df.columns:
            column = df[key].where(df[key].map(is_scalar), None)
            df[key] = pd.to_numeric(column, errors="coerce")

        if cleanup:
            df = df.dropna()

        if TIME in df.columns:
            # keep the column, and no name since it would be ambiguous
            df = df.set_index(TIME, drop=False).rename_axis(None)

        return df
