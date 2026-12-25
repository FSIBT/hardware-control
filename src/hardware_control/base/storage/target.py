"""Write the rows of datasets to files, in a thread of its own."""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
import datetime
import logging
import math
from pathlib import Path
import queue
import threading
import time

from platformdirs import user_data_dir
from PyQt6.QtCore import QLockFile

from . import append_rows, complete_path, daily_path, related_files, sqlite
from .common import TIME, FormatError, NewerFormat, Table
from .sqlite import Part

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


@dataclass
class Segment:
    """Rows of this program that are next to each other in a file."""

    file: Path
    # numbers of the rows, counted from the start of the program. The last one is not
    # part of it, as for a slice
    start: int
    end: int
    # the number of the first one in the file
    file_row: int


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
        # rows that are no longer in the dataset, or that will not be written again by
        # it, with the number of the first one
        self.leftover: list[tuple[int, Table]] = []
        # where the rows of this program are, only for SQLite
        self.segments: list[Segment] = []
        # the last file that was used, and when, as in time.monotonic()
        self.current_file: Path | None = None
        self.last_write: float | None = None

    def write(self, table: Table | None = None, first_row: int = 0) -> None:
        """Write rows, runs in the thread. If this fails, they are written again later.

        Rows that are already in the file are left out, and ``leftover`` is written
        before the others.

        Parameters
        ----------
        first_row
            The number of the first row of the table
        """
        try:
            while self.leftover:
                self._write(*self.leftover[0])
                del self.leftover[0]
            if table is not None:
                self._write(first_row, table)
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

    def _write(self, first_row: int, table: Table) -> None:
        if (done := self.next_row - first_row) > 0:
            first_row, table = self.next_row, table.part(done, len(table))
        if not len(table):
            return
        for day, part in by_day(table) if self.daily else [(None, table)]:
            path = self.path if day is None else daily_path(self.path, day)
            file, file_row = append_rows(self.file_format, path, part)
            self.current_file = file
            end = first_row + len(part)
            if file_row is not None:
                self._add_segment(Segment(file, first_row, end, file_row))
            # last, since the dataset then can remove the rows from memory
            self.next_row = first_row = end

    def _add_segment(self, new: Segment) -> None:
        """Remember where rows are."""
        segments = []
        for old in self.segments:
            # The numbers in a file start again if all rows were deleted
            if (
                old.file == new.file
                and old.file_row + old.end - old.start > new.file_row
            ):
                old = Segment(
                    old.file,
                    old.start,
                    old.start + new.file_row - old.file_row,
                    old.file_row,
                )
            if old.end > old.start:
                segments.append(old)
        last = segments[-1] if segments else None
        if (
            last is not None
            and last.file == new.file
            and last.end == new.start
            and last.file_row + last.end - last.start == new.file_row
        ):
            new = Segment(last.file, last.start, new.end, last.file_row)
            segments.pop()
        # a new list, since other threads read the old one
        self.segments = [*segments, new]

    def files(self, dataset: str) -> list[Path]:
        """Return all files with data of the dataset. Only for SQLite."""
        found = []
        for file in related_files(self.path, self.daily):
            try:
                if sqlite.read_info(file).dataset == dataset:
                    found.append(file)
            except (FormatError, FileNotFoundError):
                pass
        return found

    def parts_before(self, dataset: str, before: float) -> list[Part]:
        """Return the rows from before the start of the program. Only for SQLite.

        Parameters
        ----------
        before
            Only return rows from before this time
        """
        parts = []
        for file in self.files(dataset):
            own = [s.file_row for s in self.segments if s.file == file]
            parts.append(Part(file, None, min(own) - 1 if own else None, before))
        return parts


def older_parts(
    targets: Iterable[Target], dataset: str, start: int, end: int, before: bool
) -> list[Part]:
    """Return where the rows of a dataset are that are not in memory, each only once.

    Parameters
    ----------
    targets
        Where the dataset was saved, the most important one first
    dataset
        The name of the dataset
    start, end
        The numbers of the rows, counted from the start of the program
    before
        Also return the rows from before the start of the program
    """
    targets = [t for t in targets if t.file_format == "SQLITE"]
    parts = []
    first = math.inf
    for target in targets if before else ():
        found = target.parts_before(dataset, first)
        times = [r for p in found if (r := _time_range(p)) is not None]
        first = min([first, *(r[0] for r in times)])
        parts = found + parts
    segments = [segment for target in targets for segment in target.segments]
    while start < end:
        here = [s for s in segments if s.start <= start < s.end]
        if here:
            best = max(here, key=lambda s: s.end)
            stop = min(best.end, end)
            offset = best.file_row - best.start
            parts.append(Part(best.file, start + offset, stop - 1 + offset))
            start = stop
        else:  # not saved, e.g. since the history was switched off
            start = min((s.start for s in segments if s.start > start), default=end)
    return parts


def _time_range(part: Part) -> tuple[float, float] | None:
    try:
        return sqlite.time_range(part)
    except (FormatError, FileNotFoundError):
        return None


def read_older(
    parts: Iterable[Part],
    start: float | None = None,
    end: float | None = None,
    keys: Iterable[str] | None = None,
) -> Iterator[Table]:
    """Return the rows from start to end in tables that fit in memory."""
    for part in parts:
        try:
            for table in sqlite.read_parts(part, start, end, keys):
                if len(table):
                    yield table
        except FileNotFoundError:
            pass  # the history was too large, or the user deleted the file
        except FormatError as e:
            logger.error(f"Cannot read the older data in {part.file}: {e}")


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
        newer = set()
        for _ in range(100):
            files = [f for f in self._directory.glob("*.sqlite") if f.is_file()]
            files = [f for f in files if f not in newer]
            total = sum(f.stat().st_size for f in files)
            if total <= limit or not files:
                return
            # a bit more, so that this is not needed each time
            too_much = total - 0.95 * limit
            oldest, oldest_time = None, math.inf
            for file in files:
                try:
                    times = sqlite.time_range(file)
                except NewerFormat:
                    # A newer version of the program takes care of it
                    newer.add(file)
                    continue
                except FormatError:
                    times = None
                # what is empty or damaged goes first
                first = -math.inf if times is None else times[0]
                if first < oldest_time:
                    oldest, oldest_time = file, first
            if newer.intersection(files):
                continue  # again without these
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
