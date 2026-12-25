"""Reduce data for a plot, so that drawing is fast also for many rows.

The time is split into slices, and only the smallest and the largest value of each slice
are kept. If a slice is not wider than a pixel, the plot looks the same as with all
values, and no spike is lost.

A value that is missing is NaN, which is also a gap in the line of a plot.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import math
from typing import Any

import numpy as np

# the largest number of points for each line
MAX_POINTS = 4000


@dataclass
class Series:
    """The points of one line.

    Parameters
    ----------
    times
        In seconds since 1970
    values
        NaN is a gap
    complete
        True if these are all values, and not only the extremes
    """

    times: np.ndarray
    values: np.ndarray
    complete: bool = True

    def __len__(self) -> int:
        return len(self.times)


def as_number(value: Any) -> float:
    """Convert a value for a plot. The result is NaN if it is not a number."""
    if isinstance(value, np.ndarray):
        return math.nan
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return math.nan
    return number if math.isfinite(number) else math.nan


def to_numbers(values: list) -> np.ndarray:
    """Convert a column of a dataset for a plot."""
    try:
        numbers = np.array(values, dtype=float)
    except (TypeError, ValueError, OverflowError):
        numbers = None
    if numbers is None or numbers.ndim != 1:  # arrays, or text
        return np.array([as_number(value) for value in values], dtype=float)
    numbers[np.isinf(numbers)] = math.nan
    return numbers


def slice_width(start: float, end: float, max_points: int = MAX_POINTS) -> float:
    """Return the width of the slices in seconds.

    Each slice has two points. The width is a power of two, so that the slices stay the
    same while new data arrives, and the plot does not flicker.
    """
    width = 2 * (end - start) / max_points
    # more than a microsecond, which is about the resolution of the times
    return 2.0 ** max(-19, math.ceil(math.log2(width))) if width > 0 else 2.0**-19


def from_extremes(
    first: np.ndarray,
    last: np.ndarray,
    low: np.ndarray,
    high: np.ndarray,
    has_gap: np.ndarray,
) -> Series:
    """Return the points for the first and last time and the extremes of each slice."""
    times = np.column_stack([first, last, last]).astype(float)
    values = np.column_stack([low, high, np.full(len(low), math.nan)]).astype(float)
    keep = np.ones(times.shape, dtype=bool)
    # one point is enough if there is only one value
    keep[:, 1] = (first != last) | (low != high)
    keep[:, 2] = has_gap
    return Series(times[keep], values[keep], complete=False)


def reduce(
    times: np.ndarray,
    values: Mapping[str, np.ndarray],
    start: float,
    end: float,
    max_points: int = MAX_POINTS,
) -> dict[str, Series]:
    """Return the points to plot between two times, and the next one on both sides.

    Parameters
    ----------
    times
        In ascending order
    values
        Columns, all as long as the times
    max_points
        At most about this many points for each column. Fewer rows are not changed.
    """
    begin = int(np.searchsorted(times, start, "left"))
    stop = int(np.searchsorted(times, end, "right"))
    # the lines have to reach the edge of the plot
    outer = slice(max(begin - 1, 0), stop + 1)
    if stop - begin <= max_points:
        return {
            key: Series(times[outer], column[outer]) for key, column in values.items()
        }

    inner = times[begin:stop]
    width = slice_width(max(start, inner[0]), min(end, inner[-1]), max_points)
    number = np.floor(inner / width)
    starts = np.concatenate([[0], np.flatnonzero(np.diff(number)) + 1])
    first = inner[starts]
    last = inner[np.concatenate([starts[1:], [len(inner)]]) - 1]
    result = {}
    for key, column in values.items():
        part = column[begin:stop]
        series = from_extremes(
            first,
            last,
            np.fmin.reduceat(part, starts),
            np.fmax.reduceat(part, starts),
            np.logical_or.reduceat(np.isnan(part), starts),
        )
        before, after = slice(outer.start, begin), slice(stop, outer.stop)
        series.times = np.concatenate([times[before], series.times, times[after]])
        series.values = np.concatenate([column[before], series.values, column[after]])
        result[key] = series
    return result


def join(series: Iterable[Series]) -> Series:
    """Put parts of the same line behind each other."""
    parts = [part for part in series if len(part)]
    if len(parts) == 1:
        return parts[0]
    if not parts:
        return Series(np.empty(0), np.empty(0))
    return Series(
        np.concatenate([part.times for part in parts]),
        np.concatenate([part.values for part in parts]),
        all(part.complete for part in parts),
    )


def add_gaps(series: Series, times: Iterable[float]) -> Series:
    """Interrupt the line at these times, e.g. when the program was started again."""
    times = np.array(sorted(times), dtype=float)
    if len(series):
        inside = (times > series.times[0]) & (times <= series.times[-1])
        times = times[inside]
    if not len(series) or not len(times):
        return series
    where = np.searchsorted(series.times, times, "left")
    return Series(
        np.insert(series.times, where, times),
        np.insert(series.values, where, math.nan),
        series.complete,
    )
