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


def ask_filename(parent: QWidget | None, suggestion: str) -> tuple[Path, str] | None:
    """Return the filename and the format, or None if the user cancels."""
    filters = file_filters()
    name, selected = QFileDialog.getSaveFileName(
        parent, "Save Data", suggestion, ";;".join(filters)
    )
    if not name:
        return None
    try:
        return Path(name), storage.format_of(name)
    except storage.FormatError:
        file_format = filters.get(selected, "SQLITE")
        return storage.complete_path(name, file_format), file_format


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
    path, file_format = answer
    paths = [path]
    if len(datasets) > 1:
        paths = [
            path.with_name(f"{path.stem}-{safe_filename(d.name)}{path.suffix}")
            for d in datasets
        ]
    # the file dialog only asks for exactly the name that was entered
    old = [p.name for p in paths if p.exists() and p != path]
    if old:
        reply = QMessageBox.question(
            parent, "Save Data", "Replace these files?\n\n" + "\n".join(old)
        )
        if reply != QMessageBox.StandardButton.Yes:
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
