"""Datasets in files: the same values and types come back, and nothing gets lost."""

from collections import defaultdict
import datetime
import json
import math
import os
import pickle
import sqlite3
import subprocess
import sys

import numpy as np
import pytest

from hardware_control.base import storage
from hardware_control.base.storage import Column, FormatError, Info, Table

INF = float("inf")
NAN = float("nan")
VALUES = {
    "float": [1.5, -0.0, 0.1 + 0.2, 5e-324, 1.7976931348623157e308, INF, -INF, NAN],
    "int": [0, 1, -1, 2**53 + 1, 2**63 - 1, -(2**63), 2**63, 10**40],
    "bool": [True, False],
    "str": [
        *("", " ", "abc", "5", "nan", "True", "None", "json:1", "#1", '"', "a,b"),
        *("a\nb", "a\r\nb\r", "\t", "µ °C", "a\0b", "\ud800", "'; DROP TABLE data"),
    ],
    "dict": [{}, {"a": 1, "b": [1.5, None, {"c": True}]}, {1: 2, "__x": NAN}],
    "array": [
        np.array([1.0, NAN, INF]),
        np.array([[1, 2], [3, 4]], dtype=np.int16),
        np.array([], dtype=np.float32),
        np.array([True, False]),
        np.array([1 + 2j]),
        np.zeros((0, 3)),
        np.arange(20_000, dtype=float),
    ],
}
ALL = [
    None,
    *(value for values in VALUES.values() for value in values),
    [1, "a"],
    b"\0",
]


def same(a, b):
    """Return True if the values are the same, also their types and the sign of 0."""
    if type(a) is not type(b):
        return False
    if isinstance(a, np.ndarray):
        return a.dtype == b.dtype and np.array_equal(
            a, b, equal_nan=a.dtype.kind == "f"
        )
    if isinstance(a, float):
        return a.hex() == b.hex()
    if isinstance(a, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, dict):
        return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return a == b


@pytest.fixture(params=storage.FORMATS)
def fmt(request):
    pytest.importorskip(
        {"HDF5": "h5py", "PARQUET": "pyarrow"}.get(request.param, "json")
    )
    return request.param


def table(columns, types=(), dataset="data", runs=()):
    info = Info(dataset, [Column(k, type=dict(types).get(k)) for k in columns], [*runs])
    return Table(info, columns)


def times(values, start=0.0):
    return {"time:time": [start + i for i in range(len(values))]}


@pytest.mark.parametrize("declared", [*VALUES, None])
@pytest.mark.parametrize("values", [*VALUES, "all"])
def test_same_values_and_types(fmt, tmp_path, declared, values):
    values = [None, *VALUES[values], None] if values != "all" else ALL
    path = storage.complete_path(tmp_path / "x", fmt)
    data = {**times(values), "a:b": values}
    types = {"a:b": declared}
    # in two steps, since adding to a file is different from a new one
    half = len(values) // 2
    whole = table(data, types)
    storage.append(fmt, path, whole.part(0, half))
    storage.append(fmt, path, whole.part(half, len(values)))
    result = storage.load(path)
    assert list(result.data) == ["time:time", "a:b"]
    assert same(result.data["time:time"], data["time:time"])
    for expected, value in zip(values, result.data["a:b"], strict=True):
        assert same(expected, value), (expected, value)


def test_description_of_the_columns_and_runs(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)
    columns = [
        Column("time:time", "Time", "s", "float"),
        Column("a/b:c", 'Heater, "voltage"\n#1', "V", "float"),
        Column("A/B:C", "µ", "°C", "int"),
    ]
    run = {"started": 1.0, "settings": {"psu": {"V": 5.0}}}
    data = {"time:time": [1.0], "a/b:c": [5.0], "A/B:C": [1]}
    storage.append(fmt, path, Table(Info("my data", columns, [run]), data))
    storage.append(fmt, path, Table(Info("my data", columns, [run]), data))
    for info in (storage.load(path).info, storage.load_info(path)):
        assert info.dataset == "my data"
        assert info.columns == columns
        assert info.runs == ([] if fmt == "CSV" else [run])
    assert storage.load(path).data["A/B:C"] == [1, 1]


def test_part_of_a_file(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)
    data = {**times(range(10)), "a:b": list(range(10)), "a:c": list("abcdefghij")}
    storage.append(fmt, path, table(data))
    part = storage.load(path, start=3, end=5.5, keys=["a:c"])
    assert part.data == {"a:c": ["d", "e", "f"]}
    assert part.info.keys == ["a:c"]
    assert storage.load(path, start=100).data == {
        "time:time": [],
        "a:b": [],
        "a:c": [],
    }


def test_new_and_missing_columns(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)
    first = table({"time:time": [1.0], "a:b": [1.5], "a:c": ["x"]})
    second = table({"time:time": [2.0], "a:c": ["y"], "a:d": [True]})
    assert storage.append(fmt, path, first) == path
    used = storage.append(fmt, path, second)
    if fmt == "CSV":  # the header is at the start of the file
        assert used == tmp_path / "x-2.csv"
        assert storage.load(path).data == first.data
        assert storage.load(used).data == second.data
        assert storage.append(fmt, path, first) == path
    else:
        assert used == path
        assert storage.load(path).data == {
            "time:time": [1.0, 2.0],
            "a:b": [1.5, None],
            "a:c": ["x", "y"],
            "a:d": [None, True],
        }


@pytest.mark.parametrize("content", [b"important", b"", None])
def test_other_files_are_never_changed(fmt, tmp_path, content):
    path = storage.complete_path(tmp_path / "x", fmt)
    if content is None:
        storage.append(fmt, path, table({"time:time": [1.0]}, dataset="other"))
        content = path.read_bytes()
    else:
        path.write_bytes(content)
    used = storage.append(fmt, path, table({"time:time": [2.0]}))
    if content:
        assert used == path.with_name("x-2" + path.suffix)
        assert path.read_bytes() == content
    assert storage.load(used).data == {"time:time": [2.0]}


def test_damaged_files_are_reported(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)
    data = {**times(range(5000)), "a:b": [str(i) for i in range(5000)]}
    storage.append(fmt, path, table(data))
    content = path.read_bytes()
    for damaged in (content[:50], content[: len(content) // 2], b"\0" * 100):
        path.write_bytes(damaged)
        try:
            # what is left of a CSV file can still be used
            assert len(storage.load(path)) < 5000
            assert fmt == "CSV"
        except FormatError:
            pass
    with pytest.raises(FileNotFoundError):
        storage.load(tmp_path / f"missing{path.suffix}")


def test_newer_format_is_not_read(tmp_path):
    path = tmp_path / "x.json"
    storage.append("JSON", path, table({"time:time": [1.0]}))
    content = json.loads(path.read_text())
    content["_info"]["format"] = 2
    path.write_text(json.dumps(content))
    with pytest.raises(FormatError, match="update hardware-control"):
        storage.load(path)


def test_save_replaces_the_file(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)
    storage.save(fmt, path, [table({"time:time": [1.0]}, dataset="other")])
    parts = [table({"time:time": [float(i)], "a:b": [i]}) for i in range(3)]
    storage.save(fmt, path, parts)
    assert storage.load(path).data == {"time:time": [0.0, 1.0, 2.0], "a:b": [0, 1, 2]}
    assert os.listdir(tmp_path) == [path.name]


class Broken:
    def __str__(self):
        raise RuntimeError


def test_no_part_of_a_failed_write_is_left(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)
    good = table({"time:time": [1.0], "a:b": ["x"]})
    storage.append(fmt, path, good)
    bad = table({"time:time": [2.0, 3.0], "a:b": ["y", Broken()]})
    with pytest.raises(RuntimeError):
        storage.append(fmt, path, bad)
    with pytest.raises(ValueError, match="same length"):
        storage.append(fmt, path, table({"time:time": [2.0, 3.0], "a:b": ["y"]}))
    storage.append(fmt, path, good)
    assert storage.load(path).data == {"time:time": [1.0, 1.0], "a:b": ["x", "x"]}
    assert os.listdir(tmp_path) == [path.name]


KILLED = """
import os, sys, threading, time
from hardware_control.base import storage
from hardware_control.base.storage import Column, Info, Table
fmt, path = sys.argv[1:]
info = Info("data", [Column("time:time"), Column("a:b")])
threading.Timer(0.4, lambda: os.kill(os.getpid(), 9)).start()
for i in range(10**9):
    rows = [float(i)] * 200
    storage.append(fmt, path, Table(info, {"time:time": rows, "a:b": ["x" * 50] * 200}))
    print(i, flush=True)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="needs kill -9")
def test_killed_while_writing(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)
    result = subprocess.run(
        [sys.executable, "-c", KILLED, fmt, path], capture_output=True, text=True
    )
    finished = result.stdout.splitlines()
    assert result.returncode == -9 and finished, result.stderr
    used = storage.append(fmt, path, table({"time:time": [-1.0], "a:b": ["y"]}))
    assert used == path
    rows = storage.load(path).data["time:time"]
    # what was finished is there, and at most the next part too
    assert rows[-1] == -1.0
    assert int(finished[-1]) + 1 <= len(rows) // 200 <= int(finished[-1]) + 2


def test_other_unit_needs_another_file(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)

    def with_unit(unit, value):
        columns = [Column("time:time", "Time", "s"), Column("a:b", "Heater", unit)]
        return Table(Info("data", columns), {"time:time": [1.0], "a:b": [value]})

    storage.append(fmt, path, with_unit("V", 1.5))
    # not known, e.g. since the instrument is not connected yet
    assert storage.append(fmt, path, with_unit("", None)) == path
    used = storage.append(fmt, path, with_unit("mV", 1500.0))
    assert used == path.with_name("x-2" + path.suffix)
    assert storage.load(path).data["a:b"] == [1.5, None]
    assert storage.load_info(path).columns[1].unit == "V"
    assert storage.load_info(used).columns[1].unit == "mV"


def test_unusual_values(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)

    class Other:
        def __str__(self):
            return "other"

    values = [np.longdouble(1.5), {(1, 2): 3, "a": [Other(), (1, np.int8(2))]}]
    storage.append(fmt, path, table({**times([1.0, 2.0]), "a:b": values}))
    expected = [1.5, {"(1, 2)": 3, "a": ["other", [1, 2]]}]
    assert storage.load(path).data["a:b"] == expected


def test_save_with_a_column_that_was_added_later(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)
    parts = [table({"time:time": [1.0]}), table({"time:time": [2.0], "a:b": [2]})]
    storage.save(fmt, path, parts, storage.merge_info(parts[0].info, parts[1].info))
    assert storage.load(path).data == {"time:time": [1.0, 2.0], "a:b": [None, 2]}


FULL = """
import resource, signal, sys
from hardware_control.base import storage
from hardware_control.base.storage import Column, Info, Table
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
fmt, path = sys.argv[1:]
def rows(first, last):
    data = [float(i) for i in range(first, last)]
    info = Info("data", [Column("time:time"), Column("a:b")])
    return Table(info, {"time:time": data, "a:b": data})
storage.append(fmt, path, rows(0, 200))
import os
size = os.path.getsize(path)
resource.setrlimit(resource.RLIMIT_FSIZE, (size + 20_000, -1))
for append in (True, False):
    try:
        if append:
            storage.append(fmt, path, rows(200, 100_000))
        else:
            storage.save(fmt, path, [rows(0, 100_000)])
    except Exception as e:
        print("error", type(e).__name__)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="needs a limit for files")
def test_full_disk(fmt, tmp_path):
    path = storage.complete_path(tmp_path / "x", fmt)
    result = subprocess.run(
        [sys.executable, "-c", FULL, fmt, path], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert len(result.stdout.splitlines()) == 2, result.stdout  # both are reported
    assert storage.load(path).data["a:b"] == [float(i) for i in range(200)]
    assert os.listdir(tmp_path) == [path.name]


# --- CSV ---------------------------------------------------------------------


def test_csv_can_be_read_by_pandas(tmp_path):
    import pandas as pd

    path = tmp_path / "x.csv"
    columns = [Column("time:time", "Time", "s"), Column("a:b", "Heater", "V")]
    columns += [Column("a:c", "Same"), Column("a:d", "Same")]
    data = {
        "time:time": [1.0, 2.0],
        "a:b": [5.5, None],
        "a:c": ["#1, 2", "x"],
        "a:d": [True, False],
    }
    storage.append("CSV", path, Table(Info("data", columns), data))
    frame = pd.read_csv(path, comment="#")
    assert list(frame) == ["Time [s]", "Heater [V]", "Same (a:c)", "Same (a:d)"]
    assert frame["Heater [V]"][0] == 5.5 and math.isnan(frame["Heater [V]"][1])
    assert list(frame["Same (a:c)"]) == ["#1, 2", "x"]


@pytest.mark.parametrize("rest", ["3.0,4", "3.0", '3.0,"4'])
def test_csv_without_a_line_break_at_the_end(tmp_path, caplog, rest):
    # "4" can be the start of 4.5, if the program was killed
    path = tmp_path / "x.csv"
    storage.append("CSV", path, table({"time:time": [1.0, 2.0], "a:b": [1, 2]}))
    with path.open("a") as file:
        file.write(rest)
    assert storage.load(path).data["a:b"] == [1, 2]
    assert rest in caplog.text
    storage.append("CSV", path, table({"time:time": [5.0], "a:b": [5]}))
    assert storage.load(path).data["a:b"] == [1, 2, 5]


# --- SQLite ------------------------------------------------------------------


def test_sqlite_can_be_read_by_other_programs(tmp_path):
    path = tmp_path / "x.sqlite"
    data = {"time:time": [1.0, 2.0], "psu:V": [5.0, 6.0], "psu:v": ["a", "b"]}
    storage.append("SQLITE", path, table({**data, "psu:ON": [True, False]}))
    with sqlite3.connect(path) as connection:
        rows = connection.execute('SELECT "psu:V", "psu:v 2", "psu:ON" FROM data')
        assert rows.fetchall() == [(5.0, "a", 1), (6.0, "b", 0)]


def test_sqlite_can_be_read_while_it_is_written(tmp_path):
    path = tmp_path / "x.sqlite"
    storage.append("SQLITE", path, table({"time:time": [1.0]}))
    with storage.sqlite.reading(path) as connection:
        assert connection.execute("SELECT count(*) FROM data").fetchone() == (1,)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            connection.execute("DELETE FROM data")


def test_sqlite_file_gets_smaller(tmp_path):
    path = tmp_path / "x.sqlite"
    rows = list(range(20_000))
    storage.append("SQLITE", path, table({**times(rows), "a:b": ["x" * 50] * 20_000}))
    size = path.stat().st_size
    left = storage.sqlite.delete_oldest(path, size // 2)
    assert 9_000 < left < 11_000
    assert path.stat().st_size < 0.65 * size
    first, last = storage.sqlite.time_range(path)
    assert first == 20_000 - left and last == 19_999
    assert storage.sqlite.delete_oldest(path, 10**9) == 0
    assert storage.sqlite.time_range(path) is None


# --- other formats -----------------------------------------------------------


def test_files_from_version_4(tmp_path):
    old = defaultdict(list)
    old.update({"time:time": ["1.5", "2.5"], "psu:V": ["5.0", None]})
    (tmp_path / "x.json").write_text(json.dumps(old, indent=4))
    (tmp_path / "x.pickle").write_bytes(pickle.dumps(old))
    np.save(tmp_path / "x.npy", old)
    for name in ("x.json", "x.pickle", "x.npy"):
        table = storage.load(tmp_path / name)
        assert table.data == {"time:time": [1.5, 2.5], "psu:V": ["5.0", None]}


class Dangerous:
    def __reduce__(self):
        return os.mkdir, ("must_not_exist",)


@pytest.mark.parametrize("fmt", ["PICKLE", "NPY"])
def test_code_in_a_file_is_not_run(tmp_path, monkeypatch, fmt):
    monkeypatch.chdir(tmp_path)
    path = storage.complete_path(tmp_path / "x", fmt)
    with path.open("wb") as file:
        content = {"time:time": [Dangerous()]}
        if fmt == "NPY":
            np.save(file, content)
        else:
            pickle.dump(content, file)
    with pytest.raises(FormatError, match="not allowed"):
        storage.load(path)
    assert not (tmp_path / "must_not_exist").exists()


# --- names of files ----------------------------------------------------------


@pytest.mark.parametrize(
    "name, fmt, expected",
    [
        ("a", "CSV", "a.csv"),
        ("a.csv", "CSV", "a.csv"),
        ("a.CSV", "CSV", "a.CSV"),
        ("a.txt", "CSV", "a.csv"),
        ("a.json", "SQLITE", "a.sqlite"),
        ("a.db", "SQLITE", "a.db"),
        ("run.1", "JSON", "run.1.json"),
    ],
)
def test_complete_path(tmp_path, name, fmt, expected):
    assert storage.complete_path(tmp_path / name, fmt) == tmp_path / expected


def test_format_of():
    assert storage.format_of("a.H5") == "HDF5"
    for name in ("a", "a.txt", "a.xyz"):
        with pytest.raises(FormatError):
            storage.format_of(name)


def test_related_files(tmp_path):
    path = tmp_path / "a.csv"
    days = [storage.daily_path(path, datetime.date(2026, 12, d)) for d in (9, 10)]
    names = ["a.csv", "a-2.csv", "a-10.csv", "ab.csv", "a.json", "a-2026-12-10-2.csv"]
    for file in [*days, *(tmp_path / name for name in names)]:
        file.touch()
    found = [file.name for file in storage.related_files(path, daily=False)]
    assert found == ["a.csv", "a-2.csv", "a-10.csv"]
    found = [file.name for file in storage.related_files(path, daily=True)]
    assert found == ["a-2026-12-09.csv", "a-2026-12-10.csv", "a-2026-12-10-2.csv"]
