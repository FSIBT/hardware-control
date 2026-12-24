"""PyQt6 only has fully qualified enum names, e.g. ``QSizePolicy.Policy.Minimum``.

The short names appear to work once pyqtgraph is imported, since it adds
them back to PyQt6, but not in a program (or Python version) without it.
"""

import ast
import enum
from pathlib import Path

from PyQt6 import QtCore, QtGui, QtWidgets

ROOT = Path(__file__).parent.parent
QT_CLASSES = {
    name: getattr(module, name)
    for module in (QtCore, QtGui, QtWidgets)
    for name in dir(module)
    if isinstance(getattr(module, name), type)
}


def enum_of(cls, member):
    """Return the name of the enum in a Qt class that has this member."""
    for base in cls.__mro__:
        for name, value in vars(base).items():
            if (
                isinstance(value, type)
                and issubclass(value, enum.Enum)
                and member in value.__members__
            ):
                return name
    return None


def test_enum_names_are_fully_qualified():
    short = []
    for path in sorted(
        [
            *ROOT.glob("src/hardware_control/**/[!#.]*.py"),
            *ROOT.glob("examples/**/*.py"),
        ]
    ):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Attribute):
                continue
            owner = getattr(node.value, "attr", getattr(node.value, "id", None))
            if owner in QT_CLASSES and (name := enum_of(QT_CLASSES[owner], node.attr)):
                short.append(
                    f"{path.relative_to(ROOT)}:{node.lineno}: use {owner}.{name}.{node.attr}"
                )
    assert not short, "\n".join(short)
