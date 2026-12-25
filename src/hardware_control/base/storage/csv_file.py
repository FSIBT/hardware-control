"""Datasets as text with commas.

The file starts with comment lines, which describe the columns in the JSON format. The
first line after them has the names. A cell without anything is None. What would not be
clear, e.g. an empty text, a line break, or an array, is written as ``json:...``.

To read a file with pandas, use ``pandas.read_csv(filename, comment="#")``.
"""

from collections.abc import Iterable, Iterator
import csv
from dataclasses import asdict
import json
import logging
import os
from pathlib import Path
from typing import Any

from .common import (
    FORMAT_VERSION,
    Column,
    DifferentFile,
    FormatError,
    Info,
    Table,
    add_types,
    check_version,
    from_text,
    is_clean_text,
    merge_info,
    plain,
    to_text,
)

logger = logging.getLogger(__name__)

SUFFIXES = (".csv",)
FIRST_LINE = "# hardware-control dataset "
JSON_MARK = "json:"

# a cell with an array can be long, the default is 128 kB
csv.field_size_limit(2**31 - 1)


def _parse_number(text: str) -> Any:
    """Return True, False, a number, or the text itself."""
    if text in ("True", "False"):
        return text == "True"
    for number_type in (int, float):
        try:
            return number_type(text)
        except ValueError:
            pass
    return text


def decode(text: str, column_type: str | None) -> Any:
    """Reverse :func:`encode`."""
    if text == "":
        return None
    if text.startswith(JSON_MARK):
        return from_text(text[len(JSON_MARK) :])
    return text if column_type == "str" else _parse_number(text)


def encode(value: Any, column_type: str | None) -> str:
    """Convert a value to text, so that :func:`decode` returns the same one."""
    value = plain(value)
    if value is None:
        return ""
    if isinstance(value, float | int):  # also bool
        if column_type != "str":
            return repr(value)
    elif isinstance(value, str) and (
        value
        and is_clean_text(value)
        and value.isprintable()
        and value.strip() == value
        and not value.startswith(JSON_MARK)
        and (column_type == "str" or _parse_number(value) is value)
    ):
        return value
    return JSON_MARK + to_text(value)


def _quote(text: str) -> str:
    """Add quotes to a cell if it needs them."""
    # pandas would take the rest of the line as a comment after a #
    if any(character in text for character in ',"#'):
        return '"' + text.replace('"', '""') + '"'
    return text


def _header(info: Info) -> str:
    labels = [column.label for column in info.columns]
    lines = [f"{FIRST_LINE}{FORMAT_VERSION}", f"# {json.dumps(info.dataset)}"]
    lines += [f"# {json.dumps(asdict(column))}" for column in info.columns]
    lines.append(
        ",".join(
            # the key too if the name is not clear
            _quote(label if labels.count(label) == 1 else f"{label} ({column.key})")
            for label, column in zip(labels, info.columns, strict=True)
        )
    )
    return "\n".join(lines) + "\n"


def _read_header(file, path: Path) -> Info:
    """Read the lines before the data."""
    try:
        first = file.readline()
        if not first.startswith(FIRST_LINE):
            raise FormatError(f"{path} is not a dataset of hardware-control")
        check_version(int(first[len(FIRST_LINE) :]))
        info = Info(json.loads(file.readline().removeprefix("# ")))
        while (line := file.readline()).startswith("# "):
            info.columns.append(Column(**json.loads(line[2:])))
        if len(next(csv.reader([line]), ())) != len(info.columns):
            raise FormatError(f"{path}: the header is damaged")
        return info
    except FormatError:
        raise
    except (ValueError, TypeError) as e:
        raise FormatError(f"{path}: the header is damaged: {e}") from e


def read_info(path: Path) -> Info:
    """Return the name of the dataset and the columns, without the data."""
    with open(path, encoding="utf-8", newline="") as file:
        return _read_header(file, path)


def _last_line(path: Path) -> tuple[int, bytes]:
    """Return where the last line starts, and the line."""
    with open(path, "rb") as file:
        position = file.seek(0, os.SEEK_END)
        line = b""
        while position > 0:
            size = min(position, 65536)
            position -= size
            file.seek(position)
            line = file.read(size) + line
            # a line break at the very end belongs to the last line
            if (found := line.rfind(b"\n", 0, -1)) >= 0:
                return position + found + 1, line[found + 1 :]
        return 0, line


def _repair_end(path: Path) -> None:
    """Remove half a line, which is there if the program was killed while writing.

    It can look complete, but the last number may have lost some of its digits.
    """
    start, line = _last_line(path)
    if line.endswith((b"\n", b"\r")):
        return
    text = line.decode(errors="replace")
    logger.warning(f"The last line of {path} is not complete, removing it: {text}")
    os.truncate(path, start)


def _complete_lines(file: Iterable[str], path: Path) -> Iterator[str]:
    """Return all lines, but not half a line at the end."""
    for line in file:
        if line.endswith(("\n", "\r")):
            yield line
        else:
            logger.warning(
                f"The last line of {path} is not complete, leaving it out: {line}"
            )


def append(path: Path, table: Table) -> None:
    """Add rows to a file, and create it if needed.

    Raises
    ------
    DifferentFile
        If there are new columns, since they cannot be added to a file
    """
    path = Path(path)
    if path.exists() and path.stat().st_size:
        info = read_info(path)
        if len(merge_info(info, table.info).columns) > len(info.columns):
            raise DifferentFile("a CSV file cannot take new columns")
        _repair_end(path)
        size, text = path.stat().st_size, ""
    else:
        info = Info(table.info.dataset, add_types(table.info.columns, table.data))
        size, text = 0, _header(info)
    length = len(table)
    columns = [
        [_quote(encode(v, column.type)) for v in table.data[column.key]]
        if column.key in table.data
        else [""] * length
        for column in info.columns
    ]
    text += "".join(",".join(row) + "\n" for row in zip(*columns, strict=True))
    try:
        with open(path, "a", encoding="utf-8", newline="") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
    except OSError:
        # e.g. a full disk: no half rows, the same rows are written again later
        if path.exists():
            os.truncate(path, size)
        raise


def read(
    path: Path,
    start: float | None = None,
    end: float | None = None,
    keys: Iterable[str] | None = None,
) -> Table:
    """Return the rows from start to end, by default all."""
    with open(path, encoding="utf-8", newline="") as file:
        info = _read_header(file, path)
        rows, damaged = [], 0
        try:
            for row in csv.reader(_complete_lines(file, path)):
                if len(row) == len(info.columns):
                    rows.append(row)
                else:
                    damaged += 1
            data = {
                column.key: [decode(row[i], column.type) for row in rows]
                for i, column in enumerate(info.columns)
            }
        except (ValueError, csv.Error) as e:
            raise FormatError(f"{path} is damaged: {e}") from e
    if damaged:
        logger.warning(f"{path}: {damaged} lines are not complete and are left out")
    return Table(info, data).between(start, end).only(keys)
