"""Tests for hc-data-browser."""

import datetime
import os
import subprocess
import sys
import time

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox
import pytest

from hardware_control.base import storage
from hardware_control.base.plot_source import FileSource, FilesSource
from hardware_control.base.storage import TIME, Column, Info, Table
from hardware_control.gui import data_browser
from hardware_control.gui.data_browser import (
    MAX_LINES,
    DataBrowser,
    FileData,
    find_files,
    group_files,
)

T0 = 1735000000.0
ENDINGS = {
    "SQLITE": "sqlite",
    "CSV": "csv",
    "HDF5": "h5",
    "PARQUET": "parquet",
    "JSON": "json",
    "PICKLE": "pkl",
    "NPY": "npy",
}
COLUMNS = [
    Column(TIME, "time", "s", "float"),
    Column("a:ONLINE", type="bool"),
    Column("a:v", "Voltage", "V", "float"),
    Column("a:i", "Current", "A", "float"),
]


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


@pytest.fixture
def browsers():
    """Create browsers, and delete them after the test."""
    created = []

    def create(*paths):
        browser = DataBrowser(paths)
        created.append(browser)
        browser.show()
        return browser

    yield create
    for browser in created:
        browser.close()
        browser.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def make_table(values, start=T0, name="Oven", columns=COLUMNS):
    data = {
        TIME: [start + i for i in range(len(values))],
        "a:ONLINE": [True] * len(values),
        "a:v": list(values),
        "a:i": [value / 10 for value in values],
    }
    data = {column.key: data.get(column.key, list(values)) for column in columns}
    return Table(Info(name, columns, [{"started": start}]), data)


def save(path, values=(1.0, 2.0, 3.0), **kwargs):
    storage.append(storage.format_of(path), path, make_table(values, **kwargs))
    return path


def wait_until(condition, timeout=5):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "it did not happen in time"
        QApplication.processEvents()
        time.sleep(0.005)


def shown(browser, key="a:v"):
    """Return the values of a line in the visible tab."""
    series = browser.current.plot._data.get(key)
    return None if series is None else series.values.tolist()


def names(browser):
    return [browser.tabs.tabText(i) for i in range(browser.tabs.count())]


def item(browser, key):
    entries = browser.current.list
    for i in range(entries.count()):
        if entries.item(i).data(Qt.ItemDataRole.UserRole) == key:
            return entries.item(i)
    raise KeyError(key)


class TestFiles:
    def test_directory(self, tmp_path):
        path = save(tmp_path / "a.sqlite")
        (tmp_path / "notes.txt").write_text("hello")
        (tmp_path / "sub.csv").mkdir()
        assert find_files([tmp_path, path]) == ([path], {})

    def test_problems(self, tmp_path):
        files, problems = find_files([tmp_path, tmp_path / "x.sqlite"])
        assert files == []
        assert "no files" in problems[tmp_path]
        assert problems[tmp_path / "x.sqlite"] == "does not exist"

    def test_groups(self, tmp_path):
        for name, dataset in [
            ("oven-2026-12-24.sqlite", "Oven"),
            ("oven-2026-12-23.sqlite", "Oven"),
            ("oven-2026-12-23-2.sqlite", "Oven"),
            ("oven-2026-12-25.sqlite", "Other"),
            ("oven.csv", "Oven"),
            ("run-1.csv", "Oven"),
            ("run-2.csv", "Oven"),
        ]:
            save(tmp_path / name, name=dataset)
        files, _ = find_files([tmp_path])
        groups = group_files(FileSource(file) for file in files)
        assert {name: len(group) for name, group in groups.items()} == {
            "oven": 3,
            "oven.sqlite": 1,
            "oven.csv": 1,
            "run-1": 1,
            "run-2": 1,
        }


class TestSource:
    @pytest.fixture(params=["sqlite", "csv"])
    def source(self, request, tmp_path):
        ending = request.param
        extra = [*COLUMNS, Column("a:new", "New", "K", "float")]
        files = [
            save(tmp_path / f"x-2024-12-24.{ending}", (1.0, 2.0)),
            save(
                tmp_path / f"x-2024-12-25.{ending}",
                (3.0, 4.0),
                start=T0 + 100,
                columns=extra,
            ),
        ]
        return FilesSource(FileSource(file) for file in files)

    def get(self, source, keys=("a:v",), *args, **kwargs):
        series = source.request(keys, *args, **kwargs)()
        return {
            key: s.values[s.values == s.values].tolist() for key, s in series.items()
        }

    def test_all(self, source):
        assert source.time_range() == (T0, T0 + 101)
        assert self.get(source, ["a:v", "a:new"]) == {
            "a:v": [1, 2, 3, 4],
            "a:new": [3, 4],
        }
        assert [c.key for c in source.channels()][-1] == "a:new"

    def test_part(self, source):
        # a plot also gets the next point on both sides, if it is in the same file
        assert self.get(source, start=T0 + 100, end=T0 + 200) == {"a:v": [3, 4]}

    def test_last_seconds(self, source):
        assert self.get(source, seconds=50) == {"a:v": [3, 4]}

    def test_a_file_that_disappears_does_not_stop_the_others(self, source, caplog):
        source.paths[0].unlink()
        assert self.get(source) == {"a:v": [3, 4]}
        assert "Cannot read" in caplog.text

    def test_not_too_many_points(self, tmp_path):
        files = []
        for day in range(5):
            start = T0 + day * 86400
            path = tmp_path / f"y-2024-12-{day + 10}.sqlite"
            files.append(save(path, [float(i % 7) for i in range(500)], start=start))
        source = FilesSource(FileSource(file) for file in files)
        series = source.request(["a:v"], max_points=50)()["a:v"]
        assert len(series) <= 120
        assert not series.complete


class TestBrowser:
    @pytest.mark.parametrize("file_format", ENDINGS)
    def test_all_formats(self, tmp_path, browsers, file_format):
        if file_format == "HDF5":
            pytest.importorskip("h5py")
        if file_format == "PARQUET":
            pytest.importorskip("pyarrow")
        path = save(tmp_path / f"data.{ENDINGS[file_format]}")
        browser = browsers(path)
        assert names(browser) == ["data", "Python"]
        wait_until(lambda: shown(browser) == [1, 2, 3])
        assert browser.problem_button.state == "ok"
        browser.grab()

    def test_without_files(self, browsers):
        browser = browsers()
        assert names(browser) == ["Data", "Python"]
        assert browser.current is None
        assert not browser.export_action.isEnabled()

    def test_damaged_file(self, tmp_path, browsers):
        save(tmp_path / "good.sqlite")
        (tmp_path / "bad.sqlite").write_bytes(b"no database" * 100)
        (tmp_path / "settings.json").write_text('{"a": 1}')
        browser = browsers(tmp_path)
        assert names(browser) == ["good", "Python"]
        assert browser.problem_button.state == "warning"
        assert browser.problem_button.text() == "1 file, 2 not opened"
        details = browser.problem_button.toolTip()
        assert "settings.json: is not a dataset" in details
        wait_until(lambda: shown(browser) == [1, 2, 3])

    def test_missing_package(self, tmp_path, browsers, monkeypatch):
        def fail(path):
            raise ImportError("h5py is missing")

        monkeypatch.setattr(data_browser, "FileSource", fail)
        browser = browsers(save(tmp_path / "x.sqlite"))
        assert "h5py is missing" in browser.problem_button.toolTip()

    def test_new_rows_and_columns_while_a_program_writes(self, tmp_path, browsers):
        path = save(tmp_path / "x.sqlite")
        browser = browsers(path)
        wait_until(lambda: shown(browser) == [1, 2, 3])
        extra = [*COLUMNS, Column("a:new", "New", "K", "float")]
        save(path, (4.0,), start=T0 + 10, columns=extra)
        wait_until(lambda: 4 in (shown(browser) or []))
        # a new column is in the list, but not shown
        wait_until(lambda: item(browser, "a:new"))
        assert item(browser, "a:new").checkState() == Qt.CheckState.Unchecked

    def test_new_day(self, tmp_path, browsers):
        day = datetime.date(2024, 12, 24)
        save(storage.daily_path(tmp_path / "x.sqlite", day))
        browser = browsers(tmp_path)
        wait_until(lambda: shown(browser) == [1, 2, 3])
        item(browser, "a:i").setCheckState(Qt.CheckState.Unchecked)
        tab = browser.current
        day += datetime.timedelta(days=1)
        save(storage.daily_path(tmp_path / "x.sqlite", day), (5.0,), start=T0 + 86400)
        save(tmp_path / "later.csv")
        browser.reload()
        assert names(browser) == ["later", "x", "Python"]
        assert browser.current is tab  # with the lines the user selected
        assert item(browser, "a:i").checkState() == Qt.CheckState.Unchecked
        wait_until(lambda: 5 in (shown(browser) or []))

    def test_removed_file(self, tmp_path, browsers):
        path = save(tmp_path / "x.sqlite")
        browser = browsers(tmp_path)
        path.unlink()
        browser.reload()
        assert names(browser) == ["Data", "Python"]
        save(path)
        browser.reload()
        assert names(browser) == ["x", "Python"]

    def test_first_lines(self, tmp_path, browsers):
        columns = [*COLUMNS[:2], *(Column(f"a:{i}", type="float") for i in range(20))]
        browser = browsers(save(tmp_path / "x.sqlite", columns=columns))
        enabled = [k for k, on in browser.current.plot.data_enabled.items() if on]
        assert enabled == [f"a:{i}" for i in range(MAX_LINES)]

    def test_axis_for_the_second_unit(self, tmp_path, browsers):
        browser = browsers(save(tmp_path / "x.sqlite"))

        def axes():
            return {c.key: c.axis for c in browser.current.source.channels()}

        assert (axes()["a:v"], axes()["a:i"]) == (1, 2)
        item(browser, "a:v").setCheckState(Qt.CheckState.Unchecked)
        assert axes()["a:i"] == 1
        wait_until(lambda: shown(browser) is None and shown(browser, "a:i"))

    def test_export(self, tmp_path, browsers, monkeypatch):
        values = [float(i) for i in range(100)]
        source = save(tmp_path / "x.sqlite", values)
        browser = browsers(source)
        wait_until(lambda: shown(browser) == values)
        item(browser, "a:i").setCheckState(Qt.CheckState.Unchecked)
        browser.current.plot.axes.set_xlim(
            browser.current.plot.canvas._days(T0 + 9.5),
            browser.current.plot.canvas._days(T0 + 12.5),
        )
        out = tmp_path / "part"
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *args: (str(out), "")
        )
        browser.ask_for_export()
        wait_until(lambda: "Exported" in browser.statusBar().currentMessage())
        table = storage.load(tmp_path / "part.csv")
        assert table.data == {TIME: [T0 + 10, T0 + 11, T0 + 12], "a:v": [10, 11, 12]}
        assert table.info.columns[1].label == "Voltage [V]"

        # the ending was added, so the file dialog could not ask
        answers = []
        monkeypatch.setattr(
            QMessageBox,
            "question",
            lambda *args: answers.append(args) or QMessageBox.StandardButton.No,
        )
        (tmp_path / "part.csv").write_text("important")
        browser.ask_for_export()
        assert "part.csv" in answers[0][2]
        assert (tmp_path / "part.csv").read_text() == "important"

        # never the file itself
        monkeypatch.setattr(
            QFileDialog, "getSaveFileName", lambda *args: (str(source), "")
        )
        browser.ask_for_export()
        assert "would replace" in browser.statusBar().currentMessage()

    def test_export_of_files_with_different_columns(self, tmp_path, browsers):
        extra = [*COLUMNS, Column("a:new", "New", "K", "float")]
        save(tmp_path / "x-2024-12-24.csv", (1.0,))
        save(tmp_path / "x-2024-12-25.csv", (2.0,), start=T0 + 100, columns=extra)
        browser = browsers(tmp_path)
        messages = []
        browser.current.exported.connect(messages.append)
        browser.current.export(tmp_path / "all.csv")
        wait_until(lambda: messages)
        assert "Exported" in messages[0]
        assert storage.load(tmp_path / "all.csv").data["a:new"] == [None, 2.0]


def test_data_for_python(tmp_path):
    path = save(tmp_path / "x.csv")
    data = FileData(lambda: {"x": FilesSource([FileSource(path)])})
    assert list(data) == ["x"]
    assert data["x"]["a:v"].tolist() == [1, 2, 3]
    assert data["x"].index[0].timestamp() == T0
    assert "x     1" in repr(data)
    with pytest.raises(KeyError, match="no data 'y'"):
        data["y"]


def run(*arguments):
    return subprocess.run(
        [sys.executable, "-m", "hardware_control.cli.hc_data_browser", *arguments],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_program(tmp_path):
    result = run("--help")
    assert result.returncode == 0
    assert "hc-data-browser oven.sqlite" in result.stdout
    result = run(str(tmp_path / "missing.sqlite"))
    assert result.returncode == 1
    assert "does not exist" in result.stderr
