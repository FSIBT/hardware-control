"""Datasets in Parquet files, e.g. for large data that is analysed with other programs.

The columns are named by their keys. A column with values of different types, or with
arrays, is saved as JSON. Needs the package pyarrow.
"""

from collections.abc import Iterable
import json
from pathlib import Path
from typing import Any

from .common import (
    FormatError,
    Info,
    Table,
    add_types,
    from_text,
    is_clean_text,
    merge_tables,
    plain,
    replace_file,
    to_text,
)

SUFFIXES = (".parquet",)
INFO = b"hardware-control"
ENCODING = b"hardware-control-encoding"
MAX_INT = 2**63


def _pyarrow():
    try:
        import pyarrow
        import pyarrow.parquet
    except ImportError as e:
        raise ImportError(
            "Parquet files need pyarrow: pip install 'hardware-control[parquet]'"
        ) from e
    return pyarrow


require = _pyarrow


def _to_arrow(pa, name: str, values: list, declared: str | None) -> tuple:
    """Return the field and the array for a column."""
    values = [plain(value) for value in values]
    types = {type(value) for value in values if value is not None}
    arrow_types = {
        float: pa.float64(),
        int: pa.int64(),
        bool: pa.bool_(),
        str: pa.string(),
    }
    if not types:
        by_name = {t.__name__: arrow for t, arrow in arrow_types.items()}
        arrow_type = by_name.get(declared, pa.string())
    elif len(types) == 1 and (python_type := types.pop()) in arrow_types:
        arrow_type = arrow_types[python_type]
        given = [value for value in values if value is not None]
        if python_type is int and not all(-MAX_INT <= v < MAX_INT for v in given):
            arrow_type = None
        if python_type is str and not all(map(is_clean_text, given)):
            arrow_type = None
    else:
        arrow_type = None
    if arrow_type is not None:
        return pa.field(name, arrow_type), pa.array(values, arrow_type)
    values = [None if value is None else to_text(value) for value in values]
    field = pa.field(name, pa.string(), metadata={ENCODING: b"json"})
    return field, pa.array(values, pa.string())


def write(path: Path, table: Table) -> None:
    """Write a new file, or replace the old one once the new one is complete."""
    pa = _pyarrow()
    info = Info(
        table.info.dataset, add_types(table.info.columns, table.data), table.info.runs
    )
    columns = [_to_arrow(pa, c.key, table.data[c.key], c.type) for c in info.columns]
    schema = pa.schema(
        [field for field, _ in columns],
        metadata={INFO: json.dumps(info.as_dict()).encode()},
    )
    arrow_table = pa.Table.from_arrays([array for _, array in columns], schema=schema)
    with replace_file(path, "wb") as file:
        pa.parquet.write_table(arrow_table, file)


def append(path: Path, table: Table) -> None:
    """Add rows to a file, which writes the whole file again."""
    path = Path(path)
    if path.exists() and path.stat().st_size:
        table = merge_tables([read(path), table], same_units=True)
    write(path, table)


def _open(path: Path) -> tuple[Any, Info]:
    pa = _pyarrow()
    # otherwise a missing file has the same error as a damaged one
    with open(path, "rb"):
        pass
    try:
        file = pa.parquet.ParquetFile(path)
        info = json.loads(file.schema_arrow.metadata[INFO])
    except (pa.ArrowInvalid, TypeError, KeyError, ValueError) as e:
        raise FormatError(f"{path} is not a dataset of hardware-control: {e}") from e
    return file, Info.from_dict(info)


def read_info(path: Path) -> Info:
    """Return the name of the dataset and the columns, without the data."""
    file, info = _open(path)
    file.close()
    return info


def read(
    path: Path,
    start: float | None = None,
    end: float | None = None,
    keys: Iterable[str] | None = None,
) -> Table:
    """Return the rows from start to end, by default all."""
    file, info = _open(path)
    with file:
        arrow_table = file.read()
    data = {}
    for key in info.keys:
        values = arrow_table.column(key).to_pylist()
        if (arrow_table.schema.field(key).metadata or {}).get(ENCODING) == b"json":
            values = [None if value is None else from_text(value) for value in values]
        data[key] = values
    return Table(info, data).between(start, end).only(keys)
