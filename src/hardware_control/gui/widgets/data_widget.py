"""
.. image:: /images/widgets/data_widget.png
   :width: 800
   :class: hc-shot
"""

import datetime
import logging
from typing import Any

import numpy as np
from PyQt6.QtCore import QAbstractTableModel, QModelIndex, Qt, QTimer
from PyQt6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ...base.save_dialog import save_datasets
from ...base.storage import TIME

logger = logging.getLogger(__name__)

NO_VALUE = "no value"


def format_value(value: Any, key: str = "") -> str:
    """Return a short text for a cell of the table."""
    if value is None:
        return NO_VALUE
    if key == TIME:
        time = datetime.datetime.fromtimestamp(float(value))
        return time.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, np.ndarray):
        return f"Array {' x '.join(map(str, value.shape))}"
    if isinstance(value, list):
        return f"List with {len(value)} items"
    if isinstance(value, dict):
        return f"Dictionary with {len(value)} items"
    return str(value)


class DatasetModel(QAbstractTableModel):
    """The rows of a dataset that are in memory.

    A table only asks for the cells that can be seen, so it stays fast with many rows.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.dataset = None
        # what the table shows at the moment
        self._keys: list[str] = []
        self._labels: list[str] = []
        self._rows = 0
        self._first_row = 0

    def set_dataset(self, dataset) -> None:
        self.dataset = dataset
        self._reset()

    def _reset(self) -> None:
        self.beginResetModel()
        columns = [] if self.dataset is None else self.dataset.columns()
        self._keys = [column.key for column in columns]
        self._labels = [column.label for column in columns]
        self._rows = 0 if self.dataset is None else len(self.dataset)
        self._first_row = 0 if self.dataset is None else self.dataset.first_row
        self.endResetModel()

    def refresh(self) -> bool:
        """Show new rows. Return True if everything changed."""
        if self.dataset is None:
            return False
        rows = len(self.dataset)
        if (
            list(self.dataset.data) != self._keys
            or self.dataset.first_row != self._first_row
            or rows < self._rows
        ):
            self._reset()
            return True
        if rows > self._rows:
            self.beginInsertRows(QModelIndex(), self._rows, rows - 1)
            self._rows = rows
            self.endInsertRows()
        return False

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else self._rows

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._keys)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole) -> Any:
        if role != Qt.ItemDataRole.DisplayRole or not index.isValid():
            return None
        key = self._keys[index.column()]
        column = self.dataset.data.get(key, ())
        # rows can be gone, or missing in a column, until the next refresh
        if index.row() >= len(column):
            return None
        return format_value(column[index.row()], key)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole) -> Any:
        if orientation == Qt.Orientation.Vertical:
            if role == Qt.ItemDataRole.DisplayRole:
                return str(self._first_row + section)
        elif section < len(self._keys):
            if role == Qt.ItemDataRole.DisplayRole:
                return self._labels[section]
            if role == Qt.ItemDataRole.ToolTipRole:
                return self._keys[section]
        return None


class DataWidget(QWidget):
    """Display all datasets in the app.

    Shows one dataset and has a drop down menu to switch to other
    datasets defined in the app.

    Also includes a button to clear all data from the selected dataset
    and option to save the dataset.
    """

    def __init__(
        self,
        app,
        name: str = "Data Logger",
    ):
        super().__init__()
        self.app = app
        self.name = name

        self.current_dataset = ""

        # Left dataset selector sidebar
        self.dataset_chooser_label = QLabel("Dataset:")

        self.dataset_chooser_drop = QComboBox()
        self.dataset_chooser_drop.addItems(["----------"])

        self.data_select_layout = QVBoxLayout()
        self.data_select_layout.addWidget(self.dataset_chooser_label)
        self.data_select_layout.addWidget(self.dataset_chooser_drop)
        self.data_select_layout.addStretch()

        # Data Table
        self.model = DatasetModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )

        self.save_button = QPushButton()
        self.save_button.setText("Save")
        self.save_button.clicked.connect(self.save_data)

        self.clear_button = QPushButton()
        self.clear_button.setText("Erase Dataset data")
        self.clear_button.clicked.connect(self.erase_dataset_data)

        self.data_disp_box = QGridLayout()
        self.data_disp_box.addWidget(self.table, 0, 0, 1, 4)
        self.data_disp_box.addWidget(self.save_button, 1, 0)
        self.data_disp_box.addWidget(self.clear_button, 1, 3)

        # Host all UIs in a groupbox
        self.data_disp_frame = QGroupBox("Data")
        self.data_disp_frame.setLayout(self.data_disp_box)

        self.update_dataset_chooser()
        self.dataset_chooser_drop.currentIndexChanged.connect(
            lambda: self.set_current_dataset(self.dataset_chooser_drop.currentText())
        )

        self.grid = QHBoxLayout()
        self.grid.addLayout(self.data_select_layout)
        self.grid.addWidget(self.data_disp_frame)
        self.setLayout(self.grid)

        # Add a timer to update the display of the current table
        self.update_table_timer = QTimer(self)
        self.update_table_timer.timeout.connect(self.update_table)
        self.update_table_timer.start(1000)

    def save_data(self):
        """Ask for a filename and save the current dataset."""
        if self.current_dataset in self.app.data_sets:
            save_datasets(self, [self.app.data_sets[self.current_dataset]])

    def erase_dataset_data(self):
        """Clear all data in the dataset that is currently being viewed."""
        ds_name = self.current_dataset

        msg = QMessageBox()
        msg.setIcon(QMessageBox.Icon.Warning)
        msg.setText("Are you sure you want to delete the dataset?")
        msg.setInformativeText(
            f"Continuing will permanently erase all data in Dataset '{ds_name}',"
            " also the history from earlier runs. Files that you saved are kept."
        )
        msg.setStandardButtons(
            QMessageBox.StandardButton.No | QMessageBox.StandardButton.Yes
        )
        buttonReply = msg.exec()

        if buttonReply == QMessageBox.StandardButton.No:
            return

        try:
            self.app.data_sets[self.current_dataset].clear()
        except Exception:
            logger.error("Failed to delete dataset data", exc_info=True)

        self.update_table()

    def set_current_dataset(self, dataset):
        """Change which dataset is currently being viewed."""
        if dataset not in self.app.data_sets:
            return
        logger.debug(f"LoggerTool display dataset set to '{dataset}'")
        self.current_dataset = dataset
        self.dataset_chooser_drop.setCurrentText(dataset)
        self.model.set_dataset(self.app.data_sets[dataset])
        self.table.resizeColumnsToContents()
        self.table.scrollToBottom()

    def update_table(self):
        """Show new rows of the current dataset."""
        if list(self.app.data_sets) != self.dataset_names():
            self.update_dataset_chooser()
        bar = self.table.verticalScrollBar()
        at_end = bar.value() == bar.maximum()
        was_empty = self.model.rowCount() == 0
        changed = self.model.refresh()
        if changed or (was_empty and self.model.rowCount()):
            self.table.resizeColumnsToContents()
        if at_end:  # keep showing the newest rows
            self.table.scrollToBottom()

    def dataset_names(self) -> list[str]:
        """Return the names in the drop down menu."""
        drop = self.dataset_chooser_drop
        return [drop.itemText(i) for i in range(drop.count())]

    def update_dataset_chooser(self):
        """Update the drop down menu with the list of all datasets."""
        names = list(self.app.data_sets)
        self.dataset_chooser_drop.blockSignals(True)
        self.dataset_chooser_drop.clear()
        self.dataset_chooser_drop.addItems(names)
        self.dataset_chooser_drop.setCurrentText(self.current_dataset)
        self.dataset_chooser_drop.blockSignals(False)

        # Select one dataset and display it if none currently displayed
        if names and self.current_dataset not in names:
            self.set_current_dataset(names[-1])
