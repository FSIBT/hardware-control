from collections import defaultdict
from contextlib import contextmanager
import datetime
import json
import logging
import os
from pathlib import Path
import pickle
import tempfile
import time
from typing import TYPE_CHECKING

import numpy as np

from PyQt6.QtCore import QObject, QTimer

from .parameter import to_json

if TYPE_CHECKING:
    import pandas as pd

logger = logging.getLogger(__name__)


@contextmanager
def replace_file(filename: Path, mode: str = "w", **kwargs):
    """Open a temporary file that replaces ``filename`` once it is complete.

    If writing fails or the program is stopped, the old file is kept.
    """
    # write to the target of a symbolic link instead of replacing the link
    filename = Path(filename).resolve()
    fd, name = tempfile.mkstemp(dir=filename.parent, prefix=f".{filename.name}.")
    temporary = Path(name)
    try:
        with open(fd, mode, **kwargs) as outfile:
            yield outfile
            outfile.flush()
            os.fsync(outfile.fileno())
        # mkstemp makes the file private, use the normal permissions instead
        try:
            permissions = filename.stat().st_mode & 0o777
        except FileNotFoundError:
            umask = os.umask(0)
            os.umask(umask)
            permissions = 0o666 & ~umask
        temporary.chmod(permissions)
        temporary.replace(filename)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


class Dataset(QObject):
    """Collect values from different instrument parameters over time.

    A Dataset object collects the values of each instrument parameter in a given list
    of parameters once per a given time interval in the Dataset's self.data dictionary. For
    each parameter, self.data has a key (of the format 'instrument:parameter')
    which accesses a list with all returned values for the given parameter. self.data
    also has a key ('time:time') with the times at which the values were returned.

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

    Since parameters in instruments sometimes have complicated names, the
    class provides an easy way to overwrite names when the data is
    output to, for example, disc, using self.define_alias.
    """

    _built_in_save_formats = ["JSON", "Pickle", "NPY", "TXT"]

    def __init__(self, name: str, app=None) -> None:
        super().__init__()

        self.name = name
        self.app = app

        # The autosave option appends the latest data to the output file
        self.autosave_enabled = False
        self.autosave_interval = 120.0  # in seconds
        self.autosave_format = "JSON"
        self.autosave_filename = Path(f"autosave_{self.name}")
        # for some autosave formats it makes sense to only append new
        # rows, so we keep track of the rows that already have been
        # written to the output file
        self.autosave_next_row = 0

        self.instruments = []
        self.update_interval = 10.0  # in seconds

        # Dictionary of datapoints. Each key follows the <instrument>:<parameter>
        # naming scheme. Every value is a list and all lists need to have the
        # same length
        self.data = defaultdict(list)

        # Dictionary to optionally rename channels. key is 'instrument:parameter'
        # of channel to rename. Value is new name
        self.channel_names = {}

        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self.autosave)

        self.update_timer = QTimer(self)
        self.update_timer.timeout.connect(self.update_data)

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

    def clear(self) -> None:
        """Clear the Dataset's contents."""
        self.data = defaultdict(list)
        self.autosave_next_row = 0

    def track_instrument(
        self,
        instrument: str,
        parameter: str | None = None,
        alias: str | None = None,
        plot_ax: int | None = 1,
        auto_update=True,
    ) -> None:
        """Add a parameter from an instrument to the dataset.

        Parameters
        ----------
        instrument
            The instrument name
        parameter
            The parameter that should be tracked. If None, all read parameters
            in the instrument are tracked.
        alias
            Use given string as an alias when plotting or saving the dataset
            (only used if a parameter was given)
        plot_ax
            Axis – either 1 or 2 – the parameter(s) should be plotted on.
            Default is 1.
        auto_update
            Add the variable to the list the list of variables in the app_settings
            that gets automatically updated. A reason to set this to `False` would
            be to have this on a different update schedule than the default app one.
        """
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
            # If alias is specified, change parameter name to alias
            if alias is not None:
                self.define_alias(f"{instrument}:{parameter}", alias)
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
        """Define an alias for an original parameter name of format <instrument>:<parameter>.

        The alias will be used when saving and plotting.
        """
        instrument, parameter = original_name.split(":")
        instrument_lst = [(inst, param) for inst, param, _ in self.instruments]
        if (instrument, parameter) not in instrument_lst:
            logger.warning(
                f"'{original_name}' is not available in dataset '{self.name}'."
            )
            return

        self.channel_names[original_name] = alias

    def start_autosave(
        self,
        interval: float = 120,
        file_format: str = "JSON",
        filename: str = "autosave",
    ) -> None:
        """Activates the dataset's autosave feature."""
        self.autosave_enabled = True
        self.autosave_interval = interval
        self.autosave_format = file_format
        self.autosave_filename = Path(filename)

        self.autosave_timer.start(1_000 * self.autosave_interval)

        logger.debug(
            f"Dataset {self.name} activated autosave."
            f" Interval: {self.autosave_interval} s"
        )

    def start_updates(self, interval: float = 10) -> None:
        """Start automaticaly logging data every `interval` seconds."""
        self.update_interval = interval

        self.update_timer.start(1_000 * self.update_interval)

        logger.debug(
            f"Dataset {self.name} started update mode."
            f" Interval: {self.update_interval} s"
        )

    def set_save_interval(self, interval: float) -> None:
        """Set the autosave interval in seconds."""
        self.autosave_interval = interval
        self.autosave_timer.setInterval(1_000 * self.autosave_interval)

    def set_update_interval(self, interval: float) -> None:
        """Set the update interval (when a new row is added) in seconds."""
        self.update_interval = interval
        self.update_timer.setInterval(1e3 * self.update_interval)

    def autosave(self) -> None:
        """Autosave data."""
        logger.debug(f"Dataset {self.name} autosaving to file {self.autosave_filename}")

        if self.autosave_enabled:
            try:
                self.save(self.autosave_filename, self.autosave_format)
            except Exception:
                # this runs from a timer, where an exception ends the program
                logger.exception(f"Autosave of dataset '{self.name}' failed")

    def save_txt(self, filename: Path, header: str | None = None) -> None:
        """Save data as a txt file.

        Parameters
        ----------
        filename
            filename to be used. If the file already exists, the data will be
            appended to it.
        header
            None or string to be used as a header. If given, the header should include
            the datetime. Each line of the header must end with \\\\n.
        """
        if filename.suffix != ".txt":
            filename = filename.with_suffix(".txt")

        # Write header if file doesn't exist
        if not filename.is_file():
            if header is None:
                # write default header
                with filename.open("w") as outfile:
                    outfile.write(
                        f"# {datetime.datetime.today().strftime('%Y-%m-%d')}\n"
                        f"# Logfile from hardware_control run\n"
                    )

                    datastructure = self.header_get_instruments()

                    outfile.write(f"{datastructure}\n")

            else:
                with filename.open("w") as outfile:
                    outfile.write(header)

        # Write data to file
        with filename.open("a") as outfile:
            length = len(self)
            while self.autosave_next_row < length:
                # Write line
                # without the spaces in a value, since they separate the columns
                line = " ".join(
                    "".join(str(self.data[key][self.autosave_next_row]).split())
                    for key in self.data
                )
                outfile.write(line + "\n")

                # Move pointer to next line
                self.autosave_next_row += 1

    def header_get_instruments(self) -> str:
        """Create a string of all column names used in the dataset.

        Use the channel alias if available.
        """
        names = []

        # Add all columns in the same order as they appear in self.data
        for key in self.data.keys():
            if key == "time:time":
                names.append("Time[s]")
            elif key in self.channel_names:
                names.append(self.channel_names[key])
            else:
                # Extract just the parameter name from "instrument:parameter"
                _, parameter = key.split(":", 1)
                names.append(parameter)

        return " ".join(names)

    def save_json(self, filename: Path) -> None:
        """Save data as a json file."""
        if filename.suffix != ".json":
            filename = filename.with_suffix(".json")

        with replace_file(filename, encoding="utf-8") as outfile:
            json.dump(self.data, outfile, ensure_ascii=False, indent=4, default=to_json)

    def save_pickle(self, filename: Path) -> None:
        """Save data as a pickle file."""
        if filename.suffix != ".pickle":
            filename = filename.with_suffix(".pickle")
        with replace_file(filename, "wb") as outfile:
            pickle.dump(self.data, outfile)

    def save_npy(self, filename: Path) -> None:
        """Save data as a .npy file."""
        if filename.suffix != ".npy":
            filename = filename.with_suffix(".npy")
        with replace_file(filename, "wb") as outfile:
            np.save(outfile, self.data)

    def save(self, filename: Path, file_format: str) -> None:
        """Saves the Dataset to a file. Format specifies the file format.

        Note: the file_format specifier is not case sensitive.

        File Formats:
           | json
           | pickle
           | npy
           | txt
        """
        file_format = file_format.upper()

        if file_format == "JSON":
            self.save_json(filename)
            logger.debug(f"Saved file {filename} as .json file.")
        elif file_format == "PICKLE":
            self.save_pickle(filename)
            logger.debug(f"Saved file {filename} as .pickle file.")
        elif file_format == "NPY":
            self.save_npy(filename)
            logger.debug(f"Saved file {filename} as .npy file.")
        elif file_format == "TXT":
            self.save_txt(filename)
            logger.debug(f"Saved file {filename} as .txt file.")
        elif self.app is not None and file_format in self.app.additional_save_formats:
            self.app.additional_save_formats[file_format](self, filename)
            logger.debug(f"Saved file {filename} as '{file_format}' file.")
        else:
            logger.warning(f"Unrecognized file format '{file_format}'.")

    def update_data(self) -> None:
        """Log values from the specified instruments in the Dataset.

        The value is None if the instrument is offline, since the App then
        still has the last value from before.

        This is normally called by the internal timer.
        """
        logger.debug(f"Updating data in Dataset {self.name}.")

        self.data["time:time"].append(str(time.time()))

        for instrument, parameter, plot_ax in self.instruments:
            value = self.app.get_instrument_parameter(instrument, parameter)
            if parameter != "ONLINE" and self._is_offline(instrument):
                value = None
            column = self.data[f"{instrument}:{parameter}"]
            # all columns need the same length, also if they were added later
            column.extend([None] * (len(self) - 1 - len(column)))
            column.append(value)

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
    ) -> "pd.DataFrame":
        """Return a subset of columns as a pandas dataframe and optionally clean it up.

        Parameters
        ----------
        columns
            Keys in self.data that should be returned
        cleanup
            Remove all rows in which any of the columns has no value

        Returns
        -------
        pd.DataFrame
            Uses the time as the index if it is one of the columns
        """
        if columns is None:
            data = self.data
        else:
            data = self.get_columns(columns)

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

        if "time:time" in df.columns:
            # keep the column, and no name since it would be ambiguous
            df = df.set_index("time:time", drop=False).rename_axis(None)

        return df
