"""Datasets in SQLite files, the default format.

The table "data" has a column for each column of the dataset, with the key as the name.
Numbers and text are saved as they are. In a column for bool, 0 and 1 are False and True.
What SQLite cannot save, e.g. NaN, is saved as a BLOB with JSON, and arrays in the npy
format.
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
import json
import math
from pathlib import Path
import sqlite3
from typing import Any, NamedTuple

import numpy as np

from ..reduce import MAX_POINTS, Series, as_number, from_extremes, join, slice_width
from .common import (
    TIME,
    Column,
    DifferentFile,
    FormatError,
    Info,
    Table,
    add_types,
    array_from_bytes,
    array_to_bytes,
    check_version,
    from_text,
    is_clean_text,
    merge_info,
    merge_tables,
    plain,
    to_text,
)

SUFFIXES = (".sqlite", ".sqlite3", ".db")
APPLICATION_ID = 0x48434453  # "HCDS"
NPY_MAGIC = b"\x93NUMPY"
MAX_INT = 2**63
# the number of columns SQLite allows
MAX_COLUMNS = 2000
# how long to wait for another program that uses the file, in seconds
TIMEOUT = 10


class Part(NamedTuple):
    """Some of the rows of a file, see the functions below."""

    file: Path
    # the numbers of the first and the last row in the file, None for no limit
    first: int | None = None
    last: int | None = None
    # only rows before this time
    before: float = math.inf


def encode(value: Any, column_type: str | None) -> Any:
    """Convert a value for SQLite, so that :func:`decode` returns the same one."""
    value = plain(value)
    if value is None:
        return None
    if isinstance(value, bool):
        if column_type == "bool":
            return int(value)
    elif isinstance(value, float):
        if not math.isnan(value):
            return value
    elif isinstance(value, int):
        if -MAX_INT <= value < MAX_INT and column_type != "bool":
            return value
    elif isinstance(value, str):
        if is_clean_text(value):
            return value
    elif isinstance(value, np.ndarray):
        return array_to_bytes(value)
    return to_text(value).encode()


def decode(value: Any, column_type: str | None) -> Any:
    """Reverse :func:`encode`."""
    if isinstance(value, bytes):
        if value.startswith(NPY_MAGIC):
            return array_from_bytes(value)
        return from_text(value.decode())
    if column_type == "bool" and isinstance(value, int):
        return bool(value)
    return value


def quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


@contextmanager
def connect(path: Path, read_only: bool = False):
    """Open a file, and close it at the end.

    Raises
    ------
    FormatError
        If it is not a dataset, or damaged. Errors that may go away, e.g. a full disk or
        a file that is in use, are raised as sqlite3.OperationalError or OSError.
    """
    connection = None
    try:
        if read_only:
            uri = Path(path).resolve().as_uri() + "?mode=ro"
            connection = sqlite3.connect(
                uri, uri=True, timeout=TIMEOUT, isolation_level=None
            )
        else:
            connection = sqlite3.connect(path, timeout=TIMEOUT, isolation_level=None)
        yield connection
    except (sqlite3.OperationalError, sqlite3.ProgrammingError):
        raise
    except sqlite3.DatabaseError as e:
        raise FormatError(f"{path}: {e}") from e
    finally:
        if connection is not None:
            connection.close()


@contextmanager
def reading(path: Path):
    """Open a file for reading."""
    if not Path(path).is_file():
        raise FileNotFoundError(f"There is no file {path}")
    try:
        with connect(path, read_only=True) as connection:
            # everything below sees the same state of the file
            connection.execute("BEGIN")
            check(connection, path)
            yield connection
        return
    except sqlite3.OperationalError as e:
        if "readonly" not in str(e):
            raise
    # the program that wrote it was killed: SQLite has to undo half a write first
    with connect(path) as connection:
        check(connection, path)
    with connect(path, read_only=True) as connection:
        connection.execute("BEGIN")
        check(connection, path)
        yield connection


def check(connection: sqlite3.Connection, path: Path) -> None:
    """Raise a FormatError if this is not one of our files."""
    if connection.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
        raise FormatError(f"{path} is not a dataset of hardware-control")
    check_version(connection.execute("PRAGMA user_version").fetchone()[0])


def _is_empty(connection: sqlite3.Connection) -> bool:
    return not connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]


def _create(connection: sqlite3.Connection, info: Info) -> None:
    connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
    connection.execute("PRAGMA user_version = 1")
    connection.execute("CREATE TABLE info (name TEXT PRIMARY KEY, value TEXT)")
    connection.execute("INSERT INTO info VALUES ('dataset', ?)", (info.dataset,))
    connection.execute(
        "CREATE TABLE columns (position INTEGER PRIMARY KEY, column_name TEXT,"
        " key TEXT, name TEXT, unit TEXT, type TEXT)"
    )
    connection.execute("CREATE TABLE runs (started REAL PRIMARY KEY, info TEXT)")
    connection.execute("CREATE TABLE data (row INTEGER PRIMARY KEY)")


def _read_columns(connection: sqlite3.Connection) -> list[tuple[str, Column]]:
    """Return the name in the table "data" and the description of all columns."""
    return [
        (name, Column(*column))
        for name, *column in connection.execute(
            "SELECT column_name, key, name, unit, type FROM columns ORDER BY position"
        )
    ]


def _read_info(connection: sqlite3.Connection) -> Info:
    (dataset,) = connection.execute(
        "SELECT value FROM info WHERE name = 'dataset'"
    ).fetchone()
    runs = connection.execute("SELECT info FROM runs ORDER BY started")
    columns = [column for _, column in _read_columns(connection)]
    return Info(dataset, columns, [json.loads(run) for (run,) in runs])


def _add_columns(connection: sqlite3.Connection, columns: list[Column]) -> None:
    """Add columns to the table "data"."""
    # upper and lower case are the same for SQLite, but not for us
    used = {name.casefold() for name, _ in _read_columns(connection)} | {"row"}
    if len(columns) >= MAX_COLUMNS:  # another file does not help
        raise ValueError(
            f"SQLite allows only {MAX_COLUMNS} columns, use another format"
        )
    if len(used) + len(columns) > MAX_COLUMNS:
        raise DifferentFile(f"SQLite allows only {MAX_COLUMNS} columns")
    for column in columns:
        base = name = column.key.replace("\0", "")
        number = 1
        while name.casefold() in used:
            number += 1
            name = f"{base} {number}"
        used.add(name.casefold())
        connection.execute(f"ALTER TABLE data ADD COLUMN {quoted(name)}")
        connection.execute(
            "INSERT INTO columns (column_name, key, name, unit, type)"
            " VALUES (?, ?, ?, ?, ?)",
            (name, column.key, column.name, column.unit, column.type),
        )
        if column.key == TIME:
            connection.execute(f"CREATE INDEX data_time ON data ({quoted(name)})")


def append(path: Path, table: Table) -> int:
    """Add rows to a file, and create it if needed. Either all rows are added or none.

    Returns
    -------
    int
        The number of the first new row in the file, the others follow
    """
    with connect(path) as connection:
        if new := _is_empty(connection):
            # give space back when old rows are deleted, only possible at the start
            connection.execute("PRAGMA auto_vacuum = INCREMENTAL")
        else:
            check(connection, path)
        connection.execute("BEGIN IMMEDIATE")
        try:
            if new:
                _create(connection, table.info)
            (last,) = connection.execute("SELECT max(row) FROM data").fetchone()
            _append(connection, table)
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
    return (last or 0) + 1


def _append(connection: sqlite3.Connection, table: Table) -> None:
    old = _read_info(connection)
    new = merge_info(old, table.info)
    if missing := new.columns[len(old.columns) :]:
        _add_columns(connection, add_types(missing, table.data))
    for before, after in zip(old.columns, new.columns, strict=False):
        if before != after:
            connection.execute(
                "UPDATE columns SET name = ?, unit = ? WHERE key = ?",
                (after.name, after.unit, after.key),
            )
    for run in new.runs[len(old.runs) :]:
        connection.execute(
            "INSERT OR IGNORE INTO runs VALUES (?, ?)",
            (run.get("started"), json.dumps(run)),
        )

    columns = [
        (name, column.type, table.data[column.key])
        for name, column in _read_columns(connection)
        if column.key in table.data
    ]
    names = ", ".join(quoted(name) for name, _, _ in columns)
    marks = ", ".join("?" * len(columns))
    values = [
        [encode(value, column_type) for value in column]
        for _, column_type, column in columns
    ]
    if columns:
        connection.executemany(
            f"INSERT INTO data ({names}) VALUES ({marks})", zip(*values, strict=True)
        )


def read_info(path: Path) -> Info:
    """Return the name of the dataset and the columns, without the data."""
    with reading(path) as connection:
        return _read_info(connection)


def _where_rows(part: Part, row: str = "row") -> str:
    """Return the condition for the rows of a part.

    With ``+row`` SQLite looks for the times first, and not for the rows.
    """
    conditions = ["1"]
    if part.first is not None:
        conditions.append(f"{row} >= {int(part.first)}")
    if part.last is not None:
        conditions.append(f"{row} <= {int(part.last)}")
    return " AND ".join(conditions)


def _as_part(path: Path | Part) -> Part:
    return path if isinstance(path, Part) else Part(Path(path))


def _where(
    connection: sqlite3.Connection, part: Part, start: float | None, end: float | None
) -> tuple[str, list]:
    """Return the condition for a time range, and its values."""
    if part.before < math.inf:
        before = math.nextafter(part.before, -math.inf)
        end = before if end is None else min(end, before)
    names = [name for name, column in _read_columns(connection) if column.key == TIME]
    conditions, values = [_where_rows(part)], []
    for sign, limit in ((">=", start), ("<=", end)):
        if limit is not None and names:
            conditions.append(f"{quoted(names[0])} {sign} ?")
            values.append(limit)
    return " AND ".join(conditions), values


def read_parts(
    path: Path | Part,
    start: float | None = None,
    end: float | None = None,
    keys: Iterable[str] | None = None,
    size: int = 20_000,
) -> Iterator[Table]:
    """Return the rows from start to end in parts, so that all fit in memory."""
    part = _as_part(path)
    with reading(part.file) as connection:
        info = _read_info(connection)
        wanted = None if keys is None else set(keys)
        columns = [
            (name, column)
            for name, column in _read_columns(connection)
            if wanted is None or column.key in wanted
        ]
        info.columns = [column for _, column in columns]
        if not columns:
            yield Table(info, {})
            return
        where, values = _where(connection, part, start, end)
        names = ", ".join(quoted(name) for name, _ in columns)
        cursor = connection.execute(
            f"SELECT {names} FROM data WHERE {where} ORDER BY row", values
        )
        first = True
        while (rows := cursor.fetchmany(size)) or first:
            first = False
            data = {
                column.key: [decode(row[i], column.type) for row in rows]
                for i, (_, column) in enumerate(columns)
            }
            yield Table(info, data)


def read(
    path: Path,
    start: float | None = None,
    end: float | None = None,
    keys: Iterable[str] | None = None,
) -> Table:
    """Return the rows from start to end, by default all."""
    return merge_tables(read_parts(path, start, end, keys))


def time_range(path: Path | Part) -> tuple[float, float] | None:
    """Return the time of the first and the last row, or None if there are no rows."""
    part = _as_part(path)
    with reading(part.file) as connection:
        where, values = _where(connection, part, None, None)
        for name, column in _read_columns(connection):
            if column.key == TIME:
                name = quoted(name)
                # two statements, so that SQLite uses the index
                first, last = (
                    connection.execute(
                        f"SELECT {function}({name}) FROM data WHERE {where}", values
                    ).fetchone()
                    for function in ("min", "max")
                )
                return None if first[0] is None else (first[0], last[0])
    return None


def delete_oldest(path: Path, size: int) -> int:
    """Delete the oldest rows, about ``size`` bytes, and make the file smaller.

    Returns
    -------
    int
        The number of rows that are left
    """
    with connect(path) as connection:
        check(connection, path)
        file_size = Path(path).stat().st_size
        first, last, count = connection.execute(
            "SELECT min(row), max(row), count(*) FROM data"
        ).fetchone()
        if not count:
            return 0
        share = min(1.0, size / max(file_size, 1))
        limit = first + math.ceil((last - first + 1) * share)
        connection.execute("DELETE FROM data WHERE row < ?", (limit,))
        connection.execute("PRAGMA incremental_vacuum").fetchall()
        return connection.execute("SELECT count(*) FROM data").fetchone()[0]


def delete_all(path: Path) -> None:
    """Delete all rows."""
    with connect(path) as connection:
        check(connection, path)
        connection.execute("DELETE FROM data")
        connection.execute("PRAGMA incremental_vacuum").fetchall()


def read_reduced(
    path: Path | Part,
    start: float,
    end: float,
    keys: Iterable[str],
    max_points: int = MAX_POINTS,
) -> dict[str, Series]:
    """Return the points to plot, see :func:`~hardware_control.base.reduce.reduce`.

    SQLite does most of the work, so that this is also possible for large files. A key
    that is not in the file is left out.
    """
    part = _as_part(path)
    with reading(part.file) as connection:
        columns = {column.key: name for name, column in _read_columns(connection)}
        keys = [key for key in keys if key in columns and key != TIME]
        if TIME not in columns or not keys:
            return {}
        t = quoted(columns[TIME])
        connection.create_function("as_number", 1, _text_as_number, deterministic=True)
        numbers = [_as_number(quoted(columns[key])) for key in keys]
        # an int in SQLite can be compared with infinity, but Python has to pass a float
        limits = (float(start), float(end))
        inside_part = _where_rows(part, "+row")
        if part.before < math.inf:
            inside_part += f" AND {t} < {part.before!r}"

        def rows(where: str, values=()) -> list[tuple]:
            query = (
                f"SELECT {t}, {', '.join(numbers)} FROM data"
                f" WHERE {inside_part} AND {where}"
            )
            return connection.execute(query, values).fetchall()

        def as_series(rows: list[tuple]) -> dict[str, Series]:
            table = np.array(rows, dtype=float).reshape(-1, len(keys) + 1)
            table = table[np.argsort(table[:, 0], kind="stable")]
            return {
                key: Series(table[:, 0], table[:, i + 1]) for i, key in enumerate(keys)
            }

        # the lines have to reach the edge of the plot
        before = as_series(rows(f"{t} < ? ORDER BY {t} DESC LIMIT 1", limits[:1]))
        after = as_series(rows(f"{t} > ? ORDER BY {t} LIMIT 1", limits[1:]))
        # one more to see if there are too many
        found = rows(f"{t} BETWEEN ? AND ? LIMIT {max_points + 1}", limits)
        if len(found) <= max_points:
            inside = as_series(found)
        else:
            inside = _extremes(
                connection, inside_part, t, numbers, keys, limits, max_points
            )
        return {key: join([before[key], inside[key], after[key]]) for key in keys}


def _text_as_number(value: str | bytes) -> float | None:
    number = as_number(decode(value, None))
    return None if math.isnan(number) else number


def _as_number(name: str) -> str:
    """Return SQL for a column as a number, or NULL if it is something else."""
    return (
        f"CASE typeof({name}) WHEN 'integer' THEN {name}"
        f" WHEN 'real' THEN CASE WHEN abs({name}) < 9e999 THEN {name} END"
        f" WHEN 'text' THEN as_number({name})"
        # e.g. a bool in a column for float, but not an array
        f" WHEN 'blob' THEN CASE WHEN length({name}) < 64 THEN as_number({name}) END"
        " END"
    )


def _extremes(
    connection: sqlite3.Connection,
    inside_part: str,
    t: str,
    numbers: list[str],
    keys: list[str],
    limits: tuple[float, float],
    max_points: int,
) -> dict[str, Series]:
    """Return the smallest and largest values of each slice."""
    where = f"FROM data WHERE {inside_part} AND {t} BETWEEN ? AND ?"
    (first,) = connection.execute(f"SELECT min({t}) {where}", limits).fetchone()
    (last,) = connection.execute(f"SELECT max({t}) {where}", limits).fetchone()
    width = slice_width(first, last, max_points)
    values = ", ".join(f"min({n}), max({n}), count({n})" for n in numbers)
    query = (
        f"SELECT min({t}), max({t}), count(*), {values} {where}"
        f" GROUP BY CAST({t} / ? AS INTEGER) ORDER BY 1"
    )
    table = np.array(
        connection.execute(query, (*limits, width)).fetchall(), dtype=float
    )
    return {
        key: from_extremes(
            table[:, 0],
            table[:, 1],
            table[:, 3 + 3 * i],
            table[:, 4 + 3 * i],
            table[:, 5 + 3 * i] < table[:, 2],
        )
        for i, key in enumerate(keys)
    }
