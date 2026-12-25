"""
.. image:: /images/widgets/image.png
  :height: 400
"""

import logging
import time
from typing import Any

import numpy as np
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)
import pyqtgraph as pg

from ...base.images import is_picture, save_image
from .pyqtgraph_tools import keep_until_deleted

logger = logging.getLogger(__name__)


class ImageWidget(QWidget):
    """Shows the pictures of a camera, or any other array with two dimensions.

    For example::

        view = hc.gui.ImageWidget(app, "camera")

    Zoom with the mouse wheel, and move the picture with the mouse. The button "A" in the
    lower left corner shows all of it again. A picture without color is shown with a
    colormap. Move the ends of the color bar to change its range, or use "Autoscale".

    The pictures are only read while the widget is visible.

    Parameters
    ----------
    app
        The main app. With None the pictures come only from :meth:`show_image`.
    instrument
        The name of the camera
    stream
        The name of the stream
    colormap
        The colors for pictures that have none, a name that pyqtgraph knows, e.g.
        "viridis", "CET-L1" (gray), or "inferno"
    autoscale
        Use the smallest and largest value of each picture for the range of the colors.
        If False, the range is 0 to 255 for pictures with 8 bits, and the one of the first
        picture for all others.
    """

    def __init__(
        self,
        app=None,
        instrument: str | None = None,
        stream: str = "IMAGE",
        colormap: str = "viridis",
        autoscale: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.app = app
        self.instrument = instrument
        self.stream = stream
        self.image: np.ndarray | None = None
        """The array that is shown"""
        self._receiver = None
        self._has_range = False
        self._count = 0
        self._rate = 0.0
        self._rate_start = time.monotonic()
        self._mouse: tuple[int, int] | None = None

        self.view = pg.GraphicsLayoutWidget()
        self.plot_item = self.view.addPlot()
        self.plot_item.setAspectLocked(True)
        self.plot_item.invertY(True)
        self.plot_item.setDefaultPadding(0)
        for axis in ("left", "bottom"):
            self.plot_item.hideAxis(axis)
        self.image_item = pg.ImageItem(axisOrder="row-major")
        self.plot_item.addItem(self.image_item)
        self.color_bar = pg.ColorBarItem(
            colorMap=pg.colormap.get(colormap), width=15, interactive=True
        )
        self.color_bar.setImageItem(self.image_item)
        self.color_bar.sigLevelsChanged.connect(self._range_moved)
        self.view.addItem(self.color_bar)
        self.color_bar.hide()
        self.plot_item.scene().sigMouseMoved.connect(self._mouse_moved)
        keep_until_deleted(self.view, self.image_item, self.color_bar)

        self.pause_button = QPushButton("Pause")
        self.pause_button.setCheckable(True)
        self.pause_button.setVisible(app is not None)
        self.pause_button.toggled.connect(self._pause)
        self.autoscale_box = QCheckBox("Autoscale")
        self.autoscale_box.setChecked(autoscale)
        self.autoscale_box.toggled.connect(self._draw)
        self.save_button = QPushButton("Save...")
        self.save_button.setEnabled(False)
        self.save_button.clicked.connect(self._ask_and_save)
        self.label = QLabel("No picture")

        buttons = QHBoxLayout()
        buttons.addWidget(self.pause_button)
        buttons.addWidget(self.save_button)
        buttons.addWidget(self.autoscale_box)
        buttons.addStretch()
        buttons.addWidget(self.label)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.view)
        layout.addLayout(buttons)

        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._update_rate)

        if app is not None:
            # this also checks the names
            self._start()
            self._stop()

    def _start(self) -> None:
        if self.app is None or self._receiver is not None:
            return
        if not self.pause_button.isChecked():
            self._receiver = self.app.on_data(
                self.instrument, self.stream, self.show_image
            )

    def _stop(self) -> None:
        if self._receiver is not None:
            self._receiver.stop()
            self._receiver = None

    def showEvent(self, event) -> None:
        """Start to read pictures."""
        super().showEvent(event)
        self._start()
        self.timer.start()

    def hideEvent(self, event) -> None:
        """Stop reading, e.g. because another tab is shown."""
        self._stop()
        self.timer.stop()
        super().hideEvent(event)

    def _pause(self, paused: bool) -> None:
        if paused:
            self._stop()
        elif self.isVisible():
            self._start()

    def show_image(self, data: Any) -> None:
        """Show an array with the shape (height, width), or (height, width, 3 or 4)."""
        data = np.asarray(data)
        is_color = data.ndim == 3 and data.shape[2] in (3, 4)
        if (
            not data.size
            or not (data.ndim == 2 or is_color)
            or data.dtype.kind in "cOSU"
        ):
            raise ValueError(
                f"an array of the type {data.dtype} with the shape {data.shape} is not a "
                "picture"
            )
        is_new_size = self.image is None or self.image.shape[:2] != data.shape[:2]
        self.image = data
        self._count += 1
        self._draw()
        self.save_button.setEnabled(True)
        if is_new_size:
            height, width = data.shape[:2]
            self.plot_item.setLimits(
                xMin=-width, xMax=2 * width, yMin=-height, yMax=2 * height
            )
            self.plot_item.autoRange()

    def _draw(self) -> None:
        if self.image is None:
            return
        data = self.image
        is_color = data.ndim == 3
        self.color_bar.setVisible(not is_color)
        self.autoscale_box.setVisible(not is_color)
        if data.dtype == bool:
            data = data.view(np.uint8)
        if is_color:
            # these are colors already
            self.image_item.setLookupTable(None)
            largest = np.iinfo(data.dtype).max if data.dtype.kind in "iu" else 1.0
            self.image_item.setImage(data, levels=(0, largest))
        else:
            self.image_item.setColorMap(self.color_bar.colorMap())
            self.image_item.setImage(data, autoLevels=False)
            if (
                not self._has_range
                and data.dtype == np.uint8
                and self.image.dtype != bool
            ):
                self.color_bar.setLevels((0, 255))
                self._has_range = True
            if self.autoscale_box.isChecked() or not self._has_range:
                self._autoscale(data)
        self._update_label()

    def _autoscale(self, data: np.ndarray) -> None:
        if data.dtype.kind == "f":
            finite = data[np.isfinite(data)]
            if not finite.size:
                return
            low, high = float(finite.min()), float(finite.max())
        else:
            low, high = float(data.min()), float(data.max())
        if low == high:
            high = low + 1
        self.color_bar.setLevels((low, high))
        self._has_range = True

    def _range_moved(self) -> None:
        """The user moved the ends of the color bar."""
        self._has_range = True
        self.autoscale_box.setChecked(False)

    def _mouse_moved(self, position) -> None:
        self._mouse = None
        if self.plot_item.sceneBoundingRect().contains(position):
            point = self.plot_item.vb.mapSceneToView(position)
            self._mouse = (int(np.floor(point.x())), int(np.floor(point.y())))
        self._update_label()

    def _update_rate(self) -> None:
        now = time.monotonic()
        self._rate = self._count / (now - self._rate_start)
        self._count, self._rate_start = 0, now
        self._update_label()

    def _update_label(self) -> None:
        if self.image is None:
            return
        height, width = self.image.shape[:2]
        parts = [f"{width} x {height}"]
        if self._rate:
            parts.append(f"{self._rate:.0f} fps" if self._rate > 2 else "")
        if self._mouse is not None:
            x, y = self._mouse
            if 0 <= x < width and 0 <= y < height:
                value = self.image[y, x]
                if isinstance(value, np.ndarray):
                    text = ", ".join(f"{v:g}" for v in value)
                else:
                    text = f"{value:g}"
                parts.insert(0, f"({x}, {y}): {text}")
        self.label.setText("   ".join(p for p in parts if p))

    def _ask_and_save(self) -> None:
        data = self.image  # the one from now, not from the end of the dialog
        formats = "Array (*.npy)"
        if is_picture(data):
            formats = f"Picture (*.png);;{formats}"
        filename, _ = QFileDialog.getSaveFileName(self, "Save", "", formats)
        if not filename:
            return
        try:
            self.label.setText(f"Saved {save_image(filename, data)}")
        except (OSError, ValueError) as e:
            logger.error(f"Cannot save '{filename}': {e}")
            self.label.setText(f"Not saved: {e}")
