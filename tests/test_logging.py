"""Tests for the configuration file and the log files."""

import logging
from pathlib import Path
import subprocess
import sys

import pytest

import hardware_control.base.logging as hc_logging
from hardware_control.base import config
from hardware_control.base.config import ConfigError, load_config, logging_config

OPTIONS = {"--debug": False, "--info": False, "--console": False}


@pytest.fixture(autouse=True)
def restore_loggers():
    """setup_logging changes every logger, which would break other tests."""
    names = list(logging.root.manager.loggerDict)
    loggers = [logging.getLogger(name) for name in names]
    old = [(lgr, lgr.level, lgr.propagate, lgr.handlers) for lgr in loggers]
    yield
    if hc_logging._current_handler is not None:
        hc_logging._current_handler.close()
        hc_logging._current_handler = None
    for lgr, level, propagate, handlers in old:
        lgr.setLevel(level)
        lgr.propagate = propagate
        lgr.handlers = handlers


@pytest.fixture(autouse=True)
def directories(tmp_path, monkeypatch):
    """Never touch the files of the user."""
    monkeypatch.setattr(config, "user_config_dir", lambda *a: str(tmp_path / "config"))
    monkeypatch.setattr(hc_logging, "user_log_dir", lambda *a: str(tmp_path / "log"))
    monkeypatch.delenv("HARDWARE_CONTROL_LOGFILE", raising=False)
    (tmp_path / "config").mkdir()
    return tmp_path


@pytest.fixture
def logger():
    return logging.getLogger("test_logging_program")


def write_config(directories, text, name="demo"):
    (directories / "config" / f"{name}.toml").write_text(text)


# -- configuration file ---------------------------------------------------------


def test_no_file_means_defaults():
    assert load_config("demo") == {}
    assert logging_config("demo") == {}


def test_settings_are_read(directories):
    write_config(
        directories,
        '[logging]\ndirectory = "~/logs"\nmax_total_mb = 20.5\nbackups = 3\n'
        "[other]\nx = 1\n",
    )
    assert logging_config("demo") == {
        "directory": Path.home() / "logs",
        "max_total_mb": 20.5,
        "backups": 3,
    }
    assert load_config("demo")["other"] == {"x": 1}


def test_app_name_cannot_leave_the_directory(directories):
    assert config.config_file("../a b").parent == directories / "config"


@pytest.mark.parametrize(
    "text, message",
    [
        ("[logging", "demo.toml"),
        ("logging = 1", "must be a section"),
        ('[logging]\ndirectroy = "/x"', "directroy"),
        ("[logging]\ndirectory = 5", "directory"),
        ('[logging]\ndirectory = ""', "directory"),
        ('[logging]\ndirectory = "logs"', "absolute"),
        ("[logging]\nmax_total_mb = 0", "max_total_mb"),
        ("[logging]\nmax_total_mb = true", "max_total_mb"),
        ("[logging]\nmax_total_mb = nan", "max_total_mb"),
        ("[logging]\nmax_total_mb = inf", "max_total_mb"),
        ("[logging]\nbackups = 0", "backups"),
        ("[logging]\nbackups = 1.5", "backups"),
    ],
)
def test_mistakes_are_reported(directories, logger, text, message):
    write_config(directories, text)
    with pytest.raises(ConfigError, match=message) as error:
        hc_logging.setup_logging_docopt(logger, OPTIONS, "demo")
    assert str(directories / "config" / "demo.toml") in str(error.value)


def test_file_that_is_not_text(directories):
    (directories / "config" / "demo.toml").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(ConfigError):
        load_config("demo")


# -- where the log goes ---------------------------------------------------------


def test_default_location(directories, logger, capsys):
    hc_logging.setup_logging_docopt(logger, OPTIONS, "demo")
    logger.warning("hello µA")
    filename = directories / "log" / "demo.log"
    assert "hello µA" in filename.read_text(encoding="utf-8")
    assert str(filename) in capsys.readouterr().out


def test_default_name_is_the_program(directories, logger, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["/some/where/hv_control.py", "--debug"])
    hc_logging.setup_logging_docopt(logger, OPTIONS)
    assert (directories / "log" / "hv_control.log").exists()


def test_order(directories, logger, monkeypatch, capsys):
    write_config(directories, f'[logging]\ndirectory = "{directories}/mine"\n')
    hc_logging.setup_logging_docopt(logger, OPTIONS, "demo")
    assert str(directories / "mine" / "demo.log") in capsys.readouterr().out

    monkeypatch.setenv("HARDWARE_CONTROL_LOGFILE", str(directories / "env.log"))
    hc_logging.setup_logging_docopt(logger, OPTIONS, "demo")
    assert str(directories / "env.log") in capsys.readouterr().out

    hc_logging.setup_logging_docopt(logger, {**OPTIONS, "--console": True}, "demo")
    assert "Output: Console" in capsys.readouterr().out


def test_console_as_text(logger, directories, monkeypatch, capsys):
    monkeypatch.chdir(directories)
    hc_logging.setup_logging(logger, "console")
    assert "Output: Console" in capsys.readouterr().out
    assert not Path("console").exists()


# -- size and several programs --------------------------------------------------


def test_total_size_is_limited(directories, logger):
    hc_logging.setup_logging(
        logger, directories / "a.log", max_total_mb=0.01, backups=4
    )
    for i in range(1000):
        logger.warning(f"message {i}")
    files = sorted(directories.glob("a.log*"))
    assert [f.name for f in files if f.suffix != ".lock"] == [
        "a.log",
        "a.log.1",
        "a.log.2",
        "a.log.3",
        "a.log.4",
    ]
    assert sum(f.stat().st_size for f in files) <= 10_000
    assert "message 999" in (directories / "a.log").read_text()


def test_setup_twice_uses_the_same_file(directories, logger):
    for _ in range(2):
        hc_logging.setup_logging(logger, directories / "a.log")
        logger.warning("hello")
    assert (directories / "a.log").read_text().count("hello") == 2
    assert not list(directories.glob("a-*.log"))


HOLD_FILE = """
import sys
from hardware_control.base.logging import LogFileHandler
handler = LogFileHandler(sys.argv[1])
print(handler.baseFilename, flush=True)
sys.stdin.read()
"""


def test_second_program_uses_another_file(directories, logger):
    filename = directories / "a.log"
    with subprocess.Popen(
        [sys.executable, "-c", HOLD_FILE, str(filename)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as other:
        try:
            assert other.stdout.readline().strip() == str(filename)
            hc_logging.setup_logging(logger, filename)
            logger.warning("second program")
            used = Path(hc_logging._current_handler.baseFilename)
        finally:
            other.kill()
    assert used.name == "a-2.log"
    assert "second program" in used.read_text()
    assert filename.read_text() == ""

    # the name is free again, even though the other program was killed
    hc_logging.setup_logging(logger, filename)
    assert hc_logging._current_handler.baseFilename == str(filename)


@pytest.mark.skipif(sys.platform == "win32", reason="no /dev/null")
def test_dev_null(logger):
    hc_logging.setup_logging(logger, "/dev/null", max_total_mb=1e-6)
    logger.warning("hello")
    assert not Path("/dev/null.lock").exists()


def test_missing_directory_of_a_given_file_is_an_error(directories, logger):
    with pytest.raises(FileNotFoundError):
        hc_logging.setup_logging(logger, directories / "missing" / "a.log")


# -- errors on the console ------------------------------------------------------


@pytest.fixture
def hc_logger():
    import hardware_control.base.Dataset  # noqa: F401  so that its logger exists

    return logging.getLogger("hardware_control.base.Dataset")


def test_errors_are_also_shown_on_the_console(directories, logger, hc_logger, capsys):
    """Otherwise e.g. a mistake in the name of a channel is only in the file."""
    hc_logging.setup_logging(logger, directories / "a.log")
    capsys.readouterr()
    hc_logger.error("nope not found in App.")
    hc_logger.warning("only in the file")
    logger.error("of the program")
    err = capsys.readouterr().err
    assert "ERROR: nope not found in App." in err
    assert "ERROR: of the program" in err
    assert "only in the file" not in err
    text = (directories / "a.log").read_text()
    assert "nope not found" in text and "only in the file" in text


def test_the_same_error_is_shown_once_in_ten_minutes(
    directories, logger, hc_logger, capsys, monkeypatch
):
    """An instrument that is offline would otherwise fill the console."""
    now = [1000.0]
    monkeypatch.setattr(hc_logging.time, "monotonic", lambda: now[0])
    hc_logging.setup_logging(logger, directories / "a.log")
    capsys.readouterr()
    for _ in range(3):
        hc_logger.error("(caen) cannot connect")
    hc_logger.error("(psu) cannot connect")
    now[0] += 599
    hc_logger.error("(caen) cannot connect")
    assert capsys.readouterr().err.count("cannot connect") == 2
    now[0] += 2
    hc_logger.error("(caen) cannot connect")
    assert capsys.readouterr().err.count("(caen) cannot connect") == 1
    assert (directories / "a.log").read_text().count("(caen) cannot connect") == 5


def test_the_console_shows_no_traceback(directories, logger, hc_logger, capsys):
    hc_logging.setup_logging(logger, directories / "a.log")
    capsys.readouterr()
    try:
        1 / 0
    except ZeroDivisionError:
        hc_logger.exception("a hook failed")
    err = capsys.readouterr().err
    assert "ERROR: a hook failed (ZeroDivisionError: division by zero" in err
    assert "Traceback" not in err
    assert "Traceback" in (directories / "a.log").read_text()


def test_errors_are_shown_once_when_logging_to_the_console(logger, hc_logger, capsys):
    hc_logging.setup_logging(logger, "console")
    capsys.readouterr()
    hc_logger.error("nope not found in App.")
    output = capsys.readouterr()
    assert output.out.count("nope not found") == 1
    assert output.err == ""
