"""Tests for the camera driver, the image view, and saving pictures."""

import io
import logging
import os
import subprocess
import sys

import numpy as np
from PIL import Image
import pytest
from PyQt6.QtWidgets import QApplication

import hardware_control as hc
from hardware_control.base import images
from hardware_control.base.images import to_jpeg
from hardware_control.base.stream import Receiver
from hardware_control.gui.widgets.image import ImageWidget
from hardware_control.instruments import Camera

CAMERA = sys.modules[Camera.__module__]


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


# --- files


@pytest.mark.parametrize(
    ("data", "ending"),
    [
        (np.arange(12, dtype=np.uint8).reshape(3, 4), ".png"),
        (1000 * np.arange(12, dtype=np.uint16).reshape(3, 4), ".png"),
        (np.arange(36, dtype=np.uint8).reshape(3, 4, 3), ".png"),
        (np.arange(48, dtype=np.uint8).reshape(3, 4, 4), ".png"),
        (np.asfortranarray(np.arange(12, dtype=np.uint8).reshape(3, 4)), ".png"),
        (np.arange(12.0).reshape(3, 4), ".npy"),
        (np.arange(5), ".npy"),
        (np.zeros((0, 4), np.uint8), ".npy"),
    ],
)
def test_saved_without_a_loss(tmp_path, data, ending):
    data.flags.writeable = False  # as from a stream
    path = hc.save_image(tmp_path / "new" / "2026.12", data)
    assert path == tmp_path / "new" / f"2026.12{ending}"
    got = np.load(path) if ending == ".npy" else np.array(Image.open(path))
    assert np.array_equal(got, data) and got.dtype == data.dtype
    assert [p.name for p in path.parent.iterdir()] == [path.name]


def test_png_that_would_lose_something(tmp_path):
    with pytest.raises(ValueError, match=r"float64.*use .npy"):
        hc.save_image(tmp_path / "x.png", np.zeros((2, 2)))
    assert list(tmp_path.iterdir()) == []
    assert hc.save_image(tmp_path / "x.npy", np.zeros((2, 2), np.uint8)).exists()


def test_save_every(tmp_path, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(images.time, "monotonic", lambda: now[0])
    save = hc.save_every(tmp_path / "a", 10)
    picture = np.zeros((2, 2), np.uint8)

    def count_after(seconds):
        now[0] += seconds
        assert save(picture) is picture  # passed on
        return len(list((tmp_path / "a").iterdir()))

    assert count_after(0) == 1  # the first one right away
    assert count_after(9) == 1
    assert count_after(2) == 2  # 1 s late
    assert count_after(8.5) == 2
    assert count_after(1) == 3
    assert count_after(100) == 4
    assert count_after(1) == 4  # does not try to catch up


def test_save_every_array_even_in_the_same_millisecond(tmp_path):
    save = hc.save_every(tmp_path)
    for i in range(50):
        save(np.full((2, 2), i, np.uint8))
    values = {np.array(Image.open(path))[0, 0] for path in tmp_path.iterdir()}
    assert values == set(range(50))


# --- camera


def test_simulated_camera(monkeypatch):
    now = [50.0]
    monkeypatch.setattr(CAMERA.time, "monotonic", lambda: now[0])
    for color, shape in ((True, (30, 40, 3)), (False, (30, 40))):
        camera = Camera("camera", width=40, height=30, color=color)
        camera._dummy = True
        first = camera._dummy_image()
        assert first.shape == shape and first.dtype == np.uint8
        assert camera._dummy_image() is None  # not faster than a real one
        now[0] += 1
        assert not np.array_equal(first, camera._dummy_image())


def test_camera_without_opencv(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "cv2", None)
    camera = Camera("camera")
    assert not camera.try_connect()
    assert "pip install hardware-control[camera]" in caplog.text
    camera.set_value("GAIN", 1)
    assert "offline" in camera.problem[1]
    camera.close()


@pytest.fixture
def video(tmp_path):
    """A short video: red, then blue."""
    cv2 = pytest.importorskip("cv2")
    filename = str(tmp_path / "video.avi")
    writer = cv2.VideoWriter(filename, cv2.VideoWriter_fourcc(*"MJPG"), 10, (64, 48))
    assert writer.isOpened()
    for color in ((0, 0, 255), (255, 0, 0)):  # OpenCV starts with blue
        writer.write(np.full((48, 64, 3), color, np.uint8))
    writer.release()
    return filename


@pytest.mark.parametrize("color", [True, False])
def test_camera_with_opencv(video, color, caplog):
    camera = Camera("camera", video, color=color)
    pictures = Receiver("x", every=True, max_waiting=9)
    camera.streams["IMAGE"].add(pictures)
    assert camera.try_connect() and camera.try_connect()
    assert (camera["WIDTH"], camera["HEIGHT"], camera["FPS"]) == (64, 48, 10)
    first, second = camera.read_image(), camera.read_image()
    if color:
        assert first.shape == (48, 64, 3)
        assert list(first[5, 5] > 128) == [True, False, False]
        assert list(second[5, 5] > 128) == [False, False, True]
    else:
        assert first.shape == (48, 64)
    camera.set_value("GAIN", 5)  # a file has no gain
    assert "does not allow it" in camera.problem[1]
    assert camera.read_image() is None  # the video ended
    assert not camera._online and camera.device is None
    assert "the video ended" in caplog.text
    assert camera.try_connect()
    camera.close()


def test_camera_that_does_not_exist():
    pytest.importorskip("cv2")
    assert not Camera("camera", "/no/such/file.avi").try_connect()


# --- widget


def test_view_shows_all_kinds_of_pictures(qapp):
    view = ImageWidget()
    view.show()
    for data in (
        np.random.default_rng(1).integers(0, 255, (30, 40, 3), dtype=np.uint8),
        np.arange(1200, dtype=np.uint16).reshape(30, 40),
        np.arange(1200.0).reshape(30, 40) - 600,
        np.eye(30, 40, dtype=bool),
        np.zeros((30, 40)),
        np.full((30, 40), np.nan),
        np.random.default_rng(1).random((30, 40, 4)),
        [[1, 2], [3, 4]],
    ):
        view.show_image(data)
        qapp.processEvents()
        assert view.color_bar.isVisible() == (np.ndim(data) == 2)
        assert not view.grab().isNull()
    assert view.label.text().startswith("2 x 2")
    for data in (np.arange(5), np.zeros((0, 3)), np.zeros((3, 3), complex), "text"):
        with pytest.raises(ValueError, match="not a picture"):
            view.show_image(data)
    view.close()


def test_autoscale_and_range(qapp):
    view = ImageWidget()
    picture = np.arange(100.0).reshape(10, 10)
    picture[0, 0] = np.inf
    view.show_image(picture)
    assert view.color_bar.levels() == (1, 99)
    assert view.autoscale_box.isChecked()
    view.color_bar.setLevels((10, 20))
    # pyqtgraph sends this only if the range is moved with the mouse
    view.color_bar.sigLevelsChanged.emit(view.color_bar)
    assert not view.autoscale_box.isChecked()
    view.show_image(2 * picture)
    assert view.color_bar.levels() == (10, 20)
    view.autoscale_box.setChecked(True)
    assert view.color_bar.levels() == (2, 198)


def test_value_under_the_mouse_and_save(qapp, tmp_path, monkeypatch):
    view = ImageWidget()
    view.show()
    assert not view.save_button.isEnabled()
    view.show_image(np.arange(12, dtype=np.uint8).reshape(3, 4))
    qapp.processEvents()
    from PyQt6.QtCore import QPointF

    view._mouse_moved(view.plot_item.vb.mapViewToScene(QPointF(2.5, 1.5)))
    assert view.label.text() == "(2, 1): 6   4 x 3"

    dialog = "hardware_control.gui.widgets.image.QFileDialog.getSaveFileName"
    monkeypatch.setattr(dialog, lambda *a: (str(tmp_path / "a.png"), ""))
    view.save_button.click()
    assert (tmp_path / "a.png").exists() and "Saved" in view.label.text()
    view.show_image(np.zeros((3, 4)))
    view.save_button.click()
    assert "Not saved" in view.label.text()
    monkeypatch.setattr(dialog, lambda *a: ("", ""))
    view.save_button.click()
    view.close()


PROGRAM = """
import time
import hardware_control as hc
from PyQt6.QtWidgets import QTabWidget, QLabel

app = hc.App(dummy=True)
camera = hc.instruments.Camera("camera", width=64, height=48)
app.add_instrument(camera)
view = hc.gui.ImageWidget(app, "camera")

def wait_until(condition, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end and not condition():
        app.processEvents()
        time.sleep(0.002)
    return condition()

used = lambda: camera.is_stream_used("IMAGE")
try:
    hc.gui.ImageWidget(app, "camera", "NO")
except ValueError as e:
    assert "no stream 'NO'" in str(e)
else:
    raise AssertionError
assert not used()
tabs = QTabWidget()
tabs.addTab(QLabel("x"), "x")
tabs.addTab(view, "camera")
tabs.show()
app.processEvents()
assert not used()
tabs.setCurrentWidget(view)
assert wait_until(lambda: view.image is not None) and used()
view.pause_button.click()
assert not used()
tabs.setCurrentIndex(0)
tabs.setCurrentWidget(view)
assert not used()
view.pause_button.click()
assert used()
tabs.setCurrentIndex(0)
assert not used()
app.close()
print("done")
"""


def test_view_reads_only_while_visible():
    result = subprocess.run(
        [sys.executable, "-c", PROGRAM],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "done" in result.stdout


@pytest.mark.parametrize(
    "data, mean",
    [
        (np.full((40, 60, 3), 100, np.uint8), 100),
        (np.full((40, 60, 4), 100, np.uint8), 100),
        (np.full((40, 60), 100, np.uint8), 100),
        # scaled: half of it is the smallest and half the largest value
        (np.repeat([[1000, 5000]], 30, axis=1).repeat(40, axis=0), 127.5),
        (np.repeat([[-1.0, 1.0]], 30, axis=1).repeat(40, axis=0), 127.5),
        (np.repeat([[False, True]], 30, axis=1).repeat(40, axis=0), 127.5),
        (np.full((40, 60), 7.0), 0),
        (np.full((40, 60), np.nan), 0),
        (np.repeat([[np.nan, 0.0, 1.0, 1.0]], 15, axis=1).repeat(40, axis=0), 127.5),
    ],
)
def test_to_jpeg(data, mean):
    picture = Image.open(io.BytesIO(to_jpeg(data)))
    assert picture.format == "JPEG"
    assert picture.size == (60, 40)
    assert np.asarray(picture).mean() == pytest.approx(mean, abs=3)


def test_to_jpeg_makes_large_pictures_smaller():
    data = np.zeros((3000, 5000), np.uint16)
    picture = Image.open(io.BytesIO(to_jpeg(data)))
    assert picture.size == (1600, 960)
    assert Image.open(io.BytesIO(to_jpeg(data[:50], max_size=100))).size == (100, 1)


@pytest.mark.parametrize(
    "data", [np.arange(5.0), np.zeros((0, 4)), np.zeros((4, 4, 2)), np.array([["a"]])]
)
def test_to_jpeg_needs_a_picture(data):
    with pytest.raises(ValueError, match="not a picture"):
        to_jpeg(data)


def test_range_without_autoscale(qapp):
    view = ImageWidget(autoscale=False)
    view.show_image(np.full((4, 5), 100, dtype=np.uint8))
    assert view.color_bar.levels() == (0, 255)

    view = ImageWidget(autoscale=False)
    view.show_image(np.array([[2.0, 7.0]]))
    assert view.color_bar.levels() == (2, 7)
    # the range stays the same for the next picture
    view.show_image(np.array([[0.0, 100.0]]))
    assert view.color_bar.levels() == (2, 7)
    assert not view.autoscale_box.isChecked()
