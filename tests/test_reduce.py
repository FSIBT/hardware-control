"""Tests for the reduced data of plots, from memory and from files."""

import math

import numpy as np
import pytest

from hardware_control.base.plot_source import FileSource
from hardware_control.base.reduce import (
    Series,
    add_gaps,
    as_number,
    join,
    reduce,
    slice_width,
    to_numbers,
)
from hardware_control.base.storage import Column, Info, Table, save, sqlite

T0 = 1.7e9
KEY = "a:x"


def table(times, values, key=KEY, runs=()):
    columns = [Column("time:time", "Time", "s", "float"), Column(key, "X", "V", None)]
    info = Info("data", columns, list(runs))
    return Table(info, {"time:time": list(times), key: list(values)})


def from_memory(times, values, start, end, max_points, tmp_path):
    return reduce(np.array(times), {KEY: to_numbers(values)}, start, end, max_points)


def from_sqlite(times, values, start, end, max_points, tmp_path):
    path = tmp_path / "data.sqlite"
    sqlite.append(path, table(times, values))
    return sqlite.read_reduced(path, start, end, [KEY, "a:unknown"], max_points)


both = pytest.mark.parametrize("get", [from_memory, from_sqlite])


@both
def test_few_rows_are_not_changed(get, tmp_path):
    times = [T0 + i for i in range(10)]
    values = [1.5, None, 3, True, "5", "text", math.nan, math.inf, -2.0, 9]
    series = get(times, values, T0, T0 + 9, 10, tmp_path)[KEY]
    assert series.complete
    assert series.times.tolist() == times
    expected = [1.5, math.nan, 3, 1, 5, math.nan, math.nan, math.nan, -2, 9]
    np.testing.assert_array_equal(series.values, expected)


@both
def test_extremes_are_kept(get, tmp_path):
    n = 20_000
    times = T0 + np.arange(n) * 0.5
    values = np.random.default_rng(1).normal(size=n)
    values[[137, 15_001]] = [50, -60]
    series = get(times.tolist(), values.tolist(), T0, times[-1], 1000, tmp_path)[KEY]
    assert not series.complete
    assert 500 <= len(series) <= 1010
    assert np.all(np.diff(series.times) >= 0)
    assert series.values.max() == 50 and series.values.min() == -60
    spike = series.times[np.argmax(series.values)]
    assert abs(spike - times[137]) <= slice_width(T0, times[-1], 1000)
    assert (series.times[0], series.times[-1]) == (times[0], times[-1])
    # each point is inside of the values nearby
    assert set(series.values) <= set(values)


def test_memory_and_file_give_the_same(tmp_path):
    times = (T0 + np.arange(5000) * 0.7).tolist()
    values = np.sin(np.arange(5000) / 100).tolist()
    values[1000:1100] = [None] * 100
    arguments = (times, values, times[10], times[4900], 400, tmp_path)
    a, b = from_memory(*arguments)[KEY], from_sqlite(*arguments)[KEY]
    np.testing.assert_array_equal(a.times, b.times)
    np.testing.assert_array_equal(a.values, b.values)


@both
def test_zoom_has_every_value_and_the_neighbors(get, tmp_path):
    times = [T0 + i for i in range(5000)]
    values = [float(i) for i in range(5000)]
    series = get(times, values, T0 + 99.5, T0 + 110.5, 100, tmp_path)[KEY]
    assert series.complete
    assert series.values.tolist() == list(range(99, 112))


@both
@pytest.mark.parametrize("start, end, expected", [(-9, -5, [0]), (100, 200, [9])])
def test_outside_of_the_data(get, start, end, expected, tmp_path):
    times = [T0 + i for i in range(10)]
    series = get(times, range(10), T0 + start, T0 + end, 100, tmp_path)[KEY]
    assert series.values.tolist() == expected


@both
def test_gap_stays_a_gap(get, tmp_path):
    times = [T0 + i for i in range(10_000)]
    values = [1.0] * 10_000
    values[3000:6000] = [None] * 3000
    series = get(times, values, T0, times[-1], 200, tmp_path)[KEY]
    inside = (series.times > times[3200]) & (series.times < times[5800])
    assert inside.any() and np.isnan(series.values[inside]).all()
    outside = (series.times < times[2800]) | (series.times > times[6200])
    assert np.isfinite(series.values[outside]).all()


@both
def test_no_rows(get, tmp_path):
    assert len(get([], [], T0, T0 + 1, 10, tmp_path)[KEY]) == 0


def test_slices_stay_the_same_while_data_arrives():
    widths = {slice_width(T0, T0 + s, 4000) for s in range(100_000, 101_000)}
    assert len(widths) == 1
    for seconds in (1e-6, 1, 1e5, 1e9):
        assert 2 * seconds / slice_width(0, seconds, 4000) <= 4000


def test_as_number():
    values = [True, "1e3", "x", None, np.zeros(1), {}, 10**400, np.float32(0.5)]
    expected = [1, 1000, *[math.nan] * 5, 0.5]
    np.testing.assert_array_equal([as_number(v) for v in values], expected)
    np.testing.assert_array_equal(to_numbers(values), expected)
    assert np.isnan(to_numbers([np.zeros(3), np.zeros(3)])).all()
    assert len(to_numbers([])) == 0


def test_join_and_gaps():
    a = Series(np.array([1.0, 2]), np.array([10.0, 20]))
    b = Series(np.array([5.0, 6]), np.array([50.0, 60]), complete=False)
    both = add_gaps(join([a, Series(np.empty(0), np.empty(0)), b]), [0.5, 5, 9])
    assert both.times.tolist() == [1, 2, 5, 5, 6]
    np.testing.assert_array_equal(both.values, [10, 20, math.nan, 50, 60])
    assert not both.complete


@pytest.mark.parametrize("ending", ["sqlite", "csv", "json"])
def test_file(ending, tmp_path):
    path = tmp_path / f"data.{ending}"
    runs = [{"started": T0}, {"started": T0 + 4.5}]
    data = table([T0 + i for i in range(10)], range(10), runs=runs)
    save(ending.upper(), path, [data])
    source = FileSource(path)
    assert source.name == "data"
    (channel,) = source.channels()
    assert (channel.key, channel.label, channel.unit) == (KEY, "X [V]", "V")
    expected = [0, 1, 2, 3, 4, math.nan, 5, 6, 7, 8, 9]
    if ending == "csv":  # it does not know when the program was started
        del expected[5]
    np.testing.assert_array_equal(source.request([KEY])()[KEY].values, expected)
    # only the last seconds, and one point before
    assert source.request([KEY], seconds=2)()[KEY].values.tolist() == [6, 7, 8, 9]
    assert source.request([KEY], T0 + 7, T0 + 8)()[KEY].values.tolist() == [6, 7, 8, 9]

    # new data and a new column are found
    version = source.version()
    new = table([T0 + 20], [5], key="a:y", runs=runs)
    # CSV files cannot take new columns
    save(ending.upper(), path, [new] if ending == "csv" else [data, new])
    assert source.version() != version
    source.request([KEY])()
    assert [c.key for c in source.channels()][-1] == "a:y"
    assert source.request(["a:y"])()["a:y"].values[-1] == 5


def test_file_that_is_no_dataset(tmp_path):
    path = tmp_path / "data.sqlite"
    path.write_text("something else")
    with pytest.raises(ValueError):
        FileSource(path)
    with pytest.raises(FileNotFoundError):
        FileSource(tmp_path / "missing.sqlite")
