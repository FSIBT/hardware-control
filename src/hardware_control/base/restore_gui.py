"""The window and the menu for the settings from before a crash."""

import datetime
import logging
from typing import TYPE_CHECKING, Any

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QAction, QActionGroup
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QMenu,
    QMessageBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .config import ConfigError
from .restore import RestoreMode, SettingsRestore

if TYPE_CHECKING:
    from .App import App

logger = logging.getLogger(__name__)

MODE_NAMES = {
    RestoreMode.OFF: "Off",
    RestoreMode.ASK: "Ask first",
    RestoreMode.ALWAYS: "Always, without asking",
}


class RestoreDialog(QDialog):
    """Lists the settings from before a crash, with the present values.

    The program goes on while this is open. Closing the window decides nothing.
    """

    def __init__(self, restore: SettingsRestore, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.restore = restore
        self.setWindowTitle("Restore settings")
        # the program can end while this is open
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        self.text = QLabel()
        self.text.setWordWrap(True)
        layout.addWidget(self.text)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Setting", "Before the crash", "Now"])
        self.tree.setRootIsDecorated(False)
        layout.addWidget(self.tree)

        self.buttons = QDialogButtonBox()
        # not the role to accept, since Enter would then set all values
        role = QDialogButtonBox.ButtonRole.ActionRole
        self.restore_button = self.buttons.addButton("Restore", role)
        self.decline_button = self.buttons.addButton("Don't restore", role)
        self.restore_button.clicked.connect(self.restore_checked)
        self.decline_button.clicked.connect(restore.decline)
        for button in (self.restore_button, self.decline_button):
            button.setAutoDefault(False)
        layout.addWidget(self.buttons)

        self._items: dict[tuple[str, str], QTreeWidgetItem] = {}
        self._kinds: dict[tuple[str, str], bool | None] = {}
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)

    def refresh(self) -> None:
        """Show the present values, and what became known about the instruments."""
        settings = self.restore.undecided()
        kinds = {
            (name, parameter): self.restore.can_restore(name, parameter)
            for name in settings
            for parameter in settings[name]
        }
        if kinds != self._kinds:
            self._fill(settings, kinds)
        app = self.restore.app
        for (name, parameter), item in self._items.items():
            item.setText(2, self._present(app, name, parameter))

    def _present(self, app: "App", name: str, parameter: str) -> str:
        if name not in app._data:
            return "not in this program"
        if not app.is_available(name):
            return "offline"
        entry = app._data[name].get(parameter)
        value = entry.get("read_value") if isinstance(entry, dict) else None
        return "" if value is None else self._format(name, parameter, value)

    def _format(self, name: str, parameter: str, value: Any) -> str:
        unit = self.restore.app.get_unit(name, parameter)
        text = f"{value:.6g}" if isinstance(value, float) else str(value)
        return f"{text} {unit}".rstrip()

    def _fill(self, settings: dict, kinds: dict) -> None:
        # what the user has changed stays
        not_wanted = self.unchecked()
        self._kinds = kinds
        self._items = {}
        self.tree.clear()
        alive = max((self.restore.alive[name] for name in settings), default=0)
        when = datetime.datetime.fromtimestamp(alive).strftime("%Y-%m-%d %H:%M")
        self.text.setText(
            f"The program did not end normally on {when}. Restore the settings from "
            "before? Only values that are different are set. Outputs are never "
            "turned on."
        )
        for name in settings:
            group = QTreeWidgetItem(self.tree, [name])
            group.setFirstColumnSpanned(True)
            group.setFlags(Qt.ItemFlag.ItemIsEnabled)
            for parameter, setting in settings[name].items():
                key = (name, parameter)
                can_restore = kinds[key] is not False
                text = self.restore.app.get_name(name, parameter) or parameter
                item = QTreeWidgetItem(
                    group, [text, self._format(name, parameter, setting.given)]
                )
                item.setToolTip(0, parameter)
                self._items[key] = item
                if can_restore:
                    item.setFlags(
                        Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable
                    )
                    item.setCheckState(
                        0,
                        Qt.CheckState.Unchecked
                        if key in not_wanted
                        else Qt.CheckState.Checked,
                    )
                else:
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    item.setText(0, f"{text} (not restored)")
        self.tree.expandAll()
        for column in range(2):
            self.tree.resizeColumnToContents(column)

    def unchecked(self) -> set[tuple[str, str]]:
        """Return instrument and parameter of what the user doesn't want."""
        return {
            key
            for key, item in self._items.items()
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable
            and item.checkState(0) is Qt.CheckState.Unchecked
        }

    def restore_checked(self) -> None:
        """Restore everything with a check mark."""
        self.restore.accept(self.unchecked())


class RestoreMenu(QMenu):
    """The menu to choose what happens after a crash."""

    def __init__(self, app: "App", parent: QWidget | None = None) -> None:
        super().__init__("Restore settings after a crash", parent)
        self.app = app
        self.group = QActionGroup(self)
        self.actions_by_mode = {}
        for mode, name in MODE_NAMES.items():
            action = QAction(name, self, checkable=True)
            action.triggered.connect(lambda _, mode=mode: self.choose(mode))
            self.group.addAction(action)
            self.addAction(action)
            self.actions_by_mode[mode] = action
        self.addSeparator()
        self.show_action = QAction("Show settings from before the crash...", self)
        self.show_action.triggered.connect(lambda: app.settings_restore.show_dialog())
        self.addAction(self.show_action)
        self.aboutToShow.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        """Show the present mode."""
        restore = self.app.settings_restore
        self.actions_by_mode[restore.mode].setChecked(True)
        self.show_action.setEnabled(bool(restore.undecided()))

    def choose(self, mode: RestoreMode) -> None:
        """Change the mode, or show why this is not possible."""
        try:
            self.app.settings_restore.set_mode(mode)
        except (ConfigError, OSError) as e:
            logger.error(f"Cannot change the settings: {e}")
            box = QMessageBox(
                QMessageBox.Icon.Warning, "Settings", str(e), parent=self.parentWidget()
            )
            box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            box.open()
        self.refresh()
