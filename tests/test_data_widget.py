"""The table with the data, and the dialogs to save it."""

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox
import pytest

from hardware_control.base.Dataset import Dataset
from hardware_control.base.save_dialog import file_filters, save_datasets
from hardware_control.gui.widgets.data_widget import DataWidget, format_value


@pytest.fixture(scope="module", autouse=True)
def qapp():
    yield QApplication.instance() or QApplication([])


class FakeApp:
    def __init__(self):
        self.data_sets = {}


def dataset(name, rows=3):
    ds = Dataset(name)
    ds.data["time:time"] = [float(i) for i in range(rows)]
    ds.data["psu:V"] = [i / 2 for i in range(rows)]
    return ds


def cells(widget):
    model = widget.model
    return [
        [model.index(row, column).data() for column in range(model.columnCount())]
        for row in range(model.rowCount())
    ]


@pytest.fixture
def widget():
    app = FakeApp()
    app.data_sets["a"] = dataset("a")
    widget = DataWidget(app)
    widget.update_table_timer.stop()
    return widget


def test_table_shows_new_rows(widget):
    assert [row[1] for row in cells(widget)] == ["0", "0.5", "1"]
    data = widget.app.data_sets["a"].data
    data["time:time"].append(3.0)
    data["psu:V"].append(None)
    widget.update_table()
    assert [row[1] for row in cells(widget)] == ["0", "0.5", "1", "no value"]
    header = widget.model.headerData
    assert header(0, Qt.Orientation.Horizontal) == "Time [s]"
    data["psu:I"] = [1, 2, 3, 4]
    widget.update_table()
    assert [row[2] for row in cells(widget)] == ["1", "2", "3", "4"]
    widget.app.data_sets["a"].clear()
    # the table can ask for a row before it knows that it is gone
    assert widget.model.index(0, 0).data() is None
    widget.update_table()
    assert cells(widget) == []


def test_datasets_that_are_added_later(widget):
    widget.app.data_sets["b"] = dataset("b", 1)
    widget.update_table()
    assert widget.dataset_names() == ["a", "b"]
    assert widget.current_dataset == "a"
    widget.dataset_chooser_drop.setCurrentText("b")
    assert len(cells(widget)) == 1


def test_no_datasets_at_the_start():
    widget = DataWidget(FakeApp())
    widget.update_table_timer.stop()
    widget.update_table()
    widget.save_data()
    widget.app.data_sets["a"] = dataset("a")
    widget.update_table()
    assert widget.current_dataset == "a" and len(cells(widget)) == 3


@pytest.mark.parametrize(
    "value, text",
    [
        (None, "no value"),
        (True, "True"),
        (5, "5"),
        (0.1 + 0.2, "0.3"),
        ("", ""),
        (np.zeros((2, 3)), "Array 2 x 3"),
        ([1, 2], "List with 2 items"),
        ({"a": 1}, "Dictionary with 1 items"),
    ],
)
def test_format_value(value, text):
    assert format_value(value) == text


# --- save --------------------------------------------------------------------


class Dialogs:
    """Answer the dialogs, and record what they show."""

    def __init__(self, monkeypatch):
        self.filename, self.filter, self.replace = "", "", True
        self.shown = []
        patch = monkeypatch.setattr
        patch(QFileDialog, "getSaveFileName", lambda *a: (self.filename, self.filter))
        for name in ("question", "critical", "information"):
            patch(QMessageBox, name, self.show(name))

    def show(self, name):
        def function(parent, title, text):
            self.shown.append((name, text))
            buttons = QMessageBox.StandardButton
            return buttons.Yes if self.replace else buttons.No

        return function


@pytest.fixture
def dialogs(monkeypatch):
    return Dialogs(monkeypatch)


def test_cancel_saves_nothing(dialogs, tmp_path):
    assert save_datasets(None, [dataset("a")]) == []
    assert dialogs.shown == []
    assert save_datasets(None, []) == []
    assert "no datasets" in dialogs.shown[0][1]


def test_format_from_the_ending_or_the_filter(dialogs, tmp_path):
    dialogs.filename = str(tmp_path / "x")
    csv = [text for text, name in file_filters().items() if name == "CSV"]
    dialogs.filter = csv[0]
    assert save_datasets(None, [dataset("a")]) == [tmp_path / "x.csv"]
    dialogs.filename = str(tmp_path / "x.json")
    assert save_datasets(None, [dataset("a")]) == [tmp_path / "x.json"]
    for name in ("x.csv", "x.json"):
        assert Dataset.load(tmp_path / name).data["psu:V"] == [0.0, 0.5, 1.0]
    assert dialogs.shown == []


def test_all_datasets_and_files_that_exist(dialogs, tmp_path):
    datasets = [dataset("a"), dataset("b/c")]
    dialogs.filename = str(tmp_path / "x.sqlite")
    files = [tmp_path / "x-a.sqlite", tmp_path / "x-b_c.sqlite"]
    assert save_datasets(None, datasets) == files
    assert Dataset.load(files[1]).name == "b/c"
    before = files[0].read_bytes()
    dialogs.replace = False
    assert save_datasets(None, datasets) == []
    assert files[0].read_bytes() == before
    assert "x-b_c.sqlite" in dialogs.shown[0][1]
    dialogs.replace = True
    assert save_datasets(None, datasets) == files


def test_ask_if_the_ending_was_added(dialogs, tmp_path):
    (tmp_path / "x.csv").write_text("important")
    dialogs.filter = next(t for t, name in file_filters().items() if name == "CSV")
    dialogs.filename = str(tmp_path / "x")
    dialogs.replace = False
    assert save_datasets(None, [dataset("a")]) == []
    assert "x.csv" in dialogs.shown[0][1]
    assert (tmp_path / "x.csv").read_text() == "important"
    # the file dialog has already asked for this one
    dialogs.filename = str(tmp_path / "x.csv")
    assert save_datasets(None, [dataset("a")]) == [tmp_path / "x.csv"]
    assert len(dialogs.shown) == 1


def test_similar_names(dialogs, tmp_path):
    dialogs.filename = str(tmp_path / "x.csv")
    names = ["a b", "a/b", "A_B", "a_b-2"]
    files = save_datasets(None, [dataset(name) for name in names])
    assert [Dataset.load(file).name for file in files] == names
    assert len({file.name.lower() for file in files}) == 4


def test_errors_are_shown(dialogs, tmp_path, caplog):
    dialogs.filename = str(tmp_path / "missing" / "x.csv")
    assert save_datasets(None, [dataset("a")]) == []
    assert dialogs.shown[0][0] == "critical"
    assert "Cannot save" in caplog.text
