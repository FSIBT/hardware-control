"""Ask for a filename and save datasets."""

import logging
from pathlib import Path

from PyQt6.QtWidgets import QFileDialog, QMessageBox, QWidget

from . import storage
from .config import safe_filename
from .Dataset import Dataset

logger = logging.getLogger(__name__)

NAMES = {
    "SQLITE": "SQLite database",
    "CSV": "Text with commas",
    "HDF5": "HDF5 file",
    "PARQUET": "Parquet file",
    "JSON": "JSON file",
    "PICKLE": "Python pickle file",
    "NPY": "NumPy file",
}


def file_filters() -> dict[str, str]:
    """Return the text for the file dialog and the name of all formats we can use."""
    filters = {}
    for name, file_format in storage.FORMATS.items():
        try:
            getattr(file_format, "require", lambda: None)()
        except ImportError:
            continue  # a package is not installed
        endings = " ".join(f"*{suffix}" for suffix in file_format.SUFFIXES)
        filters[f"{NAMES[name]} ({endings})"] = name
    return filters


def confirm_replace(
    parent: QWidget | None, title: str, files: list[Path], entered: str | Path
) -> bool:
    """Ask before files are replaced. Return False if the user does not want this.

    Parameters
    ----------
    files
        What will be written
    entered
        The name from the file dialog, which has already asked for exactly this one
    """
    old = [file.name for file in files if file.exists() and file != Path(entered)]
    if not old:
        return True
    reply = QMessageBox.question(
        parent, title, "Replace these files?\n\n" + "\n".join(old)
    )
    return reply == QMessageBox.StandardButton.Yes


def ask_filename(
    parent: QWidget | None, suggestion: str
) -> tuple[Path, str, str] | None:
    """Return the filename, the format, and the name that was entered.

    The filename can have an ending that was not entered. Returns None if the user
    cancels.
    """
    filters = file_filters()
    name, selected = QFileDialog.getSaveFileName(
        parent, "Save Data", suggestion, ";;".join(filters)
    )
    if not name:
        return None
    try:
        return Path(name), storage.format_of(name), name
    except storage.FormatError:
        file_format = filters.get(selected, "SQLITE")
        return storage.complete_path(name, file_format), file_format, name


def unique_names(names: list[str]) -> list[str]:
    """Add a number to names that are the same, also with other upper and lower case."""
    used, result = {name.casefold() for name in names}, []
    seen = set()
    for name in names:
        new, number = name, 1
        while new.casefold() in seen or (number > 1 and new.casefold() in used):
            number += 1
            new = f"{name}-{number}"
        seen.add(new.casefold())
        result.append(new)
    return result


def save_datasets(parent: QWidget | None, datasets: list[Dataset]) -> list[Path]:
    """Ask for a filename and save each dataset to its own file.

    With more than one, the name of the dataset is added to the filename.

    Returns
    -------
    list
        The new files, empty if the user cancels
    """
    if not datasets:
        QMessageBox.information(parent, "Save Data", "There are no datasets to save.")
        return []
    suggestion = safe_filename(datasets[0].name) if len(datasets) == 1 else "data"
    answer = ask_filename(parent, suggestion)
    if answer is None:
        return []
    path, file_format, entered = answer
    paths = [path]
    if len(datasets) > 1:
        names = unique_names([safe_filename(d.name) for d in datasets])
        paths = [path.with_name(f"{path.stem}-{n}{path.suffix}") for n in names]
    if not confirm_replace(parent, "Save Data", paths, entered):
        return []
    saved = []
    for dataset, filename in zip(datasets, paths, strict=True):
        try:
            dataset.save(filename, file_format)
        except Exception as e:
            logger.exception(f"Cannot save dataset '{dataset.name}' to {filename}")
            QMessageBox.critical(
                parent, "Save Data", f"Cannot save '{dataset.name}':\n\n{e}"
            )
        else:
            saved.append(filename)
    return saved
