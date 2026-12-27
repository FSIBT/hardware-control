"""Control webcams, network cameras, and video files, with OpenCV.

.. image:: /images/controls/camera.png
  :height: 300

This needs OpenCV, install it with ``uv add "hardware-control[camera]"``.
"""

import logging
import time
from typing import Any

import numpy as np

from ...base import Instrument

logger = logging.getLogger(__name__)

# seconds between two simulated pictures
DUMMY_INTERVAL = 0.04
# milliseconds until a network camera that does not answer is offline
TIMEOUT = 5000


class Camera(Instrument):
    """A driver for all cameras that OpenCV can use.

    The pictures are only read while something uses them, see
    :meth:`~hardware_control.base.App.App.on_data`::

        app.add_instrument(hc.instruments.Camera("camera", 0))
        view = hc.gui.ImageWidget(app, "camera")

    Parameters
    ----------
    instrument_name
        The name to use for the camera
    connection_addr
        The number of a camera at this computer (0 is the first one), the address of a
        network camera, e.g. ``"rtsp://192.168.0.5/stream"``, or the name of a video file
    width, height
        The size of the pictures. The camera uses the nearest size that it has.
    fps
        Pictures per second, None for the default of the camera
    color
        If False, the pictures have only one brightness for each pixel

    PARAMETERS
        * WIDTH, HEIGHT (*int*)
            * The size of the pictures in pixels.
        * FPS (*float*)
            * Pictures per second, as reported by the camera.
        * EXPOSURE, GAIN, BRIGHTNESS (*float*)
            * Settings of the camera. The unit and the range depend on the camera, and
              many only have some of them.

    STREAMS
        * IMAGE
            * Pictures as arrays of the type uint8 with the shape (height, width, 3) for
              red, green, and blue, or (height, width) without color.

    """

    def __init__(
        self,
        instrument_name: str = "camera",
        connection_addr: int | str = 0,
        width: int | None = None,
        height: int | None = None,
        fps: float | None = None,
        color: bool = True,
    ) -> None:
        self.source = connection_addr
        self.size = (width, height)
        self.fps = fps
        self.color = color
        super().__init__(instrument_name, str(connection_addr))
        self.manufacturer = "OpenCV"
        self.model = "camera"
        self._next_dummy = 0.0

        dummy_size = (width or 640, height or 480)
        for name, unit, dummy in (
            ("WIDTH", "px", dummy_size[0]),
            ("HEIGHT", "px", dummy_size[1]),
        ):
            self.add_parameter(
                name,
                read_command=self._reader(f"CAP_PROP_FRAME_{name}"),
                dummy_return=dummy,
                type=int,
                unit=unit,
            )
        self.add_parameter(
            "FPS",
            read_command=self._reader("CAP_PROP_FPS"),
            dummy_return=1 / DUMMY_INTERVAL,
            type=float,
            unit="Hz",
        )
        for name in ("EXPOSURE", "GAIN", "BRIGHTNESS"):
            self.add_parameter(
                name,
                read_command=self._reader(f"CAP_PROP_{name}"),
                set_command=self._setter(name),
                dummy_return=0.0,
                type=float,
                restore=True,
            )
        self.add_stream("IMAGE", self.read_image, dummy_return=self._dummy_image)

    def parse_connection_addr(self) -> None:
        """OpenCV opens the connection, all addresses are possible."""

    def _reader(self, name: str) -> Any:
        def read() -> float | None:
            if self.device is None:
                return None
            return self.device.get(getattr(self._cv2(), name))

        return read

    def _setter(self, name: str) -> Any:
        def write(value: float) -> None:
            if self._dummy:
                return
            if self.device is None:
                self.report_problem(f"{name} was not set: the camera is offline")
            elif not self.device.set(getattr(self._cv2(), f"CAP_PROP_{name}"), value):
                self.report_problem(f"{name} was not set: the camera does not allow it")

        return write

    @staticmethod
    def _cv2() -> Any:
        """Import OpenCV only if there is a real camera."""
        import cv2

        return cv2

    def establish_connection(self) -> bool:
        """Open the camera."""
        try:
            cv2 = self._cv2()
        except ImportError:
            logger.error(
                f"{self.name}: cameras need OpenCV, install it with "
                "'pip install hardware-control[camera]'"
            )
            return False
        if isinstance(self.source, str) and "://" in self.source:
            self.device = cv2.VideoCapture(
                self.source,
                cv2.CAP_FFMPEG,
                [
                    *(cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, TIMEOUT),
                    *(cv2.CAP_PROP_READ_TIMEOUT_MSEC, TIMEOUT),
                ],
            )
        else:
            self.device = cv2.VideoCapture(self.source)
        if not self.device.isOpened():
            return False
        # always the newest picture, not one that waited in a buffer
        self.device.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        for name, value in (
            ("CAP_PROP_FRAME_WIDTH", self.size[0]),
            ("CAP_PROP_FRAME_HEIGHT", self.size[1]),
            ("CAP_PROP_FPS", self.fps),
        ):
            if value is not None:
                self.device.set(getattr(cv2, name), value)
        return True

    def check_connection(self) -> bool:
        """Return False if the camera was unplugged."""
        return self._online and self.device is not None and self.device.isOpened()

    def read_image(self) -> np.ndarray | None:
        """Wait for the next picture and return it, or None if the camera is gone."""
        if self.device is None:
            return None
        ok, image = self.device.read()
        if not ok:
            logger.warning(
                f"{self.name}: no picture, the camera is gone or the video ended"
            )
            self.cleanup_connection()
            self._online = False
            return None
        cv2 = self._cv2()
        if image.ndim == 2:
            return image if not self.color else cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
        return cv2.cvtColor(
            image, cv2.COLOR_BGR2RGB if self.color else cv2.COLOR_BGR2GRAY
        )

    def _dummy_image(self) -> np.ndarray | None:
        """A bright spot that moves in front of a pattern."""
        now = time.monotonic()
        if now < self._next_dummy:
            return None
        self._next_dummy = now + DUMMY_INTERVAL
        width, height = self.get_value("WIDTH"), self.get_value("HEIGHT")
        x = np.linspace(-1, 1, width, dtype=np.float32)
        y = np.linspace(-1, 1, height, dtype=np.float32)[:, np.newaxis]
        angle = now % (2 * np.pi)
        spot = np.exp(-20 * (x - 0.5 * np.cos(angle)) ** 2) * np.exp(
            -20 * (y - 0.5 * np.sin(angle)) ** 2
        )
        gray = 40 + 200 * spot + np.random.default_rng().normal(0, 4, (height, width))
        if not self.color:
            return np.clip(gray, 0, 255).astype(np.uint8)
        colors = gray[..., np.newaxis] * np.stack(
            np.broadcast_arrays(0.7 + 0.3 * x, 0.7 + 0.3 * y, np.float32(0.8)), axis=-1
        )
        return np.clip(colors, 0, 255).astype(np.uint8)

    def cleanup_connection(self) -> None:
        """Release the camera, so that other programs can use it."""
        if self.device is not None:
            self.device.release()
            self.device = None

    def close(self) -> None:
        """Release the camera."""
        self.cleanup_connection()
