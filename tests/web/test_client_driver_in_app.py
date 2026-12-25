"""The HCWebServer driver in an App."""

import logging
import os
import subprocess
import sys
import threading

import pytest

from hardware_control.instruments import HCWebServer

OWN_PROCESS = "HC_TEST_APP_PROCESS"


@pytest.mark.skipif(OWN_PROCESS in os.environ, reason="runs the tests below")
def test_in_own_process():
    """Only one QApplication can exist in a process, and other tests create one."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", __file__],
        env={**os.environ, OWN_PROCESS: "1", "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(OWN_PROCESS not in os.environ, reason="needs its own process")
def test_driver_in_app_dummy_mode(tmp_path, caplog):
    from hardware_control.base.App import App

    driver = HCWebServer(
        "web",
        "http://127.0.0.1:1",
        "token",
        ["B/hv", "B/ng_on"],
        history_file=tmp_path / "h.sqlite",
    )
    app = App(dummy=True)
    try:
        app.add_instrument(driver)
        for name in driver.read_commands:
            driver.dummy_returns[name] = "nan"
        registered = set(app.list_instrument_parameters("web"))
        assert {"B_hv", "B_ng_on", "B_online", "ONLINE", "refresh"} <= registered
        assert driver.get_value("B_hv") == "nan"
        assert driver.get_value("B_online") == "nan"
        driver.command("refresh")  # a dummy command does nothing
        assert not (tmp_path / "h.sqlite").exists()  # and nothing was polled

        # a virtual instrument can be auto-updated (the web publisher does it
        # for what it publishes): there is nothing to query and no error
        app.add_virtual_instrument("source", ["hv"])
        app.add_auto_update_instrument_parameter("source", "hv")
        with caplog.at_level(logging.ERROR):
            app.update_instruments()
        assert "ONLINE" not in caplog.text
    finally:
        app.close()
    assert not [t for t in threading.enumerate() if t.name == "web"]
