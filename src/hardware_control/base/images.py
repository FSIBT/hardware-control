"""Save pictures and other arrays from streams to files."""

from collections.abc import Callable
import datetime
import io
import logging
import os
from pathlib import Path
import time
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

FORMATS = (".png", ".npy")


def is_picture(data: Any) -> bool:
    """Return True if a PNG file can store an array without a loss."""
    if not isinstance(data, np.ndarray) or not data.size:
        return False
    if data.ndim == 2:
        return data.dtype in (np.uint8, np.uint16)
    return data.ndim == 3 and data.shape[2] in (3, 4) and data.dtype == np.uint8


def save_image(filename: str | Path, data: np.ndarray) -> Path:
    """Save a picture or another array to a file, without a loss.

    Parameters
    ----------
    filename
        The name of the file. With ".png" the picture can be opened in any program. This is
        possible for 8 bit in color and for 8 or 16 bit without color. With ".npy" any
        array can be saved; read it with ``numpy.load``. Without an ending, this is
        chosen for the array.
    data
        The array

    Returns
    -------
    pathlib.Path
        The name of the file

    Raises
    ------
    ValueError
        If the format cannot store this array
    """
    path = Path(filename)
    if path.suffix.lower() not in FORMATS:
        path = path.with_name(path.name + (".png" if is_picture(data) else ".npy"))
    is_png = path.suffix.lower() == ".png"
    if is_png and not is_picture(data):
        raise ValueError(
            f"a PNG file cannot store an array of the type {data.dtype} with the shape "
            f"{data.shape}, use .npy"
        )
    path.parent.mkdir(parents=True, exist_ok=True)
    # other programs never see a file that is not complete
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "wb") as file:
        if is_png:
            from PIL import Image

            Image.fromarray(np.ascontiguousarray(data)).save(file, format="PNG")
        else:
            np.save(file, data)
    os.replace(temporary, path)
    return path


def to_jpeg(data: np.ndarray, max_size: int = 1600, quality: int = 85) -> bytes:
    """Convert a picture to a small JPEG file, for example for a web page.

    Values that are not 8 bit are scaled: the smallest one is black and the largest
    one white.

    Parameters
    ----------
    data
        An array with the shape (height, width) or (height, width, 3 or 4)
    max_size
        A picture that is wider or higher, in pixels, is made smaller
    quality
        The quality of the JPEG file, up to 95

    Raises
    ------
    ValueError
        If the array is not a picture
    """
    from PIL import Image

    data = np.asarray(data)
    is_color = data.ndim == 3 and data.shape[2] in (3, 4)
    if (
        not data.size
        or not (data.ndim == 2 or is_color)
        or data.dtype.kind not in "biuf"
    ):
        raise ValueError(
            f"an array of the type {data.dtype} with the shape {data.shape} is not a "
            "picture"
        )
    # there is no need to convert pixels that are not used
    step = max(1, max(data.shape[:2]) // (2 * max_size))
    data = data[::step, ::step]
    if is_color:
        data = data[:, :, :3]
    if data.dtype != np.uint8:
        values = data.astype(np.float32)
        good = np.isfinite(values)
        low, high = (values[good].min(), values[good].max()) if good.any() else (0, 0)
        values = np.where(good, values - low, 0) * (255 / (high - low or 1))
        data = np.clip(values, 0, 255).astype(np.uint8)
    picture = Image.fromarray(np.ascontiguousarray(data))
    picture.thumbnail((max_size, max_size))
    file = io.BytesIO()
    picture.save(file, format="JPEG", quality=quality)
    return file.getvalue()


def save_every(folder: str | Path, seconds: float = 0.0) -> Callable[[Any], Any]:
    """Return a function that saves a picture of a stream now and then.

    The name of each file is the time, for example ``2026-12-25_14-30-00.123.png``. The
    format is chosen by :func:`save_image`. Old files are never deleted.

    Parameters
    ----------
    folder
        Where to save the files. It is created if it does not exist.
    seconds
        The time between two files. With 0, every array is saved.

    Examples
    --------
    .. code-block:: python

        # a picture every minute
        app.on_data("camera", "IMAGE", hc.save_every("pictures", 60), in_thread=True)

        # all traces
        app.on_data(
            "scope", "TRACE", hc.save_every("traces"), mode="every", in_thread=True
        )

        # on the computer of the camera, which still sends all pictures
        camera.on_data("IMAGE", hc.save_every("pictures", 60))
    """
    folder = Path(folder)
    due = 0.0

    def save(data: Any) -> Any:
        nonlocal due
        now = time.monotonic()
        if now < due:
            return data
        # keep the distance, unless there was no picture for a longer time
        due = due + seconds if now < due + seconds else now + seconds
        name = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S.%f")[:-3]
        path, number = folder / name, 1
        while any((folder / f"{path.name}{end}").exists() for end in FORMATS):
            path = folder / f"{name}_{number}"
            number += 1
        save_image(path, data)
        return data

    return save
