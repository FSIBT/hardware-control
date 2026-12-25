"""Datasets keep the latest rows in memory and all others in files."""

from contextlib import closing
import datetime
import logging
import math
import os
import sqlite3
import subprocess
import sys
import threading

import numpy as np
from PyQt6.QtWidgets import QApplication
import pytest

from hardware_control.base import storage
from hardware_control.base.config import ConfigError, history_config
from hardware_control.base.Dataset import Dataset
from hardware_control.base.parameter import Parameter
from hardware_control.base.plot_source import DatasetSource
from hardware_control.base.storage import target
from hardware_control.base.storage.target import History, Target, Writer


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


class FakeApp:
    additional_save_formats = {}
    virtual_instruments = frozenset({"psu"})
    writer = None

    def __init__(self, directory, **settings):
        self.history = History("test", directory, **settings)
        self.value = 0.0
        self.names = {("psu", "V"): "Heater voltage"}
        self.started = 1.0

    def get_instrument_parameter(self, instrument, parameter):
        return self.value

    def get_name(self, instrument, parameter, default):
        return self.names.get((instrument, parameter), default)

    def get_unit(self, instrument, parameter):
        return "V"

    def get_parameter_description(self, instrument, parameter):
        return Parameter(type=float if parameter == "V" else None)

    def get_run_info(self):
        return {"started": self.started, "settings": {"psu": {"V": self.value}}}


@pytest.fixture
def clock(monkeypatch):
    """Rows get the times 1000, 1001, ..."""

    class Clock:
        now = 999.0

        def time(self):
            self.now += 1
            return self.now

    clock = Clock()
    monkeypatch.setitem(Dataset.update_data.__globals__, "time", clock)
    return clock


@pytest.fixture
def app(tmp_path):
    app = FakeApp(tmp_path / "history")
    yield app
    app.history.close()


def create(app, max_rows=10):
    ds = Dataset("my data", app)
    ds.instruments = [("psu", "V", 1)]
    ds.max_rows = max_rows
    return ds


def add(ds, count):
    for _ in range(count):
        ds.app.value += 1.0
        ds.update_data()


def test_older_rows_are_read_from_the_history(app, clock):
    ds = create(app)
    for _ in range(10):
        add(ds, 5)
        ds.write_history()
    assert 10 <= len(ds) <= 15
    assert ds.data["psu:V"][-1] == 50.0
    everything = [float(i) for i in range(1, 51)]
    assert ds.read().data["psu:V"] == everything
    assert list(ds.to_pandas(["time:time", "psu:V"])["psu:V"]) == everything
    part = ds.read(1010, 1012, ["psu:V"])
    assert part.data == {"psu:V": [11.0, 12.0, 13.0]}
    start = datetime.datetime.fromtimestamp(1048)
    assert ds.read(start).data["psu:V"] == [49.0, 50.0]
    # the file knows the names, units and types
    info = storage.load_info(app.history.directory / "my_data.sqlite")
    assert info.dataset == "my data"
    assert [c.label for c in info.columns] == ["Time [s]", "Heater voltage [V]"]
    assert [c.type for c in info.columns] == ["float", "float"]
    assert info.runs[0]["settings"] == {"psu": {"V": 5.0}}


def test_history_of_the_run_before(app, clock):
    ds = create(app)
    add(ds, 5)
    ds.close()
    app.started = 2.0
    ds = create(app)
    add(ds, 2)
    assert ds.read().data["psu:V"] == [6.0, 7.0]  # only this run
    assert ds.read(0).data["psu:V"] == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    assert ds.read(1003, 1005).data["psu:V"] == [4.0, 5.0, 6.0]
    ds.write_history()
    assert len(storage.load_info(app.history.directory / "my_data.sqlite").runs) == 2
    assert ds.read(0).data["psu:V"] == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]


def test_clear_also_deletes_the_history_but_no_file_of_the_user(app, clock, tmp_path):
    ds = create(app)
    ds.start_autosave(1000, "CSV", tmp_path / "x")
    add(ds, 3)
    ds.write_history()
    ds.autosave()
    ds.clear()
    assert len(ds.read(0)) == 0
    add(ds, 2)
    ds.write_history()
    ds.autosave()
    assert ds.read(0).data["psu:V"] == [4.0, 5.0]
    saved = Dataset.load(tmp_path / "x.csv")
    assert saved.data["psu:V"] == [1.0, 2.0, 3.0, 4.0, 5.0]
    assert saved.get_name("psu:V") == "Heater voltage"
    ds.stop_autosave()


def test_rows_stay_in_memory_until_they_are_saved(app, clock, monkeypatch, caplog):
    ds = create(app)
    add(ds, 1)
    ds.write_history()

    def disk_full(*args):
        raise OSError("disk full")

    with monkeypatch.context() as patch, caplog.at_level(logging.INFO):
        patch.setattr(target, "append_rows", disk_full)
        for _ in range(3):
            add(ds, 20)
            ds.write_history()
        assert len(ds) == 60  # only the first row was saved
        assert caplog.text.count("disk full") == 1
    with caplog.at_level(logging.INFO):
        ds.write_history()
    assert "can be saved" in caplog.text
    add(ds, 1)
    assert len(ds) <= 11
    assert len(ds.read()) == 62


def test_large_arrays_need_less_rows(app, clock):
    app.get_run_info = lambda: {"started": 1.0}
    ds = create(app, max_rows=1000)
    ds.max_array_memory = 8 * 100 * 20  # 20 rows
    for i in range(50):
        app.value = np.full(100, float(i))
        ds.update_data()
        ds.write_history()
        assert len(ds) <= 21
    assert len(ds) >= 14
    assert ds._array_memory == 800 * len(ds)
    assert [v[0] for v in ds.read().data["psu:V"]] == list(range(50))
    ds.clear()
    assert ds._array_memory == 0


def test_without_a_history(tmp_path, clock, caplog):
    ds = create(FakeApp(tmp_path / "history", enabled=False))
    add(ds, 100)
    assert len(ds) <= 11
    assert "only keeps the last 10 rows" in caplog.text
    assert len(caplog.records) == 1
    assert not (tmp_path / "history").exists()


def test_history_that_cannot_be_written(tmp_path, clock, caplog):
    (tmp_path / "file").touch()
    ds = create(FakeApp(tmp_path / "file" / "history"))
    add(ds, 3)
    assert "No history" in caplog.text
    assert ds.read().data["psu:V"] == [1.0, 2.0, 3.0]


def test_a_sqlite_file_of_the_user_is_the_history(app, clock, tmp_path):
    ds = create(app)
    add(ds, 5)
    ds.start_autosave(filename=tmp_path / "log")
    assert ds.autosave_timer.interval() == 10_000
    for _ in range(10):
        add(ds, 5)
        ds.autosave()
        ds.write_history()
    assert len(ds) <= 15
    assert len(ds.read()) == 55
    assert len(Dataset.load(tmp_path / "log.sqlite")) == 55
    assert not (app.history.directory / "my_data.sqlite").exists()
    ds.stop_autosave()


@pytest.mark.parametrize("fmt", ["SQLITE", "CSV", "JSON", "PARQUET"])
def test_new_file_every_day(app, clock, tmp_path, fmt):
    if fmt == "PARQUET":
        pytest.importorskip("pyarrow")
    midnight = datetime.datetime(2026, 12, 25).timestamp()
    ds = create(app)
    # for Parquet this is the default
    daily = None if fmt == "PARQUET" else "daily"
    ds.start_autosave(1000, fmt, tmp_path / "log", new_file=daily)
    clock.now = midnight - 3
    add(ds, 5)  # two before midnight
    ds.autosave()
    # the program is started again on the same day
    ds = create(app)
    ds.start_autosave(1000, fmt, tmp_path / "log", new_file=daily)
    add(ds, 2)
    ds.autosave()
    files = sorted(tmp_path.glob("log*"))
    assert [f.stem for f in files] == ["log-2026-12-24", "log-2026-12-25"]
    assert Dataset.load(files[0]).data["psu:V"] == [1.0, 2.0]
    assert Dataset.load(files[1]).data["psu:V"] == [3.0, 4.0, 5.0, 6.0, 7.0]
    if fmt == "SQLITE":
        assert len(ds.read(0)) == 7
    ds.stop_autosave()


def test_autosave_never_replaces_a_file(app, clock, tmp_path):
    for run in range(3):
        ds = create(app)
        ds.start_autosave(1000, "JSON", tmp_path / "x")
        add(ds, 1)
        ds.stop_autosave()
    assert Dataset.load(tmp_path / "x.json").data["psu:V"] == [1.0, 2.0, 3.0]


def test_two_datasets_with_the_same_filename(app, clock, tmp_path):
    for name in ("a", "b"):
        ds = create(app)
        ds.name = name
        ds.start_autosave(filename=tmp_path / "x")
        add(ds, 1)
        ds.stop_autosave()
    assert Dataset.load(tmp_path / "x.sqlite").name == "a"
    assert Dataset.load(tmp_path / "x-2.sqlite").name == "b"


def test_wrong_arguments(app, tmp_path, caplog):
    ds = create(app)
    with pytest.raises(ValueError, match="SQLITE, CSV"):
        ds.start_autosave(file_format="docx")
    with pytest.raises(ValueError, match="daily"):
        ds.start_autosave(new_file="weekly")
    with pytest.raises(ValueError, match="ending"):
        ds.save(tmp_path / "x.docx")
    assert not ds.autosave_enabled
    ds.start_autosave(file_format="txt", filename=tmp_path / "x.txt")
    assert "using CSV" in caplog.text
    with pytest.raises(ValueError, match="autosave uses"):
        ds.save(tmp_path / "x.csv")
    ds.stop_autosave()


def test_format_that_was_added_to_the_app(app, clock, tmp_path):
    saved = []
    app.additional_save_formats = {"mine": lambda ds, name: saved.append(len(ds))}
    ds = create(app)
    ds.start_autosave(1000, "mine", tmp_path / "x")
    add(ds, 2)
    ds.autosave()
    ds.save(tmp_path / "x", "MINE")
    assert saved == [2, 2]
    ds.autosave_enabled = False


def test_arrays_are_copied(app, clock):
    # a driver can use the same memory for the next trace
    ds = create(app)
    app.value = trace = np.zeros(3)
    ds.update_data()
    trace[:] = 1
    ds.update_data()
    assert [v.sum() for v in ds.data["psu:V"]] == [0, 3]


def test_save_with_older_rows(app, clock, tmp_path):
    ds = create(app)
    add(ds, 20)
    ds.write_history()
    add(ds, 20)
    assert len(ds) < 40
    for fmt in ("sqlite", "csv", "json"):
        ds.save(tmp_path / f"x.{fmt}")
        loaded = Dataset.load(tmp_path / f"x.{fmt}", start=1005)
        assert loaded.data["psu:V"] == [float(i) for i in range(6, 41)]


def loaded(path):
    return Dataset.load(path).data["psu:V"]


def test_autosave_again_does_not_write_rows_twice(app, clock, tmp_path):
    ds = create(app)
    add(ds, 3)
    for name in ("x", "x", "other", "x.csv"):
        ds.start_autosave(1000, "CSV", tmp_path / name)
        add(ds, 1)
    ds.stop_autosave()
    # also what was recorded in between
    assert loaded(tmp_path / "x.csv") == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    # a file that was deleted starts again
    (tmp_path / "x.csv").unlink()
    ds.start_autosave(1000, "CSV", tmp_path / "x")
    ds.stop_autosave()
    assert loaded(tmp_path / "x.csv") == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]


@pytest.mark.parametrize("fmt", ["sqlite", "csv"])
def test_clear_and_stop_write_the_last_rows(app, clock, tmp_path, fmt):
    app.writer = Writer()
    go_on = threading.Event()
    ds = create(app)
    ds.start_autosave(1000, fmt, tmp_path / "x")
    add(ds, 2)
    app.writer.run(lambda: go_on.wait(5))
    ds.autosave()  # the thread is busy with this for a while
    add(ds, 2)
    ds.clear()
    add(ds, 2)
    ds.autosave()
    add(ds, 1)
    ds.start_autosave(1000, fmt, tmp_path / "y")
    add(ds, 1)
    ds.stop_autosave()
    go_on.set()
    app.writer.close()
    assert loaded(tmp_path / f"x.{fmt}") == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    assert loaded(tmp_path / f"y.{fmt}") == [5.0, 6.0, 7.0, 8.0]
    assert ds.read().data["psu:V"] == [5.0, 6.0, 7.0, 8.0]


def test_last_rows_are_written_once_this_is_possible(
    app, clock, tmp_path, monkeypatch, caplog
):
    def disk_full(*args):
        raise OSError("disk full")

    ds = create(app)
    ds.start_autosave(1000, "CSV", tmp_path / "x")
    with monkeypatch.context() as patch:
        patch.setattr(target, "append_rows", disk_full)
        add(ds, 3)
        ds.clear()
        add(ds, 1)
        ds.stop_autosave()
        assert [t.error for t in ds.targets if t.error]  # for the status bar
        ds.write_history()
        ds.close()
        assert "The last 4 rows" in caplog.text
    ds.write_history()  # from a timer
    assert loaded(tmp_path / "x.csv") == [1.0, 2.0, 3.0, 4.0]
    assert not [t.error for t in ds.targets if t.error]


def test_older_rows_from_several_files(app, clock, tmp_path):
    ds = create(app)
    add(ds, 5)
    ds.close()
    app.started = 2.0
    ds = create(app)

    def record(count):
        for _ in range(count):
            add(ds, 1)
            ds.autosave()
            ds.write_history()

    record(30)  # in the history of the App
    ds.start_autosave(1000, filename=tmp_path / "a")
    record(30)
    ds.start_autosave(1000, filename=tmp_path / "b", new_file="daily")
    record(30)
    ds.stop_autosave()
    record(30)  # in the history again
    assert len(ds) < 20
    everything = [float(i) for i in range(6, 126)]
    assert ds.read().data["psu:V"] == everything
    assert ds.read(0).data["psu:V"] == [1.0, 2.0, 3.0, 4.0, 5.0, *everything]
    assert ds.read(1019, 1021).data["psu:V"] == [20.0, 21.0, 22.0]
    ds.save(tmp_path / "all.csv")
    assert loaded(tmp_path / "all.csv") == everything
    for seconds, first in ((None, 6), (math.inf, 1)):
        series = DatasetSource(ds).request(["psu:V"], seconds=seconds)()["psu:V"]
        values = series.values[np.isfinite(series.values)]
        assert values.tolist() == [float(i) for i in range(first, 126)]


@pytest.mark.parametrize("back", [15, 1000])
def test_clock_that_is_set_back(app, clock, tmp_path, back):
    ds = create(app)
    for _ in range(3):
        for _ in range(20):
            add(ds, 1)
            ds.write_history()
        clock.now -= back
    everything = [float(i) for i in range(1, 61)]
    assert ds.read().data["psu:V"] == everything
    ds.save(tmp_path / "x.csv")
    assert loaded(tmp_path / "x.csv") == everything
    series = DatasetSource(ds).request(["psu:V"])()["psu:V"]
    assert sorted(series.values[np.isfinite(series.values)]) == everything
    assert np.all(np.diff(series.times) >= 0)


def test_rows_after_all_of_the_history_was_deleted(app, clock):
    ds = create(app)
    for _ in range(30):
        add(ds, 1)
        ds.write_history()
    storage.sqlite.delete_all(app.history.directory / "my_data.sqlite")
    for _ in range(30):
        add(ds, 1)
        ds.write_history()
    # the numbers in the file start again
    assert ds.read().data["psu:V"] == [float(i) for i in range(31, 61)]


def test_column_that_was_added_later(app, clock, tmp_path):
    ds = create(app)
    for _ in range(20):
        add(ds, 1)
        ds.write_history()
    ds.instruments.append(("psu", "I", 1))
    add(ds, 1)
    for fmt in ("csv", "sqlite", "json"):
        ds.save(tmp_path / f"x.{fmt}")
        found = Dataset.load(tmp_path / f"x.{fmt}").data
        assert found["psu:V"] == [float(i) for i in range(1, 22)]
        assert found["psu:I"] == [None] * 20 + [21.0]


# --- files of the history ----------------------------------------------------


def test_size_is_limited(tmp_path, clock):
    app = FakeApp(tmp_path, max_total_mb=1)
    old, new = create(app), create(app)
    old.name, new.name = "old", "new"
    old.instruments = new.instruments = [("psu", "TEXT", 1)]
    app.get_instrument_parameter = lambda *args: "x" * 1000
    for ds in (old, new):
        for _ in range(8):
            for _ in range(100):
                ds.update_data()
            ds.write_history()
            size = sum(f.stat().st_size for f in app.history.directory.glob("*.sqlite"))
            assert size <= 1_100_000
    # the oldest rows are gone, and nothing else
    assert 0 < len(old.read(0)) < 300
    assert len(new.read(0)) == 800
    app.history.close()


def test_files_of_a_newer_version_are_kept(tmp_path):
    history = History("test", tmp_path, max_total_mb=0.05)
    info = storage.Info("x", [storage.Column("time:time"), storage.Column("a:b")])
    for name, first in (("newer", 0.0), ("mine", 100.0)):
        for i in range(10):
            data = {"time:time": [first + i], "a:b": ["x" * 10_000]}
            path = history.directory / f"{name}.sqlite"
            storage.append("SQLITE", path, storage.Table(info, data))
    newer = history.directory / "newer.sqlite"
    with closing(sqlite3.connect(newer)) as connection:
        connection.execute("PRAGMA user_version = 2")
    content = newer.read_bytes()
    history.limit_size()
    assert newer.read_bytes() == content
    assert 0 < len(storage.load(history.directory / "mine.sqlite")) < 10
    history.close()


def test_same_program_twice(tmp_path):
    first, second = History("test", tmp_path), History("test", tmp_path)
    assert first.directory.name == "test"
    assert second.directory.name == "test-2"
    first.close()
    third = History("test", tmp_path)
    assert third.directory.name == "test"
    second.close()
    third.close()


def test_directory_of_a_killed_program_is_used_again(tmp_path):
    code = (
        "import os, sys; from pathlib import Path;"
        "from hardware_control.base.storage.target import History;"
        "h = History('test', Path(sys.argv[1])); assert h.directory.name == 'test';"
        "os._exit(9)"
    )
    subprocess.run([sys.executable, "-c", code, tmp_path], check=False)
    assert (tmp_path / "test" / "lock").exists()
    history = History("test", tmp_path)
    assert history.directory.name == "test"
    history.close()


def test_configuration(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "hardware_control.base.config.config_directory", lambda: tmp_path
    )
    assert history_config("test") == {}
    file = tmp_path / "test.toml"
    file.write_text('[history]\ndirectory = "/data"\nmax_total_mb = 5\nenabled = false')
    assert str(history_config("test").pop("directory")) == os.path.abspath("/data")
    for wrong in ("enabled = 1", "max_total_mb = -1", "size = 3", 'directory = "a"'):
        file.write_text(f"[history]\n{wrong}")
        with pytest.raises(ConfigError, match=r"\[history\]"):
            history_config("test")


# --- the thread --------------------------------------------------------------


def test_writer_runs_jobs_in_order_and_survives_errors(caplog):
    writer, done = Writer(), []
    go_on = threading.Event()
    writer.run(lambda: (go_on.wait(5), done.append(threading.current_thread().name)))
    writer.run(lambda: 1 / 0)
    writer.run(lambda: done.append(2))
    assert done == []
    assert not writer.wait(0.05)
    go_on.set()
    writer.close()
    assert done == ["dataset writer", 2]
    assert "ZeroDivisionError" in caplog.text


def test_no_row_is_written_twice(app, clock, tmp_path):
    app.writer = Writer()
    go_on = threading.Event()
    app.writer.run(lambda: go_on.wait(5))
    ds = create(app)
    add(ds, 3)
    ds.write_history()
    add(ds, 3)
    ds.write_history()  # the first rows are not written yet
    assert ds.read(0).data["psu:V"] == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    go_on.set()
    app.writer.wait()
    ds.close()
    app.writer.close()
    saved = storage.load(app.history.directory / "my_data.sqlite")
    assert saved.data["psu:V"] == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]


def test_part_of_the_days_is_saved_if_the_disk_gets_full(tmp_path, monkeypatch):
    midnight = datetime.datetime(2026, 12, 25).timestamp()
    data = {"time:time": [midnight - 1, midnight, midnight + 1]}
    table = storage.Table(storage.Info("x", [storage.Column("time:time")]), data)
    t = Target("CSV", tmp_path / "x", daily=True)
    real, calls = target.append_rows, []

    def second_fails(*args):
        calls.append(args)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(*args)

    monkeypatch.setattr(target, "append_rows", second_fails)
    t.write(table, 0)
    assert t.next_row == 1 and t.error
    t.write(table.part(1, 3), 1)
    assert t.next_row == 3 and t.error is None
    lengths = [len(storage.load(f)) for f in sorted(tmp_path.iterdir())]
    assert lengths == [1, 2]


# --- with the real App -------------------------------------------------------

PROGRAM = """
import os, sys, time
from PyQt6.QtCore import QTimer
import hardware_control as hc
from hardware_control.base.storage import target

directory, end = sys.argv[1:]
target.user_data_dir = lambda *args: directory
app = hc.App(app_name="test program")
app.add_virtual_instrument("sim", ["n"])
app.set_name("sim", "n", "Number")
ds = hc.Dataset("numbers", app)
app.add_dataset(ds)
ds.track_instrument("sim", "n")

count = 0
def add():
    global count
    count += 1
    app.update_virtual_instrument_parameter("sim", "n", count)
    ds.update_data()
    if count == 1:
        ds.history_timer.setInterval(200)
    print(count, flush=True)

timer = QTimer()
timer.timeout.connect(add)
timer.start(10)
if end == "kill":
    QTimer.singleShot(1500, lambda: os.kill(os.getpid(), 9))
else:
    QTimer.singleShot(500, lambda: (timer.stop(), app.close()))
    QTimer.singleShot(600, app.quit)
app.exec()
"""


@pytest.mark.skipif(sys.platform == "win32", reason="needs kill -9")
@pytest.mark.parametrize("end, lost", [("kill", 45), ("close", 0)])
def test_real_app(tmp_path, end, lost):
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM, tmp_path, end],
        capture_output=True,
        text=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        timeout=30,
    )
    assert result.returncode == (-9 if end == "kill" else 0), result.stderr
    table = storage.load(tmp_path / "history" / "test_program" / "numbers.sqlite")
    values = table.data["sim:n"]
    count = int(result.stdout.split()[-1])
    assert values == list(range(1, len(values) + 1))
    assert count - lost <= len(values) <= count
    assert table.info.columns[1].label == "Number"
    assert table.info.runs[0]["program"]
