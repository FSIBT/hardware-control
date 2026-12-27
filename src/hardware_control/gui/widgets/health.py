"""
.. image:: /images/widgets/health.png
   :width: 800
   :class: hc-shot
"""

import logging

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from hardware_control.base.health import HealthMonitor
from hardware_control.base.remote_access import format_duration

logger = logging.getLogger(__name__)

STATE_COLORS = {
    "online": "green",
    "offline": "red",
    "not responding": "darkorange",
    "stopped": "red",
    "dummy mode differs": "red",
}
STATE_HELP = {
    "online": "The instrument answers.",
    "offline": "There is no connection to the instrument.",
    "not responding": (
        "The driver has not sent anything for a while. It is probably still "
        "waiting for an answer of the instrument."
    ),
    "stopped": "The thread of this instrument ended, see the log for the reason.",
    "dummy mode differs": (
        "The instrument runs in another program, which runs in dummy mode while this "
        "App does not, or the other way round. The App does not use it."
    ),
}
UNKNOWN = "–"


def _percent(value: float | None) -> str:
    return UNKNOWN if value is None else f"{value:.1f} %"


def _seconds(value: float | None) -> str:
    if value is None:
        return UNKNOWN
    return f"{value:.0f} s ago" if value < 120 else f"{value / 60:.0f} min ago"


class HealthWidget(QWidget):
    """Shows how the program and its instruments are doing, e.g. in a tab.

    For example::

        tabs.addTab(hc.gui.HealthWidget(app), "Health")

    For every instrument this is the state of the connection, the time since
    its last message, the number of requests that wait for it and the CPU usage
    of its thread. For instruments that run in another program only the first
    two are known. Memory is only known for the whole program.

    The numbers are only collected while the widget is visible.

    Parameters
    ----------
    app
        The main app
    interval
        Seconds between two updates
    """

    COLUMNS = ("Instrument", "State", "Last message", "Queue", "CPU", "Dropped")

    def __init__(self, app, interval: float = 2.0, parent=None) -> None:
        super().__init__(parent)
        self.app = app
        self.monitor = HealthMonitor(app)

        self.program_label = QLabel()
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column, text in (
            (3, "Requests that wait for the instrument"),
            (4, "CPU usage of the thread of the instrument, in percent of one core"),
            (5, "Pictures and traces that were dropped, since a function was slow"),
        ):
            self.table.horizontalHeaderItem(column).setToolTip(text)

        layout = QVBoxLayout(self)
        layout.addWidget(self.program_label)
        layout.addWidget(self.table)

        self.timer = QTimer(self)
        self.timer.setInterval(int(interval * 1000))
        self.timer.timeout.connect(self.refresh)

    def showEvent(self, event) -> None:
        """Start to collect the numbers."""
        super().showEvent(event)
        # the CPU usage would be an average over the time we were hidden
        self.monitor.reset()
        self.refresh()
        self.timer.start()

    def hideEvent(self, event) -> None:
        """Stop collecting, e.g. because another tab is shown."""
        self.timer.stop()
        super().hideEvent(event)

    def refresh(self) -> None:
        """Show the current numbers."""
        program, instruments = self.monitor.collect()
        memory = (
            UNKNOWN if program.memory is None else f"{program.memory / 2**20:.0f} MB"
        )
        threads = UNKNOWN if program.threads is None else program.threads
        # only full minutes, since format_duration rounds up
        minutes = program.uptime // 60
        uptime = format_duration(60 * minutes) if minutes else "less than 1m"
        self.program_label.setText(
            f"Program: CPU {_percent(program.cpu)}, memory {memory}, "
            f"{threads} threads, running for {uptime}"
        )

        self.table.setRowCount(len(instruments))
        for row, instrument in enumerate(instruments):
            name = instrument.name + (" (remote)" if instrument.remote else "")
            queue = UNKNOWN if instrument.queue is None else str(instrument.queue)
            self._set(row, 0, name)
            state = self._set(row, 1, instrument.state)
            state.setForeground(QColor(STATE_COLORS[instrument.state]))
            state.setToolTip(STATE_HELP[instrument.state])
            self._set(row, 2, _seconds(instrument.last_message))
            self._set(row, 3, queue)
            self._set(row, 4, _percent(instrument.cpu))
            self._set(row, 5, str(instrument.dropped))

    def _set(self, row: int, column: int, text: str) -> QTableWidgetItem:
        item = self.table.item(row, column)
        if item is None:
            item = QTableWidgetItem()
            self.table.setItem(row, column, item)
        item.setText(text)
        return item
