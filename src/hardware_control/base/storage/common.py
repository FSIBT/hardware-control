"""What all file formats for datasets share: columns, tables, and values as text."""

import base64
from collections.abc import Iterable
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields, replace
import io
import json
import logging
import os
from pathlib import Path
import tempfile
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

TIME = "time:time"
# version of the files, to be able to read them if they change later
FORMAT_VERSION = 1


class FormatError(ValueError):
    """The file is damaged, or was not written by hardware-control."""


class NewerFormat(FormatError):
    """The file was written by a newer version of hardware-control."""


class DifferentFile(ValueError):
    """The file belongs to another dataset, or cannot take the new columns."""


@contextmanager
def replacing(filename: Path):
    """Return the path of a temporary file that replaces ``filename`` at the end.

    If writing fails or the program is stopped, the old file is kept.
    """
    # write to the target of a symbolic link instead of replacing the link
    filename = Path(filename).resolve()
    fd, name = tempfile.mkstemp(dir=filename.parent, prefix=f".{filename.name}.")
    os.close(fd)
    temporary = Path(name)
    try:
        yield temporary
        with open(temporary, "rb+") as file:
            os.fsync(file.fileno())
        # mkstemp makes the file private, use the normal permissions instead
        try:
            permissions = filename.stat().st_mode & 0o777
        except FileNotFoundError:
            umask = os.umask(0)
            os.umask(umask)
            permissions = 0o666 & ~umask
        temporary.chmod(permissions)
        temporary.replace(filename)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


@contextmanager
def replace_file(filename: Path, mode: str = "w", **kwargs):
    """Open a temporary file that replaces ``filename`` once it is complete."""
    with replacing(filename) as temporary, open(temporary, mode, **kwargs) as outfile:
        yield outfile


@dataclass(frozen=True)
class Column:
    """A column of a dataset.

    Parameters
    ----------
    key
        "instrument:parameter", or "time:time"
    name
        The name for people, e.g. "Heater voltage"
    unit
        The unit of the values, e.g. "V"
    type
        The type of the values: "float", "int", "bool", "str", "dict", "array", or
        None if it is not known. A column can still have other values.
    """

    key: str
    name: str = ""
    unit: str = ""
    type: str | None = None

    @property
    def label(self) -> str:
        """The name with the unit, e.g. "Heater voltage [V]"."""
        name = " ".join((self.name or self.key).split())
        return f"{name} [{self.unit}]" if self.unit else name


@dataclass
class Info:
    """What a file knows about its data.

    Parameters
    ----------
    dataset
        The name of the dataset
    columns
        The columns, in the order of the file
    runs
        One dictionary for each start of the program that wrote to the file, with the
        time ("started") and the settings of the instruments at this time
    """

    dataset: str = ""
    columns: list[Column] = field(default_factory=list)
    runs: list[dict] = field(default_factory=list)

    @property
    def keys(self) -> list[str]:
        return [column.key for column in self.columns]

    def as_dict(self) -> dict:
        return {
            "format": FORMAT_VERSION,
            "dataset": self.dataset,
            "columns": [asdict(column) for column in self.columns],
            "runs": self.runs,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Info":
        """Create it from the result of :meth:`as_dict`.

        Raises
        ------
        FormatError
            If the file has a newer format, or is damaged
        """
        try:
            check_version(data["format"])
            names = {f.name for f in fields(Column)}
            columns = [
                Column(**{k: v for k, v in column.items() if k in names})
                for column in data["columns"]
            ]
            return cls(data["dataset"], columns, list(data.get("runs", [])))
        except (KeyError, TypeError, AttributeError) as e:
            raise FormatError(f"the description of the columns is damaged: {e}") from e


def check_version(version: Any) -> None:
    """Raise a NewerFormat error if the file is from a newer version."""
    if not isinstance(version, int) or version > FORMAT_VERSION:
        raise NewerFormat(
            f"the file has the format {version}, please update hardware-control"
        )


@dataclass
class Table:
    """Rows of a dataset: a list of values for each column, all with the same length."""

    info: Info
    data: dict[str, list]

    def __len__(self) -> int:
        return len(next(iter(self.data.values()), ()))

    def part(self, start: int, end: int) -> "Table":
        """Return some of the rows."""
        return Table(self.info, {k: v[start:end] for k, v in self.data.items()})

    def between(self, start: float | None, end: float | None) -> "Table":
        """Return the rows from start to end, both are times in seconds."""
        if start is None and end is None:
            return self
        low = -float("inf") if start is None else start
        high = float("inf") if end is None else end
        rows = [
            i
            for i, t in enumerate(self.data.get(TIME, ()))
            if isinstance(t, int | float) and low <= t <= high
        ]
        return Table(self.info, {k: [v[i] for i in rows] for k, v in self.data.items()})

    def only(self, keys: Iterable[str] | None) -> "Table":
        """Return some of the columns; unknown ones are left out."""
        if keys is None:
            return self
        keys = set(keys)
        columns = [c for c in self.info.columns if c.key in keys]
        return Table(
            replace(self.info, columns=columns),
            {c.key: self.data[c.key] for c in columns},
        )


def merge_info(old: Info, new: Info, same_units: bool = True) -> Info:
    """Return what a file needs after adding rows with other columns.

    New columns are added at the end. Names and units are the latest ones, but the
    type stays the one of the file, since the values were written with it.

    Parameters
    ----------
    same_units
        If False, a column can have another unit than before, and gets the latest one

    Raises
    ------
    DifferentFile
        If the file belongs to another dataset, or a column has another unit
    """
    if old.dataset != new.dataset:
        raise DifferentFile(f"the file belongs to the dataset '{old.dataset}'")
    latest = {column.key: column for column in new.columns}
    columns = []
    for c in old.columns:
        if (now := latest.get(c.key)) is not None:
            if same_units and c.unit and now.unit and c.unit != now.unit:
                raise DifferentFile(
                    f"the unit of {c.key} is '{c.unit}' and not '{now.unit}'"
                )
            # the unit is not known before a remote instrument has connected
            c = replace(now, type=c.type, unit=now.unit or c.unit)
        columns.append(c)
    known = set(old.keys)
    columns += [c for c in new.columns if c.key not in known]
    started = {run.get("started") for run in old.runs}
    runs = old.runs + [run for run in new.runs if run.get("started") not in started]
    return Info(old.dataset, columns, runs)


def merge_tables(tables: Iterable[Table], same_units: bool = False) -> Table:
    """Put the rows of several tables below each other. Missing values are None.

    Parameters
    ----------
    same_units
        If True, a column with different units is an error, see :func:`merge_info`
    """
    info, data, length = None, {}, 0
    for table in tables:
        if info is None:
            info = table.info
        else:
            info = merge_info(info, table.info, same_units)
        for column in info.columns:
            values = data.setdefault(column.key, [None] * length)
            values.extend(table.data.get(column.key) or [None] * len(table))
        length += len(table)
    return Table(info or Info(), data)


# --- values ------------------------------------------------------------------


def plain(value: Any) -> Any:
    """Convert a value to one of the types that can be saved.

    These are None, bool, int, float, str, bytes, list, dict, and arrays. Something
    else is saved as text.
    """
    if value is None or type(value) in (float, int, bool, str, bytes, list, dict):
        return value
    if isinstance(value, np.generic):
        item = value.item()
        if isinstance(item, np.generic):  # Python has no such type, e.g. longdouble
            return float(item) if isinstance(item, np.floating) else str(item)
        return plain(item)
    if isinstance(value, np.ndarray):
        return value.tolist() if value.dtype.hasobject else value
    if isinstance(value, tuple):
        return list(value)
    for python_type in (int, float, str, bytes, dict, list):
        if isinstance(value, python_type):
            return python_type(value)
    return str(value)


def plain_key(key: Any) -> Any:
    """Convert a key of a dictionary like :func:`plain`, e.g. a tuple to text."""
    result = plain(key)
    return str(key) if isinstance(result, list | dict | np.ndarray) else result


def all_plain(value: Any) -> Any:
    """Convert a value like :func:`plain`, and also what is in lists and dictionaries."""
    value = plain(value)
    if isinstance(value, list):
        return [all_plain(v) for v in value]
    if isinstance(value, dict):
        return {plain_key(k): all_plain(v) for k, v in value.items()}
    return value


def type_of(value: Any) -> str | None:
    """The name of the type of a value for :class:`Column`."""
    if isinstance(value, np.ndarray):
        return "array"
    name = type(value).__name__
    return name if name in ("float", "int", "bool", "str", "dict") else None


def add_types(columns: list[Column], data: dict[str, list]) -> list[Column]:
    """Use the type of the first value for the columns without one."""
    return [
        column
        if column.type is not None
        else replace(
            column,
            type=type_of(
                next((v for v in data.get(column.key, ()) if v is not None), None)
            ),
        )
        for column in columns
    ]


def array_to_bytes(array: np.ndarray) -> bytes:
    """Return an array in the npy format."""
    out = io.BytesIO()
    np.save(out, array, allow_pickle=False)
    return out.getvalue()


def array_from_bytes(data: bytes) -> np.ndarray:
    """Reverse :func:`array_to_bytes`."""
    return np.load(io.BytesIO(data), allow_pickle=False)


def pack(value: Any) -> Any:
    """Convert a value to something that JSON knows, so that it can be reversed."""
    value = plain(value)
    if isinstance(value, np.ndarray):
        if value.dtype.kind in "biuf" and value.dtype.itemsize <= 8 and value.size:
            return {"__array__": value.tolist(), "dtype": value.dtype.str}
        data = base64.b64encode(array_to_bytes(value)).decode()
        return {"__npy__": data}
    if isinstance(value, bytes):
        return {"__bytes__": base64.b64encode(value).decode()}
    if isinstance(value, dict):
        if all(type(k) is str and not k.startswith("__") for k in value):
            return {k: pack(v) for k, v in value.items()}
        return {"__items__": [[pack(plain_key(k)), pack(v)] for k, v in value.items()]}
    if isinstance(value, list):
        return [pack(v) for v in value]
    return value


def unpack(value: Any) -> Any:
    """Reverse :func:`pack`."""
    if isinstance(value, list):
        return [unpack(v) for v in value]
    if isinstance(value, dict):
        if "__array__" in value:
            return np.array(value["__array__"], dtype=np.dtype(value["dtype"]))
        if "__npy__" in value:
            return array_from_bytes(base64.b64decode(value["__npy__"]))
        if "__bytes__" in value:
            return base64.b64decode(value["__bytes__"])
        if "__items__" in value:
            return {unpack(k): unpack(v) for k, v in value["__items__"]}
        return {k: unpack(v) for k, v in value.items()}
    return value


def to_text(value: Any) -> str:
    """Return any value as JSON in one line. NaN and infinity are allowed."""
    return json.dumps(pack(value))


def from_text(text: str) -> Any:
    """Reverse :func:`to_text`."""
    return unpack(json.loads(text))


def is_clean_text(value: str) -> bool:
    """False for text that cannot be saved as UTF-8."""
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True
