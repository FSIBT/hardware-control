"""Datasets in the formats JSON, pickle, and npy, which are always written completely.

All three have a dictionary with a list for each column. The key "_info" has the name of
the dataset and the description of the columns.
"""

from collections.abc import Iterable
import io
import json
from pathlib import Path
import pickle
from typing import Any

import numpy as np

from .common import (
    TIME,
    Column,
    FormatError,
    Info,
    Table,
    add_types,
    all_plain,
    merge_tables,
    pack,
    replace_file,
    unpack,
)

INFO = "_info"


class SafeUnpickler(pickle.Unpickler):
    """Read numbers, text, and arrays only.

    A pickle file can run any code when it is read, and a data file may come from
    somebody else.
    """

    ALLOWED = {
        ("collections", "defaultdict"),
        ("builtins", "list"),
        ("numpy", "ndarray"),
        ("numpy", "dtype"),
        ("_codecs", "encode"),
    }
    # these moved between versions of numpy
    ALLOWED_NUMPY = {"_reconstruct", "scalar", "_frombuffer"}

    def find_class(self, module: str, name: str) -> Any:
        if (module, name) in self.ALLOWED or (
            module.startswith("numpy.") and name in self.ALLOWED_NUMPY
        ):
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"{module}.{name} is not allowed in a data file")


def _to_dict(table: Table) -> dict:
    info = Info(
        table.info.dataset, add_types(table.info.columns, table.data), table.info.runs
    )
    data = {key: [all_plain(v) for v in values] for key, values in table.data.items()}
    return {**data, INFO: info.as_dict()}


def _from_dict(content: Any, path: Path) -> Table:
    if not isinstance(content, dict):
        raise FormatError(f"{path} is not a dataset of hardware-control")
    data = dict(content)
    if INFO in data:
        info = Info.from_dict(data.pop(INFO))
        if set(info.keys) != set(data):
            raise FormatError(f"{path}: the columns and their description differ")
        data = {key: data[key] for key in info.keys}
    else:
        # from version 4, with the time as text, and no name of the dataset
        info = Info("", [Column(key) for key in data])
        if TIME in data:
            data[TIME] = [float(t) for t in data[TIME]]
    lengths = {len(v) if isinstance(v, list) else None for v in data.values()}
    if None in lengths:
        raise FormatError(f"{path} is not a dataset of hardware-control")
    if len(lengths) > 1:
        raise FormatError(f"{path}: the columns do not have the same length")
    return Table(info, data)


def _write_json(file, content: dict) -> None:
    json.dump(pack_columns(content), file, ensure_ascii=True, indent=1)


def pack_columns(content: dict) -> dict:
    # the keys of the columns stay as they are, only the values are converted
    return {k: v if k == INFO else [pack(x) for x in v] for k, v in content.items()}


def _read_json(file) -> Any:
    content = json.load(file)
    if not isinstance(content, dict):
        return content
    return {k: v if k == INFO else unpack(v) for k, v in content.items()}


def _write_pickle(file, content: dict) -> None:
    pickle.dump(content, file)


def _read_pickle(file) -> Any:
    return SafeUnpickler(file).load()


def _write_npy(file, content: dict) -> None:
    np.save(file, content, allow_pickle=True)


def _read_npy(file) -> Any:
    # numpy can only read this with the normal pickle
    version = np.lib.format.read_magic(file)
    if version not in ((1, 0), (2, 0)):
        raise FormatError(f"unknown version {version} of the npy format")
    if version == (1, 0):
        header = np.lib.format.read_array_header_1_0(file)
    else:
        header = np.lib.format.read_array_header_2_0(file)
    if header[0] != () or header[2] != np.dtype(object):
        raise FormatError("the file has an array and not a dataset")
    return SafeUnpickler(file).load().item()


class WholeFile:
    """A format that is written completely each time."""

    def __init__(self, suffixes, write_file, read_file, binary) -> None:
        self.SUFFIXES = suffixes
        self._write_file = write_file
        self._read_file = read_file
        self._mode = {"mode": "wb"} if binary else {"mode": "w", "encoding": "utf-8"}
        self._binary = binary

    def write(self, path: Path, table: Table) -> None:
        """Write a new file, or replace the old one once the new one is complete."""
        content = _to_dict(table)
        with replace_file(path, **self._mode) as file:
            self._write_file(file, content)

    def append(self, path: Path, table: Table) -> None:
        """Add rows to a file, and create it if needed."""
        path = Path(path)
        if path.exists() and path.stat().st_size:
            table = merge_tables([self.read(path), table], same_units=True)
        self.write(path, table)

    def read(
        self,
        path: Path,
        start: float | None = None,
        end: float | None = None,
        keys: Iterable[str] | None = None,
    ) -> Table:
        """Return the rows from start to end, by default all."""
        content = Path(path).read_bytes()
        try:
            file = io.BytesIO(content)
            if not self._binary:
                file = io.TextIOWrapper(file, encoding="utf-8")
            table = _from_dict(self._read_file(file), path)
        except FormatError:
            raise
        # reading a damaged pickle file can raise nearly anything
        except Exception as e:
            raise FormatError(f"{path} cannot be read: {e}") from e
        return table.between(start, end).only(keys)

    def read_info(self, path: Path) -> Info:
        """Return the name of the dataset and the columns."""
        return self.read(path).info


JSON = WholeFile((".json",), _write_json, _read_json, binary=False)
PICKLE = WholeFile((".pickle", ".pkl"), _write_pickle, _read_pickle, binary=True)
NPY = WholeFile((".npy",), _write_npy, _read_npy, binary=True)
