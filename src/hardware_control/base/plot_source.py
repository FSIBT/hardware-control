"""Where plots get their data from: a dataset of the App, or a file."""

from abc import ABC, abstractmethod
from collections.abc import Callable, Hashable, Iterable
from dataclasses import dataclass, replace
import logging
import math
import time
from pathlib import Path
from typing import Any

import numpy as np

from . import storage
from .Dataset import Dataset
from .reduce import MAX_POINTS, Series, add_gaps, join, reduce, to_numbers
from .storage import TIME, FormatError, sqlite
from .storage.sqlite import Part

logger = logging.getLogger(__name__)

# types of columns that cannot be a line in a plot
NOT_NUMBERS = ("dict", "array")


@dataclass(frozen=True)
class Channel:
    """A line of a plot.

    Parameters
    ----------
    key
        "instrument:parameter"
    label
        The name with the unit
    axis
        1 for the axis on the left, 2 for the one on the right
    unit
        The unit of the values
    """

    key: str
    label: str
    axis: int = 1
    unit: str = ""


class PlotSource(ABC):
    """Data for a plot.

    The functions are called in the thread of the GUI and must be fast. Everything that
    takes time is in the function that :meth:`request` returns.
    """

    name: str = ""

    @abstractmethod
    def channels(self) -> list[Channel]:
        """Return all lines that are possible."""

    @abstractmethod
    def version(self) -> Hashable:
        """Return something that is different once there is new data."""

    @abstractmethod
    def request(
        self,
        keys: Iterable[str],
        start: float | None = None,
        end: float | None = None,
        seconds: float | None = None,
        max_points: int = MAX_POINTS,
    ) -> Callable[[], dict[str, Series]]:
        """Return a function that gets the points; it can run in another thread.

        Parameters
        ----------
        keys
            The lines to return
        start
            In seconds since 1970. By default the start of the program, or of the file.
        end
            By default the latest data
        seconds
            Instead of a start: only return the last seconds, ``math.inf`` returns also
            the oldest data
        max_points
            At most about this many points for each line
        """


def merge(series: Iterable[Series]) -> Series:
    """Put parts of the same line together, also if their times overlap."""
    line = join(series)
    if len(line) and np.any(np.diff(line.times) < 0):
        # the clock of the computer was set back
        order = np.argsort(line.times, kind="stable")
        line = Series(line.times[order], line.values[order], line.complete)
    return line


def read_files(
    files: Iterable[Path | Part],
    keys: list[str],
    start: float,
    end: float,
    max_points: int = MAX_POINTS,
) -> dict[str, Series]:
    """Return the points from one or more SQLite files."""
    parts: dict[str, list[Series]] = {key: [] for key in keys}
    ranges = []
    for file in files:
        part = file if isinstance(file, Part) else Part(Path(file))
        try:
            if (times := sqlite.time_range(part)) is not None:
                ranges.append((times[0], times[1], part))
        except FormatError as e:
            logger.error(f"Cannot read {part.file}: {e}")
        except FileNotFoundError:
            pass  # deleted a moment ago
    for first, last, part in sorted(ranges, key=lambda r: r[:2]):
        if last < start or first > end:
            continue
        begin, stop = max(start, first), min(end, last)
        found = sqlite.read_reduced(part, begin, stop, keys, max_points)
        runs = [run.get("started") for run in sqlite.read_info(part.file).runs]
        runs = [run for run in runs if isinstance(run, int | float)]
        for key, series in found.items():
            parts[key].append(add_gaps(series, runs))
    return {key: merge(series) for key, series in parts.items()}


class DatasetSource(PlotSource):
    """The data of a dataset: the rows in memory, and older ones from the history."""

    def __init__(self, dataset: Dataset) -> None:
        self.dataset = dataset
        # the last result from the history, since old data does not change
        self._old: tuple[Hashable, dict[str, Series]] | None = None

    @property
    def name(self) -> str:
        return self.dataset.name

    def channels(self) -> list[Channel]:
        if not self.dataset.instruments:  # loaded from a file, or filled by the program
            return channels_of(self.dataset.columns())
        result = {}
        for instrument, parameter, axis in self.dataset.instruments:
            key = f"{instrument}:{parameter}"
            column = self.dataset.get_column(key)
            if column.type not in NOT_NUMBERS:
                result[key] = Channel(key, column.label, axis or 1, column.unit)
        return list(result.values())

    def version(self) -> Hashable:
        return id(self.dataset), self.dataset.first_row, len(self.dataset)

    def request(self, keys, start=None, end=None, seconds=None, max_points=MAX_POINTS):
        dataset = self.dataset
        keys = list(keys)
        if seconds is not None:
            start = (dataset.last(TIME) or time.time()) - seconds
        elif start is None:
            start = dataset.start_time
        start = -math.inf if start is None else start
        end = math.inf if end is None else end
        # copies, since the dataset gets new rows while the thread works
        times = list(dataset.data.get(TIME, ()))
        columns = {key: list(dataset.data.get(key, ())) for key in keys}
        version = (id(dataset), dataset.start_time, dataset.first_row)
        from_start = version[1] if seconds is None and start == version[1] else None
        # the older rows are in files
        older = dataset.older_parts(start, before=from_start is None)

        def get() -> dict[str, Series]:
            found = get_all()
            if from_start is None:
                return found
            # nothing from before, not even the next point
            return {
                key: Series(
                    series.times[series.times >= from_start],
                    series.values[series.times >= from_start],
                    series.complete,
                )
                for key, series in found.items()
            }

        def get_all() -> dict[str, Series]:
            t = to_numbers(times)
            values = {key: to_numbers(column) for key, column in columns.items()}
            values = {key: _with_length(v, len(t)) for key, v in values.items()}
            t, values = _sorted(t, values)
            if older is None:
                return reduce(t, values, start, end, max_points)
            request = (version, tuple(keys), start, end, max_points)
            if self._old is None or self._old[0] != request:
                found = read_files(older(), keys, start, end, max_points)
                self._old = (request, found)
            old = self._old[1]
            new = reduce(t, values, start, end, max_points)
            # the program did not run before its first row
            runs = [version[1]] if version[1] is not None else []
            return {
                key: add_gaps(_join(old[key], new[key], start, end, max_points), runs)
                for key in keys
            }

        return get


def _join(
    old: Series, new: Series, start: float, end: float, max_points: int
) -> Series:
    """Put older and newer points together, without too many points."""
    series = merge([old, new])
    return limit_points({"": series}, start, end, max_points)[""]


def _with_length(values: np.ndarray, length: int) -> np.ndarray:
    """Fill a column that is shorter than the times."""
    missing = max(0, length - len(values))
    return np.concatenate([values, np.full(missing, math.nan)])[:length]


def _sorted(
    times: np.ndarray, values: dict[str, np.ndarray]
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Sort by time, e.g. after the clock of the computer was set back."""
    if np.all(np.diff(times) >= 0):  # False if there is a NaN
        return times, values
    order = np.argsort(times, kind="stable")
    order = order[~np.isnan(times[order])]
    return times[order], {key: column[order] for key, column in values.items()}


def channels_of(columns: Iterable[storage.Column]) -> list[Channel]:
    """Return the lines for the columns of a file."""
    return [
        Channel(column.key, column.label, 1, column.unit)
        for column in columns
        if column.key != TIME and column.type not in NOT_NUMBERS
    ]


def limit_points(
    series: dict[str, Series], start: float, end: float, max_points: int
) -> dict[str, Series]:
    """Reduce lines again that were put together from many parts."""
    result = {}
    for key, line in series.items():
        if len(line) > 2 * max_points:
            complete = line.complete
            line = reduce(line.times, {"": line.values}, start, end, max_points)[""]
            line.complete = line.complete and complete
        result[key] = line
    return result


class FileSource(PlotSource):
    """The data in a file of :meth:`.Dataset.save` or autosave.

    New data is shown while a program still writes to the file.

    Raises
    ------
    ValueError
        If the file is damaged or not a dataset
    """

    def __init__(self, filename: str | Path) -> None:
        self.path = Path(filename)
        self._channels: list[Channel] = []
        self._channels_version: Hashable = None
        # all data if it is not SQLite
        self._loaded: tuple[Hashable, Any] = (None, None)
        self.name = self.path.stem
        self.info = storage.load_info(self.path)
        self.name = self.info.dataset or self.name
        self._channels = channels_of(self.info.columns)
        self._channels_version = self.version()

    @property
    def is_sqlite(self) -> bool:
        return storage.format_of(self.path) == "SQLITE"

    def version(self) -> Hashable:
        try:
            state = self.path.stat()
        except OSError:
            return None
        return state.st_mtime_ns, state.st_size

    def channels(self) -> list[Channel]:
        return self._channels

    def request(self, keys, start=None, end=None, seconds=None, max_points=MAX_POINTS):
        keys = list(keys)
        start = -math.inf if start is None else start
        end = math.inf if end is None else end
        version = self.version()

        def first_time(last: float | None) -> float:
            return start if seconds is None or last is None else last - seconds

        def get() -> dict[str, Series]:
            if version != self._channels_version:  # there can be new columns
                self.info = storage.load_info(self.path)
                self._channels = channels_of(self.info.columns)
                self._channels_version = version
            if self.is_sqlite:
                times = sqlite.time_range(self.path)
                begin = first_time(None if times is None else times[1])
                return read_files([self.path], keys, begin, end, max_points)
            times, columns = self._times_and_columns()
            begin = first_time(times[-1] if len(times) else None)
            wanted = {key: columns[key] for key in keys if key in columns}
            runs = [run.get("started") for run in self.info.runs]
            runs = [run for run in runs if isinstance(run, int | float)]
            found = reduce(times, wanted, begin, end, max_points)
            return {key: add_gaps(series, runs) for key, series in found.items()}

        return get

    def time_range(self) -> tuple[float, float] | None:
        """Return the time of the first and the last row. This can take a while."""
        if self.is_sqlite:
            return sqlite.time_range(self.path)
        times = self._times_and_columns()[0]
        return (float(times[0]), float(times[-1])) if len(times) else None

    def _times_and_columns(self) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """Return all data, and read the file again only if it has changed."""
        version = self.version()
        if self._loaded[0] != version or version is None:
            self._loaded = (version, self._load())
        return self._loaded[1]

    def _load(self) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """Read all columns with numbers."""
        table = storage.load(self.path)
        wanted = {channel.key for channel in channels_of(table.info.columns)}
        columns = {k: to_numbers(v) for k, v in table.data.items() if k in wanted}
        return _sorted(to_numbers(table.data.get(TIME, [])), columns)


class FilesSource(PlotSource):
    """The data of several files, e.g. one for each day, as if it were one.

    Parameters
    ----------
    sources
        The files, all from the same dataset
    """

    def __init__(self, sources: Iterable[FileSource]) -> None:
        self.sources = list(sources)
        self.name = self.sources[-1].name
        # this unit has its own axis on the right
        self.right_unit: str | None = None

    @property
    def paths(self) -> list[Path]:
        return [source.path for source in self.sources]

    def version(self) -> Hashable:
        return tuple(source.version() for source in self.sources)

    def channels(self) -> list[Channel]:
        # the latest name and unit, in the order of the first file
        found = {c.key: c for source in self.sources for c in source.channels()}
        return [
            replace(c, axis=2) if c.unit == self.right_unit else c
            for c in found.values()
        ]

    def columns(self) -> list[storage.Column]:
        """Return all columns, also those that cannot be plotted."""
        found = {c.key: c for source in self.sources for c in source.info.columns}
        return list(found.values())

    def time_range(self) -> tuple[float, float] | None:
        """Return the time of the first and the last row. This can take a while."""
        ranges = [r for source in self.sources if (r := source.time_range())]
        if not ranges:
            return None
        return min(r[0] for r in ranges), max(r[1] for r in ranges)

    def request(self, keys, start=None, end=None, seconds=None, max_points=MAX_POINTS):
        keys = list(keys)
        start = -math.inf if start is None else start
        end = math.inf if end is None else end

        def get() -> dict[str, Series]:
            ranges = []
            for source in self.sources:
                try:
                    if (times := source.time_range()) is not None:
                        ranges.append((*times, source))
                except (OSError, ValueError) as e:
                    logger.error(f"Cannot read {source.path}: {e}")
            first = start
            if seconds is not None and ranges:
                first = max(r[1] for r in ranges) - seconds
            parts: dict[str, list[Series]] = {key: [] for key in keys}
            for begin, stop, source in sorted(ranges, key=lambda r: r[:2]):
                if stop < first or begin > end:
                    continue
                found = source.request(keys, first, end, None, max_points)()
                for key, series in found.items():
                    parts[key].append(series)
            lines = {key: join(series) for key, series in parts.items()}
            return limit_points(lines, first, end, max_points)

        return get
