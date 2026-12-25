"""Save and load datasets in different file formats.

All formats return the same values and types that were saved, with a few exceptions: a
tuple becomes a list, a number of numpy one of Python, and an object of an unknown type
becomes text.
"""

from collections.abc import Iterable
import datetime
import os
from pathlib import Path
import re
import tempfile
from types import ModuleType

from . import csv_file, hdf5, parquet, sqlite
from .common import (
    TIME,
    Column,
    DifferentFile,
    FormatError,
    Info,
    NewerFormat,
    Table,
    merge_info,
    merge_tables,
    pack,
    plain,
    replace_file,
)
from .whole import JSON, NPY, PICKLE, WholeFile

FORMATS: dict[str, ModuleType | WholeFile] = {
    "SQLITE": sqlite,
    "CSV": csv_file,
    "HDF5": hdf5,
    "PARQUET": parquet,
    "JSON": JSON,
    "PICKLE": PICKLE,
    "NPY": NPY,
}
# other names for a format: the endings of files, and TXT from version 4
FORMAT_NAMES = {
    **{name: name for name in FORMATS},
    **{s[1:].upper(): name for name, f in FORMATS.items() for s in f.SUFFIXES},
    "TXT": "CSV",
}
# formats that need to be written completely each time
WHOLE_FORMATS = frozenset({"PARQUET", "JSON", "PICKLE", "NPY"})


def format_of(path: str | Path) -> str:
    """Return the name of the format of a file from its ending.

    Raises
    ------
    FormatError
        If the ending is not known
    """
    name = FORMAT_NAMES.get(Path(path).suffix[1:].upper())
    if name is None or Path(path).suffix.lower() == ".txt":
        endings = ", ".join(s for f in FORMATS.values() for s in f.SUFFIXES)
        raise FormatError(f"{path}: unknown ending, use one of {endings}")
    return name


def complete_path(path: str | Path, file_format: str) -> Path:
    """Add the ending of the format to a filename, or replace that of another format."""
    path = Path(path)
    suffixes = FORMATS[file_format].SUFFIXES
    if path.suffix.lower() in suffixes:
        return path
    if path.suffix[1:].upper() in FORMAT_NAMES:
        return path.with_suffix(suffixes[0])
    # keep other endings, they are part of the name, e.g. "run.1"
    return path.with_name(path.name + suffixes[0])


def daily_path(path: Path, day: datetime.date) -> Path:
    """Add the date to the name of a file."""
    return path.with_name(f"{path.stem}-{day.isoformat()}{path.suffix}")


def _numbered(path: Path, number: int) -> Path:
    return path if number == 1 else path.with_name(f"{path.stem}-{number}{path.suffix}")


def append(file_format: str, path: Path, table: Table) -> Path:
    """Add rows to a file, and create it if needed.

    A file is never replaced. If it belongs to another dataset, is damaged, or cannot
    take new columns, the rows are written to a file with "-2" (or "-3", ...) in the name.

    Returns
    -------
    Path
        The file that was used
    """
    return append_rows(file_format, path, table)[0]


def append_rows(file_format: str, path: Path, table: Table) -> tuple[Path, int | None]:
    """Like :func:`append`, and also return the number of the first row in the file.

    This number is only known for SQLite, and None for the others.
    """
    path = Path(path)
    if len({len(values) for values in table.data.values()}) > 1:
        raise ValueError("the columns do not have the same length")
    path.parent.mkdir(parents=True, exist_ok=True)
    for number in range(1, 1000):
        candidate = _numbered(path, number)
        try:
            first = FORMATS[file_format].append(candidate, table)
        except (DifferentFile, FormatError):
            continue
        return candidate, first
    raise OSError(f"Too many files with the name {path}")


def save(
    file_format: str, path: Path, tables: Iterable[Table], info: Info | None = None
) -> None:
    """Write a complete file. An old one is replaced once the new one is complete.

    Parameters
    ----------
    info
        All columns, if the tables do not have the same ones. CSV needs it, since the
        names are in the first line.
    """
    module = FORMATS[file_format]
    if info is not None:
        tables = (Table(info, table.data) for table in tables)
    path = Path(path).resolve()
    if file_format in WHOLE_FORMATS:
        module.write(path, merge_tables(tables))
        return
    if file_format == "HDF5":
        hdf5.write(path, tables)
        return
    # in a directory next to the file, since SQLite creates more files
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=f".{path.name}.") as name:
        temporary = Path(name) / path.name
        for table in tables:
            module.append(temporary, table)
        if path.exists():
            temporary.chmod(path.stat().st_mode & 0o777)
        os.replace(temporary, path)


def load(path: str | Path, start=None, end=None, keys=None) -> Table:
    """Read a file in any of the formats.

    Parameters
    ----------
    path
        The filename. The format is taken from its ending.
    start, end
        Only read the rows between these times (in seconds since 1970)
    keys
        Only read these columns

    Raises
    ------
    FormatError
        If the file is damaged or not a dataset
    """
    return FORMATS[format_of(path)].read(Path(path), start, end, keys)


def load_info(path: str | Path) -> Info:
    """Return the name of the dataset and the columns of a file."""
    return FORMATS[format_of(path)].read_info(Path(path))


def related_files(path: Path, daily: bool) -> list[Path]:
    """Return the files that :func:`append` has written for a filename, oldest first."""
    stem = re.escape(path.stem) + (r"-(\d{4}-\d\d-\d\d)" if daily else "()")
    pattern = re.compile(rf"{stem}(?:-(\d+))?{re.escape(path.suffix)}")
    found = []
    if path.parent.is_dir():
        for file in path.parent.iterdir():
            if match := pattern.fullmatch(file.name):
                found.append((match[1], int(match[2] or 1), file))
    return [file for *_, file in sorted(found)]


__all__ = [
    "FORMATS",
    "FORMAT_NAMES",
    "TIME",
    "WHOLE_FORMATS",
    "Column",
    "DifferentFile",
    "FormatError",
    "Info",
    "NewerFormat",
    "Table",
    "append",
    "append_rows",
    "complete_path",
    "daily_path",
    "format_of",
    "load",
    "load_info",
    "merge_info",
    "merge_tables",
    "pack",
    "plain",
    "related_files",
    "replace_file",
    "save",
]
