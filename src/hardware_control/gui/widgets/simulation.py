"""The fault tab: trigger and clear the faults of the simulation in dummy mode."""

from __future__ import annotations

import logging
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from hardware_control.simulation.app_simulation import SimulationError

logger = logging.getLogger(__name__)

DUMMY_ONLY = "The simulation works only in dummy mode (--dummy)."


class SimulationWidget(QWidget):
    """Trigger faults, see and clear the active ones, in dummy mode (--dummy).

    Add it like the Health tab::

        if app.dummy:
            tabs.addTab(hc.gui.SimulationWidget(app), "Simulation")

    A click on "Dummy" in the status bar opens it as a window. Outside of dummy
    mode it only says that the simulation needs dummy mode.

    Parameters
    ----------
    app
        The main app
    interval
        Seconds between two updates of the active faults
    """

    def __init__(self, app: Any, interval: float = 1.0, parent=None) -> None:
        super().__init__(parent)
        self.app = app
        self.interval = interval
        self.faults: QTreeWidget | None = None
        self.fields: dict[str, QComboBox | QLineEdit] = {}
        self._selected: tuple[str, str] | None = None
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout = QVBoxLayout(self)
        if app.dummy is not True:
            self.message.setText(DUMMY_ONLY)
            layout.addWidget(self.message)
            return

        splitter = QSplitter()
        self.faults = QTreeWidget()
        self.faults.setHeaderLabels(["Fault", "Description"])
        self.faults.currentItemChanged.connect(self._item_changed)
        splitter.addWidget(self.faults)
        splitter.addWidget(self._make_trigger_panel())
        layout.addWidget(splitter, stretch=1)
        layout.addWidget(self.message)
        self._fill_faults()

    def _make_trigger_panel(self) -> QWidget:
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.description = QLabel("Select a fault.")
        self.description.setWordWrap(True)
        layout.addWidget(self.description)
        self.form = QFormLayout()
        layout.addLayout(self.form)
        buttons = QHBoxLayout()
        self.trigger_button = QPushButton("Trigger")
        self.trigger_button.setEnabled(False)
        self.trigger_button.clicked.connect(self.trigger)
        buttons.addWidget(self.trigger_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        layout.addStretch()
        return panel

    def _fill_faults(self) -> None:
        self._descriptions: dict[tuple[str, str], dict[str, Any]] = {}
        items: dict[str, QTreeWidgetItem] = {}
        for row in self.app.simulation.faults():
            name = row["instrument"]
            if name not in items:
                items[name] = QTreeWidgetItem(self.faults, [name])
            QTreeWidgetItem(items[name], [row["fault"], row["description"]])
            self._descriptions[name, row["fault"]] = row
        self.faults.expandAll()
        self.faults.resizeColumnToContents(0)

    def _item_changed(self, item: QTreeWidgetItem | None, _previous=None) -> None:
        if item is None or item.parent() is None:
            self._show_fault(None)
        else:
            self._show_fault((item.parent().text(0), item.text(0)))

    def select(self, instrument: str, fault: str) -> None:
        """Select a fault, as a click on it does."""
        for i in range(self.faults.topLevelItemCount()):
            top = self.faults.topLevelItem(i)
            if top.text(0) != instrument:
                continue
            for j in range(top.childCount()):
                if top.child(j).text(0) == fault:
                    self.faults.setCurrentItem(top.child(j))
                    return
        raise ValueError(f"no fault {fault!r} of {instrument!r}")

    def _show_fault(self, key: tuple[str, str] | None) -> None:
        while self.form.rowCount():
            self.form.removeRow(0)
        self.fields = {}
        self._selected = key
        self.trigger_button.setEnabled(key is not None)
        if key is None:
            self.description.setText("Select a fault.")
            return
        row = self._descriptions[key]
        self.description.setText(f"{key[0]}: {key[1]}\n{row['description']}")
        for name, allowed in row["parameters"].items():
            if isinstance(allowed, list):
                field: QComboBox | QLineEdit = QComboBox()
                for choice in allowed:
                    field.addItem(str(choice), choice)
            else:
                field = QLineEdit()
                field.setPlaceholderText(str(allowed))
            self.fields[name] = field
            self.form.addRow(name, field)

    def trigger(self) -> int | None:
        """Trigger the selected fault; return its id, or None if that failed."""
        if self._selected is None:
            return None
        instrument, fault = self._selected
        params = {
            name: field.currentData() if isinstance(field, QComboBox) else field.text()
            for name, field in self.fields.items()
        }
        try:
            fault_id = self.app.simulation.trigger(instrument, fault, **params)
        except SimulationError as e:
            self._show_message(str(e), error=True)
            return None
        self._show_message(f"Fault {fault_id} started: {instrument} {fault}")
        return fault_id

    def _show_message(self, text: str, error: bool = False) -> None:
        self.message.setStyleSheet("color: red" if error else "")
        self.message.setText(text)
