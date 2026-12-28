"""Log messages of a program: the file, the level, and the format."""

import itertools
import logging
import logging.handlers
import os
from pathlib import Path
import sys
import time

from platformdirs import user_log_dir

from .config import default_app_name, logging_config, safe_filename

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

DEFAULT_MAX_TOTAL_MB = 500
DEFAULT_BACKUPS = 9


def _lock(filename: Path):
    """Reserve a log file for this program.

    The operating system releases the lock when the program ends, also after a
    crash.

    Returns
    -------
    The open lock file, or None if the directory doesn't support this

    Raises
    ------
    BlockingIOError
        If another program uses the log file
    """
    try:
        lock = open(f"{filename}.lock", "a")
    except OSError:
        return None
    try:
        if sys.platform == "win32":
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError) as e:  # Linux, Windows
        lock.close()
        raise BlockingIOError(f"{filename} is in use") from e
    except OSError:
        lock.close()
        return None
    return lock


class LogFileHandler(logging.handlers.RotatingFileHandler):
    """A log file with a limited size, used by one program only.

    Two programs must not rotate the same file. If the file is already used by
    another program, a number is added to the name: -2, -3, ...

    Parameters
    ----------
    filename
        The log file. Older ones get .1, .2, ... added to their name.
    max_total_mb
        The size of all the files together
    backups
        How many older files to keep
    """

    def __init__(
        self,
        filename: str | Path,
        max_total_mb: float = DEFAULT_MAX_TOTAL_MB,
        backups: int = DEFAULT_BACKUPS,
    ) -> None:
        filename = Path(filename).absolute()
        self._lock_file = None
        # e.g. /dev/null is never rotated
        if filename.is_file() or not filename.exists():
            first = filename
            for number in itertools.count(2):
                try:
                    self._lock_file = _lock(filename)
                    break
                except BlockingIOError:
                    filename = first.with_name(f"{first.stem}-{number}{first.suffix}")
        super().__init__(
            filename,
            maxBytes=max(1, int(max_total_mb * 1e6 / (backups + 1))),
            backupCount=backups,
            encoding="utf-8",
        )

    def close(self) -> None:
        super().close()
        if self._lock_file is not None:
            self._lock_file.close()
            self._lock_file = None


# seconds until the console shows the same error again
REPEAT_SECONDS = 600


class ConsoleErrors(logging.StreamHandler):
    """Shows the errors on the console when the log goes into a file.

    The same error is shown at most once every ``REPEAT_SECONDS``, e.g. that an
    instrument is offline, and without its traceback: the file has everything.
    """

    def __init__(self) -> None:
        super().__init__(sys.stderr)
        self.setLevel(logging.ERROR)
        self._shown: dict[tuple, float] = {}

    def filter(self, record: logging.LogRecord) -> bool:
        key = (record.name, record.getMessage())
        now = time.monotonic()
        if now - self._shown.get(key, -REPEAT_SECONDS) < REPEAT_SECONDS:
            return False
        if len(self._shown) > 1000:  # errors that contain a value, e.g. a time
            self._shown = {
                key: shown
                for key, shown in self._shown.items()
                if now - shown < REPEAT_SECONDS
            }
        self._shown[key] = now
        return super().filter(record)

    def format(self, record: logging.LogRecord) -> str:
        text = f"{record.levelname}: {record.getMessage()}"
        if record.exc_info and record.exc_info[1] is not None:
            error = record.exc_info[1]
            text += f" ({type(error).__name__}: {error}, more in the log file)"
        return text


# the handler of the last call to setup_logging
_current_handler = None


def setup_logging(
    logger,
    logoutput: str | Path | None = None,
    loglevel: int | None = None,
    max_total_mb: float = DEFAULT_MAX_TOTAL_MB,
    backups: int = DEFAULT_BACKUPS,
):
    """Set up the log level and direct the logger output to the console or a file.

    Parameters
    ----------
    logger :
        A logger needs to be defined in the main instance, e.g. using
        logging.getLogger(__name__)
    logoutput :
        The log file to use. None or "console" logs to stdout. If another
        program already uses the file, a number is added to the name.
    loglevel :
        The log level requested
    max_total_mb :
        The maximum size of the log file and its backups together
    backups :
        How many older log files to keep
    """
    global _current_handler

    if loglevel == logging.DEBUG:
        loglevelname = "Debug"
    elif loglevel == logging.INFO:
        loglevelname = "Info"
    else:
        loglevel = logging.WARNING
        loglevelname = "Warning"

    # release the old file first, since it can be the same one
    if _current_handler is not None:
        _current_handler.close()
        _current_handler = None

    # Create file or stream handler
    format_str = "[%(asctime)s] %(name)s - %(levelname)s: %(message)s"
    if logoutput and str(logoutput) != "console":
        handler = LogFileHandler(logoutput, max_total_mb, backups)
        output = handler.baseFilename
    else:
        handler = logging.StreamHandler(sys.stdout)
        output = "Console"
    print(f"Logger configured:\n\tLevel: {loglevelname}\n\tOutput: {output}")
    _current_handler = handler
    handler.setFormatter(logging.Formatter(format_str))
    handler.setLevel(loglevel)
    handlers: list[logging.Handler] = [handler]
    if output != "Console":
        handlers.append(ConsoleErrors())

    # Clear all other handlers
    for name in logging.root.manager.loggerDict:
        lgr = logging.getLogger(name)
        lgr.propagate = False

        if "hardware_control" in name:
            lgr.setLevel(loglevel)
            lgr.handlers = list(handlers)
        else:
            lgr.setLevel(logging.WARNING)
            lgr.handlers = []

    logger.setLevel(loglevel)
    logger.handlers = list(handlers)


def setup_logging_docopt(logger, commands, app_name: str | None = None):
    """Set up logging by parsing the output of a docopt dictionary for certain command line options.

    The function recognizes '--debug', '--info', and '--console' to
    set the log level and the output.

    Without '--console' the output goes to the first of these that is set:

    - the file in the environment variable HARDWARE_CONTROL_LOGFILE
    - '<app_name>.log' in the directory given in the configuration file
    - '<app_name>.log' in the log directory of the user

    The configuration file is '<app_name>.toml' in the configuration directory
    of the user, for example ~/.config/hardware-control on Linux. It is
    optional, and so are all of its settings::

        [logging]
        directory = "/data/logs"
        max_total_mb = 500  # size of all log files of this program
        backups = 9  # number of older files to keep

    Parameters
    ----------
    logger :
        The logger of the main program
    commands :
        The dictionary returned by docopt
    app_name :
        The name to use for the log file and the configuration file. The
        default is the name of the program, without '.py'.

    Raises
    ------
    ConfigError
        If the configuration file has a mistake
    """
    if commands["--debug"]:
        loglevel = logging.DEBUG
    elif commands["--info"]:
        loglevel = logging.INFO
    else:
        loglevel = logging.WARNING

    if commands["--console"]:
        setup_logging(logger, None, loglevel)
        return

    app_name = app_name or default_app_name()
    config = logging_config(app_name)
    directory = config.pop("directory", None)
    if env_log_path := os.environ.get("HARDWARE_CONTROL_LOGFILE"):
        logoutput = Path(env_log_path)
    else:
        directory = directory or Path(user_log_dir("hardware-control", "lbnl"))
        directory.mkdir(parents=True, exist_ok=True)
        logoutput = directory / f"{safe_filename(app_name)}.log"

    setup_logging(logger, logoutput, loglevel, **config)
