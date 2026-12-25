"""Write the rows of datasets to files, in a thread of its own."""

from collections.abc import Callable, Iterable, Iterator
import datetime
import logging
import math
from pathlib import Path
import queue
import threading
import time

from platformdirs import user_data_dir
from PyQt6.QtCore import QLockFile

from . import append, complete_path, daily_path, related_files, sqlite
from .common import TIME, FormatError, Info, Table

logger = logging.getLogger(__name__)

MB = 1_000_000


class Writer:
    """Run functions one after the other in a thread, so that the program can go on."""

    def __init__(self) -> None:
        self._jobs: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None

    def run(self, job: Callable[[], None]) -> None:
        """Run a function after all the others."""
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._loop, name="dataset writer", daemon=True
            )
            self._thread.start()
        self._jobs.put(job)

    def _loop(self) -> None:
        while (job := self._jobs.get()) is not None:
            try:
                job()
            except Exception:
                logger.exception("Error while saving data")

    def wait(self, timeout: float = 60) -> bool:
        """Wait until everything so far is done. Return False if it takes too long."""
        if self._thread is None:
            return True
        done = threading.Event()
        self._jobs.put(done.set)
        return done.wait(timeout)

    def close(self, timeout: float = 60) -> None:
        """Finish everything and stop the thread."""
        if self._thread is None:
            return
        self._jobs.put(None)
        self._thread.join(timeout)
        if self._thread.is_alive():
            logger.error(f"Saving the data was not finished after {timeout} s")
        else:
            self._thread = None


def by_day(table: Table) -> Iterable[tuple[datetime.date, Table]]:
    """Split a table at midnight (local time)."""
    if TIME not in table.data:
        yield datetime.date.today(), table
        return
    start, day = 0, None
    for i, t in enumerate(table.data[TIME]):
        today = datetime.date.fromtimestamp(t)
        if day is not None and today != day:
            yield day, table.part(start, i)
            start = i
        day = today
    if day is not None:
        yield day, table.part(start, len(table))


class Target:
    """The file, or the files of each day, for the rows of a dataset.

    Parameters
    ----------
    file_format
        One of the formats in ``storage.FORMATS``
    path
        The filename, the ending is added if needed
    daily
        Start a new file every day, with the date in its name
    next_row
        The number of the first row to write, counted from the start of the program
    """

    def __init__(
        self, file_format: str, path: Path, daily: bool = False, next_row: int = 0
    ) -> None:
        self.file_format = file_format
        self.path = complete_path(Path(path).expanduser().absolute(), file_format)
        self.daily = daily
        self.next_row = next_row
        # True while the thread writes, so that no row is written twice
        self.busy = False
        self.error: str | None = None
        # the last file that was used, and when, as in time.monotonic()
        self.current_file: Path | None = None
        self.last_write: float | None = None

    def write(self, table: Table, first_row: int) -> None:
        """Write rows, runs in the thread. If this fails, they are written again later.

        Parameters
        ----------
        first_row
            The number of the first row of the table
        """
        try:
            parts = by_day(table) if self.daily else [(None, table)]
            for day, part in parts:
                path = self.path if day is None else daily_path(self.path, day)
                self.current_file = append(self.file_format, path, part)
                first_row += len(part)
                self.next_row = max(self.next_row, first_row)
        except Exception as e:
            # only once, and not every few seconds
            if self.error is None:
                logger.error(
                    f"Cannot save data to {self.path}: {e!r}. It is kept in memory"
                    " and saved once this is possible again."
                )
            self.error = repr(e)
        else:
            if self.error is not None:
                logger.info(f"Data can be saved to {self.path} again")
            self.error = None
            self.last_write = time.monotonic()
        finally:
            self.busy = False

    def files(self, dataset: str) -> list[Path]:
        """Return all files with data of the dataset. Only for SQLite."""
        found = []
        for file in related_files(self.path, self.daily):
            try:
                if sqlite.read_info(file).dataset == dataset:
                    found.append(file)
            except FormatError:
                pass
        return found

    def tables(
        self,
        info: Info,
        start: float | None = None,
        end: float | None = None,
        keys: Iterable[str] | None = None,
    ) -> Iterator[Table]:
        """Return the rows from start to end in parts. Only for SQLite."""
        for file in self.files(info.dataset):
            try:
                for table in sqlite.read_parts(file, start, end, keys):
                    if len(table):
                        yield table
            except FormatError as e:
                logger.error(f"Cannot read the older data in {file}: {e}")

    def first_time(self, dataset: str) -> float | None:
        """Return the time of the oldest row, or None if there is none."""
        ranges = [sqlite.time_range(file) for file in self.files(dataset)]
        return min((r[0] for r in ranges if r is not None), default=None)


class History:
    """Keep the data of all datasets of a program in SQLite files.

    Plots can show older data than what is in memory, and at most the last few seconds
    are lost if the program crashes. The oldest data is deleted once the files are larger
    than a limit.

    Parameters
    ----------
    name
        The name of the program. Each one has its own directory.
    directory
        Where to put this directory, by default the one for data of the user
    max_total_mb
        The largest size of all files together, in MB
    enabled
        If False, nothing is saved
    """

    def __init__(
        self,
        name: str,
        directory: Path | None = None,
        max_total_mb: float = 1000,
        enabled: bool = True,
    ) -> None:
        if directory is None:
            directory = Path(user_data_dir("hardware-control", "lbnl")) / "history"
        self.base = Path(directory) / name
        self.max_total_mb = max_total_mb
        self.enabled = enabled
        self._directory: Path | None = None
        self._lock: QLockFile | None = None

    @property
    def directory(self) -> Path | None:
        """The directory with the files, or None if it cannot be used.

        If the same program runs twice, the second one uses its own directory.
        """
        if self._directory is None and self.enabled:
            for number in range(1, 100):
                directory = self.base
                if number > 1:
                    directory = self.base.with_name(f"{self.base.name}-{number}")
                try:
                    directory.mkdir(parents=True, exist_ok=True)
                except OSError as e:
                    self._disable(e)
                    return None
                lock = QLockFile(str(directory / "lock"))
                # only the end of the other program makes a lock invalid, not its age
                lock.setStaleLockTime(0)
                if lock.tryLock(0):
                    self._directory, self._lock = directory, lock
                    break
                if lock.error() != QLockFile.LockError.LockFailedError:
                    self._disable(f"cannot create files in {directory}")
                    return None
        return self._directory

    def _disable(self, reason) -> None:
        logger.error(f"No history of the data is kept: {reason}")
        self.enabled = False

    def limit_size(self) -> None:
        """Delete the oldest data if the files are too large. Runs in the thread."""
        if self._directory is None:
            return
        limit = self.max_total_mb * MB
        for _ in range(100):
            files = [f for f in self._directory.glob("*.sqlite") if f.is_file()]
            total = sum(f.stat().st_size for f in files)
            if total <= limit or not files:
                return
            # a bit more, so that this is not needed each time
            too_much = total - 0.95 * limit
            oldest, oldest_time = files[0], math.inf
            for file in files:
                try:
                    times = sqlite.time_range(file)
                except FormatError:
                    times = None
                # what is empty or damaged goes first
                first = -math.inf if times is None else times[0]
                if first < oldest_time:
                    oldest, oldest_time = file, first
            if oldest_time == -math.inf:
                oldest.unlink()
            else:
                # in small parts, since another file may have the next oldest data
                part = min(too_much, 0.05 * limit)
                sqlite.delete_oldest(oldest, max(1, math.ceil(part)))

    def close(self) -> None:
        """Let another program use the directory."""
        if self._lock is not None:
            self._lock.unlock()
        self._lock = self._directory = None
