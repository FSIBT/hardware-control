"""Settings for all tests."""

import pytest

from hardware_control.base.storage import target


@pytest.fixture(autouse=True)
def own_data_directory(tmp_path_factory, monkeypatch):
    """Keep the tests away from the data of the user."""
    directory = tmp_path_factory.mktemp("user_data")
    monkeypatch.setattr(target, "user_data_dir", lambda *args: str(directory))
