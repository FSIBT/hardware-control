"""The fault tab: trigger and clear the faults of the simulation in dummy mode."""

from __future__ import annotations

import ast
import logging
from typing import Any

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHeaderView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from hardware_control.simulation.app_simulation import WORLD, SimulationError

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
        self.settings: dict[str, QLineEdit] = {}
        self._settings_of: str | None = None
        # the world is selected: its state is shown in place of settings
        self._world_shown = False
        self._shown: list[tuple] | None = None
        self._failed = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh)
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
        outer = QSplitter(Qt.Orientation.Vertical)
        outer.addWidget(splitter)
        outer.addWidget(self._make_active_panel())
        layout.addWidget(outer, stretch=1)
        layout.addWidget(self.message)
        self._fill_faults()
        # guarded: a broken simulator must not stop the program
        self._refresh()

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
        layout.addWidget(self._make_settings_panel())
        layout.addStretch()
        return panel

    def _make_settings_panel(self) -> QWidget:
        panel = QGroupBox("Settings of the simulator")
        layout = QVBoxLayout(panel)
        self.settings_note = QLabel("Select an instrument.")
        self.settings_note.setWordWrap(True)
        layout.addWidget(self.settings_note)
        self.settings_form = QFormLayout()
        layout.addLayout(self.settings_form)
        buttons = QHBoxLayout()
        self.apply_button = QPushButton("Apply")
        self.apply_button.setEnabled(False)
        self.apply_button.clicked.connect(self.apply_settings)
        buttons.addWidget(self.apply_button)
        buttons.addStretch()
        layout.addLayout(buttons)
        return panel

    def _make_active_panel(self) -> QWidget:
        panel = QGroupBox("Active faults")
        layout = QVBoxLayout(panel)
        self.active = QTableWidget(0, 5)
        self.active.setHorizontalHeaderLabels(
            ["Id", "Instrument", "Fault", "Parameters", ""]
        )
        self.active.verticalHeader().setVisible(False)
        self.active.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        header = self.active.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.active)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.clear_all_button = QPushButton("Clear all")
        self.clear_all_button.clicked.connect(lambda: self.clear(None))
        buttons.addWidget(self.clear_all_button)
        layout.addLayout(buttons)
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
        if item is None:
            self._show_fault(None)
            self._show_settings(None)
        elif item.parent() is None:
            self._show_fault(None)
            self._show_settings(item.text(0))
        else:
            self._show_fault((item.parent().text(0), item.text(0)))
            self._show_settings(item.parent().text(0))

    def _show_settings(self, instrument: str | None) -> None:
        while self.settings_form.rowCount():
            self.settings_form.removeRow(0)
        self.settings = {}
        self._shown_settings: dict[str, str] = {}
        self._settings_of = None
        self._world_shown = instrument == WORLD
        self.apply_button.setEnabled(False)
        if instrument is None:
            self.settings_note.setText("Select an instrument.")
            return
        if self._world_shown:
            self._show_world_state()
            return
        try:
            values = self.app.simulation.settings(instrument)
        except SimulationError as e:
            self.settings_note.setText(str(e))
            return
        except Exception as e:
            self.settings_note.setText(self._unexpected(e))
            return
        self._settings_of = instrument
        if not values:
            self.settings_note.setText(
                f"The simulator of {instrument} has no settings."
            )
            return
        self.settings_note.setText(
            f"{instrument}, as Python values, e.g. 2.5 or {{0: 5e6}}"
        )
        for name, value in values.items():
            field = QLineEdit(repr(value))
            # only changed ones are sent; a repr can be no literal, e.g. of numpy
            self._shown_settings[name] = field.text()
            self.settings[name] = field
            self.settings_form.addRow(name, field)
        self.apply_button.setEnabled(True)

    def _show_world_state(self) -> None:
        """The world has no settings: show its inner state instead."""
        try:
            state = self.app.simulation.state(WORLD)
        except SimulationError as e:
            self.settings_note.setText(str(e))
            return
        except Exception as e:
            self.settings_note.setText(self._unexpected(e))
            return
        lines = [f"{name}: {value}" for name, value in state.items()]
        self.settings_note.setText("\n".join(["The world has no settings.", *lines]))

    def apply_settings(self) -> None:
        """Change the settings of the simulator of the selected instrument."""
        instrument = self._settings_of
        if instrument is None:
            return
        values = {}
        for name, field in self.settings.items():
            if field.text() == self._shown_settings[name]:
                continue
            try:
                values[name] = ast.literal_eval(field.text())
            except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                self._show_message(
                    f"{name}: {field.text()!r} is not a Python value; "
                    "nothing was changed",
                    error=True,
                )
                return
        if not values:
            self._show_message("No setting was changed")
            return
        try:
            self.app.simulation.settings(instrument, **values)
        except SimulationError as e:
            self._show_message(str(e), error=True)
            return
        except Exception as e:
            self._show_message(self._unexpected(e), error=True)
            return
        self._show_message(f"Settings of {instrument} changed")
        self._show_settings(instrument)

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
        except Exception as e:
            self._show_message(self._unexpected(e), error=True)
            return None
        self._show_message(f"Fault {fault_id} started: {instrument} {fault}")
        self._refresh()
        return fault_id

    def clear(self, fault_id: int | None) -> None:
        """Clear a fault, or all of them for None."""
        try:
            self.app.simulation.clear(fault_id)
        except SimulationError as e:
            self._show_message(str(e), error=True)
        except Exception as e:
            self._show_message(self._unexpected(e), error=True)
        else:
            self._show_message(
                "All faults cleared"
                if fault_id is None
                else f"Fault {fault_id} cleared"
            )
        self._refresh()

    def refresh(self) -> None:
        """Show the active faults; the table is only rebuilt when they changed."""
        if self.faults is None:
            return
        rows = [
            (
                str(row["id"]),
                row["instrument"],
                row["fault"],
                " ".join(f"{k}={v}" for k, v in row["parameters"].items()),
            )
            for row in self.app.simulation.active()
        ]
        if rows == self._shown:
            return
        self._shown = rows
        if self._world_shown:
            # faults of the world change its state
            self._show_world_state()
        self.active.setRowCount(len(rows))
        for number, row in enumerate(rows):
            for column, text in enumerate(row):
                self.active.setItem(number, column, QTableWidgetItem(text))
            button = QPushButton("Clear")
            button.clicked.connect(lambda _, i=int(row[0]): self.clear(i))
            self.active.setCellWidget(number, 4, button)

    def _refresh(self) -> None:
        try:
            self.refresh()
        except Exception:
            # only once, and not every second
            if not self._failed:
                logger.exception("Error while showing the active faults")
            self._failed = True
        else:
            self._failed = False

    def showEvent(self, event) -> None:
        """Called by Qt."""
        super().showEvent(event)
        if self.faults is not None:
            self._refresh()
            self.timer.start(int(self.interval * 1000))

    def hideEvent(self, event) -> None:
        """Called by Qt."""
        self.timer.stop()
        super().hideEvent(event)

    def _unexpected(self, error: Exception) -> str:
        """Log an error that is no SimulationError, e.g. of a simulator."""
        logger.exception("Error of the simulation")
        return f"{type(error).__name__}: {error}"

    def _show_message(self, text: str, error: bool = False) -> None:
        self.message.setStyleSheet("color: red" if error else "")
        self.message.setText(text)
