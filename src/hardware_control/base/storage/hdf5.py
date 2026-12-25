"""Datasets in HDF5 files.

Each column is an array with its key as the name ("/" is replaced by "_"). The group
"_state" has a number for each value: 0 for a normal value, 1 for None, 2 for a value that
does not fit in the array and is in the group "_other" as JSON, and 3 for a whole number
in an array of floats. Needs the package h5py.

A program that is stopped while it writes to an HDF5 file can damage all of it, and the
library does not always report a full disk. Rows are
therefore added to a copy in memory, which then replaces the file. This takes longer for a
large file, so use a new file every day if there is a lot of data.
"""

from collections.abc import Iterable
import io
import json
from pathlib import Path
from typing import Any

import numpy as np

from .common import (
    Column,
    FormatError,
    Info,
    Table,
    add_types,
    from_text,
    is_clean_text,
    merge_info,
    plain,
    replace_file,
    to_text,
)

SUFFIXES = (".h5", ".hdf5", ".hdf")
VALUE, NONE, OTHER, WHOLE_NUMBER = range(4)
MAX_INT = 2**63
# whole numbers up to this are exact as a float
EXACT_INT = 2**53
CHUNK = 1024


def _h5py():
    try:
        import h5py
    except ImportError as e:
        raise ImportError(
            "HDF5 files need h5py: pip install 'hardware-control[hdf5]'"
        ) from e
    return h5py


require = _h5py


def _open(path: Path):
    """Open a file for reading."""
    h5py = _h5py()
    # otherwise a missing file has the same error as a damaged one
    with open(path, "rb"):
        pass
    if not h5py.is_hdf5(path):
        raise FormatError(f"{path} is not an HDF5 file")
    try:
        file = h5py.File(path, "r")
    except OSError as e:
        if e.errno is None:  # not an error of the computer
            raise FormatError(f"{path} is damaged: {e}") from e
        raise
    if "_info" not in file:
        file.close()
        raise FormatError(f"{path} is not a dataset of hardware-control")
    return file


def _read_info(file) -> Info:
    return Info.from_dict(json.loads(file["_info"].asstr()[()]))


def _write_info(file, info: Info) -> None:
    if "_info" in file:
        del file["_info"]
    file.create_dataset("_info", data=json.dumps(info.as_dict()), dtype=_text_type())


def _text_type():
    return _h5py().string_dtype()


def _add_column(file, column: Column, rows: int) -> None:
    """Create the arrays for a column, in which all rows so far are None."""
    base = name = column.key.replace("/", "_").replace("\0", "") or "_"
    number = 1
    while name in file or name in (".", "_state", "_other", "_info"):
        number += 1
        name = f"{base} {number}"
    types = {
        "bool": np.int8,
        "float": np.float64,
        "int": np.int64,
        "str": _text_type(),
    }
    new = {"maxshape": (None,), "chunks": (CHUNK,)}
    data = file.create_dataset(
        name, (rows,), dtype=types.get(column.type, np.float64), **new
    )
    data.attrs["key"] = column.key
    data.attrs["name"] = column.name
    data.attrs["unit"] = column.unit
    file.create_dataset(f"_state/{name}", (rows,), np.int8, fillvalue=NONE, **new)
    file.create_dataset(f"_other/{name}/row", (0,), np.int64, **new)
    file.create_dataset(f"_other/{name}/value", (0,), _text_type(), **new)


def _split(values: list, column_type: str | None) -> tuple[list, list, list, list]:
    """Return the values for the array, their states, and the other rows and values."""
    empty = "" if column_type == "str" else 0
    array, states, rows, others = [], [], [], []
    for i, value in enumerate(map(plain, values)):
        state = OTHER
        if value is None:
            state = NONE
        elif column_type == "str":
            # HDF5 ends a text at a zero character
            if type(value) is str and is_clean_text(value) and "\0" not in value:
                state = VALUE
        elif column_type == "bool":
            if type(value) is bool:
                state = VALUE
        elif column_type == "int":
            if type(value) is int and -MAX_INT <= value < MAX_INT:
                state = VALUE
        elif type(value) is float:
            state = VALUE
        elif type(value) is int and abs(value) <= EXACT_INT:
            state = WHOLE_NUMBER
        if state == OTHER:
            rows.append(i)
            others.append(to_text(value))
        array.append(value if state in (VALUE, WHOLE_NUMBER) else empty)
        states.append(state)
    return array, states, rows, others


def _extend(dataset, start: int, values: list) -> None:
    """Add values at the end."""
    dataset.resize((start + len(values),))
    if values:
        dataset[start:] = values


def append(path: Path, table: Table) -> None:
    """Add rows to a file, and create it if needed. Either all rows are added or none."""
    path = Path(path)
    if not path.exists() or not path.stat().st_size:
        write(path, [table])
        return
    # before the whole file is read, which can take a while
    merge_info(read_info(path), table.info)
    content = io.BytesIO(path.read_bytes())
    try:
        with _h5py().File(content, "r+") as file:
            _append(file, table, new=False)
    except (OSError, KeyError) as e:  # there are no other reasons in memory
        raise FormatError(f"{path} is damaged: {e}") from e
    _replace(path, content)


def write(path: Path, tables: Iterable[Table]) -> None:
    """Write a new file, or replace the old one once the new one is complete."""
    content = io.BytesIO()
    with _h5py().File(content, "w") as file:
        for i, table in enumerate(tables):
            _append(file, table, new=i == 0)
    _replace(path, content)


def _replace(path: Path, content: io.BytesIO) -> None:
    # The library of HDF5 can lose data or crash if the disk is full, Python cannot
    with replace_file(path, "wb") as file:
        file.write(content.getbuffer())


def _append(file, table: Table, new: bool) -> None:
    if new:
        file.attrs["rows"] = 0
        _write_info(file, Info(table.info.dataset))
    old = _read_info(file)
    info = merge_info(old, table.info)
    count = len(old.columns)
    info.columns[count:] = add_types(info.columns[count:], table.data)
    rows, length = int(file.attrs["rows"]), len(table)
    for column in info.columns[count:]:
        _add_column(file, column, rows)
    if info != old:
        _write_info(file, info)
    names = _names(file)
    for column in info.columns:
        name = names[column.key]
        values = table.data.get(column.key) or [None] * length
        array, states, other_rows, others = _split(values, column.type)
        _extend(file[name], rows, array)
        _extend(file[f"_state/{name}"], rows, states)
        row, value = file[f"_other/{name}/row"], file[f"_other/{name}/value"]
        used = row.shape[0]
        _extend(row, used, [rows + i for i in other_rows])
        _extend(value, used, others)
    file.attrs["rows"] = rows + length


def _names(file) -> dict[str, str]:
    """Return the name of the array for each key."""
    return {file[name].attrs["key"]: name for name in file if "key" in file[name].attrs}


def _read_column(file, name: str, rows: int, column_type: str | None) -> list[Any]:
    data = file[name]
    values = (data.asstr() if column_type == "str" else data)[:rows].tolist()
    states = file[f"_state/{name}"][:rows]
    for i in np.flatnonzero(states):
        if states[i] == NONE:
            values[i] = None
        elif states[i] == WHOLE_NUMBER:
            values[i] = int(values[i])
    if column_type == "bool":
        values = [bool(v) if s == VALUE else v for v, s in zip(values, states)]
    other = file[f"_other/{name}"]
    for i, text in zip(other["row"][:], other["value"].asstr()[:], strict=True):
        if i < rows:
            values[i] = from_text(text)
    return values


def read_info(path: Path) -> Info:
    """Return the name of the dataset and the columns, without the data."""
    with _open(path) as file:
        return _read_info(file)


def read(
    path: Path,
    start: float | None = None,
    end: float | None = None,
    keys: Iterable[str] | None = None,
) -> Table:
    """Return the rows from start to end, by default all."""
    with _open(path) as file:
        info, names, rows = _read_info(file), _names(file), int(file.attrs["rows"])
        try:
            data = {
                c.key: _read_column(file, names[c.key], rows, c.type)
                for c in info.columns
            }
        except (KeyError, ValueError, OSError) as e:
            if isinstance(e, OSError) and e.errno is not None:
                raise
            raise FormatError(f"{path} is damaged: {e}") from e
    return Table(info, data).between(start, end).only(keys)
