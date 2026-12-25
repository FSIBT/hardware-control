"""Look at saved data, without the program that recorded it and without instruments.

.. image:: /images/data_browser.png
"""

from collections.abc import Callable, Iterable, Iterator
import datetime
import logging
import math
from pathlib import Path
import re
import sqlite3
import threading

from PyQt6.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (
    QFileDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..base import storage
from ..base.Dataset import Dataset
from ..base.plot_source import FileSource, FilesSource
from ..base.save_dialog import confirm_replace
from ..base.status_button import StatusButton
from ..base.storage import TIME, Table
from .widgets.interactive import DataAccess, make_text_table, with_times
from .widgets.plot import PlotTool

logger = logging.getLogger(__name__)

# more lines than this are not shown until the user selects them
MAX_LINES = 8

HINT = "Open a file or a directory with saved data in the File menu"

# the name of a file that Dataset.start_autosave(new_file="daily") writes
DAILY = re.compile(r"(?P<stem>.+)-\d{4}-\d\d-\d\d(-\d+)?")

# what can go wrong with a file: damaged, gone, in use, or a package is missing
FILE_ERRORS = (ValueError, OSError, ImportError, sqlite3.Error)


def find_files(paths: Iterable[str | Path]) -> tuple[list[Path], dict[Path, str]]:
    """Return the files that can have data, and what is wrong with the other paths."""
    files, problems = [], {}
    for path in dict.fromkeys(Path(path).expanduser().absolute() for path in paths):
        if path.is_dir():
            try:
                found = sorted(f for f in path.iterdir() if has_known_ending(f))
            except OSError as e:
                problems[path] = str(e)
                continue
            if not found:
                problems[path] = "there are no files with data in this directory"
            files += found
        elif path.exists():
            files.append(path)
        else:
            problems[path] = "does not exist"
    return list(dict.fromkeys(files)), problems


def has_known_ending(path: Path) -> bool:
    """Return True for a file in one of the formats of a dataset."""
    try:
        storage.format_of(path)
    except storage.FormatError:
        return False
    return path.is_file() and not path.name.startswith(".")


def group_files(sources: Iterable[FileSource]) -> dict[str, list[FileSource]]:
    """Put the daily files of a dataset together, and give each group a short name."""
    groups: dict[tuple, list[FileSource]] = {}
    for source in sources:
        path = source.path
        match = DAILY.fullmatch(path.stem)
        # another dataset in a file of the same name has its own group
        key = (
            (path.parent, match["stem"], path.suffix, source.info.dataset)
            if match
            else (path,)
        )
        groups.setdefault(key, []).append(source)
    named: dict[str, list[FileSource]] = {}
    for key, group in groups.items():
        path = group[0].path
        stem = path.stem if len(key) == 1 else key[1]
        names = [stem, f"{stem}{path.suffix}", str(path)]
        name = next(name for name in names if name not in named)
        named[name] = sorted(group, key=lambda source: source.path.name)
    return named


class _Plot(PlotTool):
    """A plot that tells when it was drawn."""

    drawn = pyqtSignal()

    def draw(self) -> None:
        super().draw()
        self.drawn.emit()


class DataTab(QWidget):
    """The plot of one dataset with a list of its channels.

    Parameters
    ----------
    source
        The file, or the files of each day
    """

    exported = pyqtSignal(str)

    def __init__(self, source: FilesSource) -> None:
        super().__init__()
        self.source = source
        self.plot = _Plot(None, source=source, time_zone=None)
        self.plot.set_source(source)
        self.plot.data_button.hide()  # there is a list for this
        self.plot.drawn.connect(self.update_list)

        self.list = QListWidget()
        self.list.setMaximumWidth(400)
        self.list.itemChanged.connect(self._item_changed)

        splitter = QSplitter()
        splitter.addWidget(self.list)
        splitter.addWidget(self.plot)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([200, 800])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(splitter)

        self._select_first()
        self.update_list()

    def _select_first(self) -> None:
        """Show the first few lines, but not if an instrument was online."""
        enabled = self.plot.data_enabled
        types = {column.key: column.type for column in self.source.columns()}
        numbers = [key for key in enabled if types.get(key) not in ("bool", "str")]
        first = set((numbers or list(enabled))[:MAX_LINES])
        for key in enabled:
            enabled[key] = key in first
        self._choose_axes()

    def set_source(self, source: FilesSource) -> None:
        """Use other files, e.g. with a new day, and keep what is shown."""
        source.right_unit = self.source.right_unit
        self.source = self.plot.source = source
        self.plot.refresh()
        self.update_list()

    def update_list(self) -> None:
        """Show the channels; a file can get more of them."""
        channels = self.source.channels()
        enabled = self.plot.data_enabled
        rows = [
            (c.key, c.label, bool(enabled.setdefault(c.key, False))) for c in channels
        ]
        items = [self.list.item(i) for i in range(self.list.count())]
        if rows == [
            (i.data(Qt.ItemDataRole.UserRole), i.text(), checked(i)) for i in items
        ]:
            return
        with QSignalBlocker(self.list):
            self.list.clear()
            for key, label, is_enabled in rows:
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, key)
                item.setToolTip(key)
                state = Qt.CheckState.Checked if is_enabled else Qt.CheckState.Unchecked
                item.setCheckState(state)
                self.list.addItem(item)

    def _item_changed(self, item: QListWidgetItem) -> None:
        self.plot.data_enabled[item.data(Qt.ItemDataRole.UserRole)] = checked(item)
        self._choose_axes()
        self.plot.refresh()

    def _choose_axes(self) -> None:
        """Give the second unit its own axis, if there are two."""
        enabled = self.plot.data_enabled
        shown = [c for c in self.source.channels() if enabled.get(c.key)]
        units = list(dict.fromkeys(c.unit for c in shown))
        self.source.right_unit = units[1] if len(units) == 2 else None

    def visible_times(self) -> tuple[float | None, float | None]:
        """Return the times that the plot shows, None for everything."""
        if self.plot.autoscale_X and self.plot.time_range in (None, math.inf):
            return None, None
        return self.plot.canvas.x_range()

    def export(self, filename: str | Path) -> None:
        """Save the visible lines and times in a file, in the format of its ending.

        This runs in a thread. The signal ``exported`` has the result as a text.
        """
        filename = Path(filename)
        file_format = storage.format_of(filename)
        if filename.resolve() in [path.resolve() for path in self.source.paths]:
            raise ValueError("this would replace the file with the data")
        source, times = self.source, self.visible_times()
        keys = [key for key, enabled in self.plot.data_enabled.items() if enabled]
        tables = read_tables(source, *times, keys)

        def run() -> None:
            try:
                storage.save(file_format, filename, tables)
                message = f"Exported to {filename}"
            except Exception as e:
                logger.exception(f"Cannot export to {filename}")
                message = f"Cannot export to {filename}: {e}"
            try:
                self.exported.emit(message)
            except RuntimeError:
                pass  # the tab was closed

        # not a daemon: the file is complete if the window is closed in between
        threading.Thread(target=run, name="export").start()


def checked(item: QListWidgetItem) -> bool:
    """Return True if the user wants to see this line."""
    return item.checkState() == Qt.CheckState.Checked


def read_tables(
    source: FilesSource,
    start: float | None = None,
    end: float | None = None,
    keys: Iterable[str] | None = None,
) -> Iterator[Table]:
    """Return the rows of all files in parts, all with the same columns."""
    wanted = None if keys is None else {TIME, *keys}
    columns = [c for c in source.columns() if wanted is None or c.key in wanted]
    names = [column.key for column in columns]
    is_first = True
    for path in source.paths:
        if storage.format_of(path) == "SQLITE":
            parts = storage.FORMATS["SQLITE"].read_parts(path, start, end, names)
        else:
            parts = [storage.load(path, start, end, names)]
        for table in parts:
            if not len(table) and not is_first:
                continue
            is_first = False
            data = {key: table.data.get(key, [None] * len(table)) for key in names}
            info = storage.Info(source.name, columns, table.info.runs)
            yield Table(info, data)


class FileData(DataAccess):
    """The open files for ``data`` and ``plot`` in the Python tab."""

    _what = "data"

    def __init__(self, sources: Callable[[], dict[str, FilesSource]]) -> None:
        self._sources = sources

    def __iter__(self) -> Iterator[str]:
        return iter(self._sources())

    def __getitem__(self, name: str):
        """Read everything."""
        self._check(name)
        source = self._sources()[name]
        table = storage.merge_tables(read_tables(source))
        dataset = Dataset(source.name)
        dataset.data.update(table.data)
        return with_times(dataset.to_pandas(cleanup=False))

    def source(self, name: str) -> FilesSource:
        self._check(name)
        return self._sources()[name]

    def __repr__(self) -> str:
        if not len(self):
            return "No files are open"
        rows = []
        for name, source in self._sources().items():
            times = source.time_range()
            first, last = ("–", "–") if times is None else map(format_time, times)
            rows.append([name, str(len(source.paths)), first, last])
        return make_text_table(["Data", "Files", "From", "To"], rows)


def format_time(seconds: float) -> str:
    """Return the local date and time."""
    return f"{datetime.datetime.fromtimestamp(seconds):%Y-%m-%d %H:%M:%S}"


class LazyTab(QWidget):
    """Create the content of a tab when it is shown the first time."""

    def __init__(self, create: Callable[[], QWidget]) -> None:
        super().__init__()
        self._create = create
        self.content: QWidget | None = None
        QVBoxLayout(self).setContentsMargins(0, 0, 0, 0)

    def showEvent(self, event) -> None:
        """Called by Qt."""
        self.load()
        super().showEvent(event)

    def load(self) -> QWidget:
        """Return the content, and create it if needed."""
        if self.content is None:
            self.content = self._create()
            self.layout().addWidget(self.content)
        return self.content


class DataBrowser(QMainWindow):
    """A window with a tab for each dataset, and one with Python.

    Files are only read, and can be written to by another program at the same time.

    Parameters
    ----------
    paths
        Files and directories
    """

    def __init__(self, paths: Iterable[str | Path] = ()) -> None:
        super().__init__()
        self.paths: list[Path] = []
        self.sources: dict[str, FilesSource] = {}
        self.problems: dict[Path, str] = {}

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.setCentralWidget(self.tabs)
        self.hint = QLabel(HINT)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.python = LazyTab(self._create_console)
        self.tabs.addTab(self.hint, "Data")
        self.tabs.addTab(self.python, "Python")

        self.times = QLabel()
        self.problem_button = StatusButton("Files", interval=0)
        self.statusBar().addPermanentWidget(self.times)
        self.statusBar().addPermanentWidget(self.problem_button)

        menu = self.menuBar().addMenu("&File")
        self._add_action(menu, "&Open files...", "Ctrl+O", self.ask_for_files)
        self._add_action(menu, "Open &directory...", "Ctrl+D", self.ask_for_directory)
        self._add_action(menu, "&Reload", "F5", self.reload)
        menu.addSeparator()
        self.export_action = self._add_action(
            menu, "&Export what is visible...", "Ctrl+E", self.ask_for_export
        )
        menu.addSeparator()
        self._add_action(menu, "&Quit", "Ctrl+Q", self.close)

        self.setWindowTitle("Data browser")
        self.resize(1100, 700)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.open(paths)

    def _add_action(self, menu, text: str, keys: str, function) -> QAction:
        action = QAction(text, self)
        action.setShortcut(QKeySequence(keys))
        action.triggered.connect(lambda: function())
        menu.addAction(action)
        return action

    def _create_console(self) -> QWidget:
        from .widgets.qtconsole import Qtconsole  # takes a while to import

        return Qtconsole(None, data=FileData(lambda: self.sources))

    # --- files -------------------------------------------------------------------

    def open(self, paths: Iterable[str | Path]) -> None:
        """Show more files, or all files of directories."""
        new = [Path(path).expanduser().absolute() for path in paths]
        self.paths = list(dict.fromkeys([*self.paths, *new]))
        self.reload()

    def reload(self) -> None:
        """Look for new files. New rows are shown without this."""
        known = self.problems
        files, self.problems = find_files(self.paths)
        old = {s.path: s for source in self.sources.values() for s in source.sources}
        found = []
        for file in files:
            if file in old:
                found.append(old[file])
                continue
            try:
                found.append(FileSource(file))
            except FILE_ERRORS as e:
                self.problems[file] = str(e).removeprefix(f"{file}").lstrip(": ")
        for path, problem in self.problems.items():
            if known.get(path) != problem:
                logger.warning(f"{path}: {problem}")
        self._show_sources({n: FilesSource(s) for n, s in group_files(found).items()})
        self._show_problems()

    def _show_sources(self, sources: dict[str, FilesSource]) -> None:
        """Add, change, and remove tabs, and keep the ones that are still there."""
        tabs = {name: self._tab(name) for name in self.sources}
        for name in set(tabs) - set(sources):
            self.tabs.removeTab(self.tabs.indexOf(tabs[name]))
            tabs[name].deleteLater()
        self.sources = sources
        is_first = self.tabs.widget(0) is self.hint
        for position, (name, source) in enumerate(sources.items()):
            if name in tabs:
                if tabs[name].content is not None:
                    tabs[name].content.set_source(source)
            else:
                tab = LazyTab(lambda name=name: self._create_tab(name))
                tab.setObjectName(name)
                # & would be a shortcut
                index = self.tabs.insertTab(position, tab, name.replace("&", "&&"))
                self.tabs.setTabToolTip(index, "\n".join(map(str, source.paths[:20])))
        if sources and is_first:
            self.tabs.removeTab(self.tabs.indexOf(self.hint))
            self.tabs.setCurrentIndex(0)
        elif not sources and not is_first:
            self.tabs.insertTab(0, self.hint, "Data")
        self._tab_changed()

    def _tab(self, name: str) -> LazyTab:
        for i in range(self.tabs.count()):
            tab = self.tabs.widget(i)
            if isinstance(tab, LazyTab) and tab.objectName() == name:
                return tab
        raise KeyError(name)

    def _create_tab(self, name: str) -> DataTab:
        tab = DataTab(self.sources[name])
        tab.exported.connect(lambda text: self.statusBar().showMessage(text, 10_000))
        tab.plot.drawn.connect(self._tab_changed)
        return tab

    def _show_problems(self) -> None:
        files = sum(len(source.paths) for source in self.sources.values())
        text = f"{files} file{'' if files == 1 else 's'}"
        if self.problems:
            details = "\n".join(f"{p}: {text}" for p, text in self.problems.items())
            self.problem_button.set_state(
                "warning", f"{text}, {len(self.problems)} not opened", details
            )
        else:
            self.problem_button.set_state("ok" if files else "off", text)

    # --- tabs --------------------------------------------------------------------

    @property
    def current(self) -> DataTab | None:
        """The visible plot, or None for the tab with Python."""
        content = getattr(self.tabs.currentWidget(), "content", None)
        return content if isinstance(content, DataTab) else None

    def _tab_changed(self) -> None:
        tab = self.current
        self.export_action.setEnabled(tab is not None)
        lines = (
            [] if tab is None else [s.times for s in tab.plot._data.values() if len(s)]
        )
        if lines:
            first = min(float(times[0]) for times in lines)
            last = max(float(times[-1]) for times in lines)
            self.times.setText(f"{format_time(first)} – {format_time(last)}")
        else:
            self.times.setText("")

    # --- dialogs -----------------------------------------------------------------

    def _directory(self) -> str:
        """Return where the user looked last."""
        if not self.paths:
            return ""
        path = self.paths[-1]
        return str(path if path.is_dir() else path.parent)

    def ask_for_files(self) -> None:
        endings = " ".join(
            f"*{s}" for f in storage.FORMATS.values() for s in f.SUFFIXES
        )
        files, _ = QFileDialog.getOpenFileNames(
            self, "Open files", self._directory(), f"Data ({endings});;All files (*)"
        )
        if files:
            self.open(files)

    def ask_for_directory(self) -> None:
        directory = QFileDialog.getExistingDirectory(
            self, "Open directory", self._directory()
        )
        if directory:
            self.open([directory])

    def ask_for_export(self) -> None:
        """Save the visible part of the plot, by default as CSV."""
        tab = self.current
        if tab is None:
            return
        name = self.tabs.currentWidget().objectName()
        suggestion = Path(self._directory()) / f"{Path(name).stem}-part.csv"
        filename, _ = QFileDialog.getSaveFileName(
            self, "Export what is visible", str(suggestion), "Text with commas (*.csv)"
        )
        if not filename:
            return
        path = Path(filename)
        if not path.suffix:
            path = path.with_suffix(".csv")
        if not confirm_replace(self, "Export", [path], filename):
            return
        try:
            tab.export(path)
        except ValueError as e:
            self.statusBar().showMessage(f"Cannot export: {e}", 10_000)
