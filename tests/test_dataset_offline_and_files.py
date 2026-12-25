"""Tests for Datasets with offline instruments, and for writing their files safely."""

import datetime
import json
import os
import pickle
import stat

import numpy as np
import pytest

from hardware_control.base.Dataset import Dataset


class FakeApp:
    additional_save_formats = {}

    def __init__(self):
        self.virtual_instruments = {"weather"}
        self.birth_time = datetime.datetime.now(datetime.UTC)
        self.values = {
            ("psu", "V"): "5.0",
            ("psu", "ONLINE"): True,
            ("weather", "T"): "20",
        }

    def get_instrument_parameter(self, instrument, parameter):
        return self.values[instrument, parameter]

    def get_name(self, instrument, parameter, default):
        return default


@pytest.fixture
def ds():
    ds = Dataset("test", FakeApp())
    ds.instruments = [("psu", "V", 1), ("psu", "ONLINE", 1), ("weather", "T", 1)]
    return ds


def test_offline_values_are_not_recorded(ds):
    ds.update_data()
    ds.app.values["psu", "ONLINE"] = False  # the App keeps the last value
    ds.update_data()
    assert ds.data["psu:V"] == ["5.0", None]
    assert ds.data["psu:ONLINE"] == [True, False]
    assert ds.data["weather:T"] == ["20", "20"]
    df = ds.to_pandas(["time:time", "psu:V"])
    assert list(df["psu:V"]) == [5.0]


def test_columns_added_later_have_the_same_length(ds):
    late = ds.instruments.pop()
    ds.update_data()
    ds.update_data()
    ds.instruments.append(late)
    ds.update_data()
    assert ds.data["weather:T"] == [None, None, "20"]
    assert len(ds.to_pandas(cleanup=False)) == 3


def test_all_types_can_be_saved_and_plotted(ds, tmp_path):
    ds.instruments = [("psu", p, 1) for p in ("ONLINE", "TRACE", "TEXT", "STATUS")]
    trace = np.arange(6.0).reshape(2, 3)
    ds.app.values |= {
        ("psu", "TRACE"): trace,
        ("psu", "TEXT"): "two words",
        ("psu", "STATUS"): {"OVP": False},
    }
    ds.update_data()
    ds.app.values["psu", "ONLINE"] = False
    ds.update_data()
    for suffix in ("sqlite", "csv", "json", "pickle", "npy"):
        ds.save(tmp_path / f"data.{suffix}")
        loaded = Dataset.load(tmp_path / f"data.{suffix}")
        assert loaded.name == "test"
        assert np.array_equal(loaded.data["psu:TRACE"][0], trace)
        assert loaded.data["psu:TRACE"][1] is None
        assert loaded.data["psu:TEXT"] == ["two words", None]
        assert loaded.data["psu:STATUS"] == [{"OVP": False}, None]
    df = ds.to_pandas(cleanup=False)
    assert list(df["psu:ONLINE"]) == [1, 0]
    assert df["psu:TRACE"].isna().all()
    assert df["psu:TEXT"].isna().all() and df["psu:STATUS"].isna().all()


def test_get_columns_without_data(ds, caplog):
    assert ds.get_columns(["psu:V"]) == {}
    assert ds.to_pandas(["psu:V"]).empty
    assert caplog.text == ""
    ds.update_data()
    assert list(ds.get_columns(["psu:V", "nope"])) == ["psu:V"]
    assert "nope" in caplog.text


def test_to_pandas_has_time_as_index_and_column(ds):
    ds.update_data()
    ds.update_data()
    df = ds.to_pandas(["time:time", "psu:V"])
    assert list(df.index) == list(df["time:time"]) == ds.data["time:time"]
    df.sort_values("time:time")  # fails if the index has the same name


LOADERS = {
    "json": lambda p: json.loads(p.read_text()),
    "pickle": lambda p: pickle.loads(p.read_bytes()),
    "npy": lambda p: np.load(p, allow_pickle=True).item(),
}


@pytest.mark.parametrize("fmt", LOADERS)
def test_failed_save_keeps_the_old_file(ds, tmp_path, monkeypatch, caplog, fmt):
    path = tmp_path / f"data.{fmt}"
    ds.update_data()
    ds.start_autosave(1000, fmt, path)
    ds.autosave()
    saved = LOADERS[fmt](path)
    assert saved.pop("_info")["dataset"] == "test"
    assert saved == ds.data
    assert os.listdir(tmp_path) == [path.name]
    before = path.read_bytes()

    def disk_full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", disk_full)
    ds.update_data()
    ds.autosave()  # runs from a timer, so this must not raise
    assert "disk full" in caplog.text
    assert path.read_bytes() == before
    assert os.listdir(tmp_path) == [path.name]
    with pytest.raises(OSError):  # but the user is told about it
        ds.save(tmp_path / f"new.{fmt}")
    ds.autosave_timer.stop()


@pytest.mark.skipif(os.name == "nt", reason="needs POSIX permissions")
def test_saved_file_keeps_link_and_permissions(ds, tmp_path):
    target, link = tmp_path / "target.json", tmp_path / "link.json"
    link.symlink_to(target)
    ds.update_data()
    old = os.umask(0o022)
    try:
        ds.save(link, "json")
    finally:
        os.umask(old)
    assert link.is_symlink()
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    target.chmod(0o660)
    ds.save(link, "json")
    assert stat.S_IMODE(target.stat().st_mode) == 0o660
