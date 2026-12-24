"""Import the contents of a package when they are first used.

Python 3.15 can do this by itself (PEP 810, ``__lazy_modules__``). For older
versions an ``__init__.py`` contains::

    if sys.version_info >= (3, 15):
        from .module import Name
    else:
        __getattr__, __dir__, __all__ = lazy_imports(__name__, __file__)

so that the imports are written once, in a form that editors understand.
"""

import ast
from importlib import import_module
from importlib.util import find_spec, resolve_name
from pathlib import Path
import sys


def find_imports(package: str, source: str) -> dict[str, tuple[str, str | None]]:
    """Return the module and the name in it for each import in an ``if`` block.

    The name is None if the module itself is imported.
    """
    found = {}
    for block in ast.parse(source).body:
        if not isinstance(block, ast.If):
            continue
        for node in block.body:
            if isinstance(node, ast.ImportFrom):
                module = resolve_name("." * node.level + (node.module or ""), package)
                for alias in node.names:
                    found[alias.asname or alias.name] = (module, alias.name)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    # "import a.b" without "as" would only define "a"
                    found[alias.asname or alias.name] = (alias.name, None)
    return found


def lazy_imports(package: str, filename: str):
    """Return ``__getattr__``, ``__dir__``, and ``__all__`` for a package."""
    imports = find_imports(package, Path(filename).read_text(encoding="utf-8"))

    def __getattr__(name):
        if name in imports:
            module, attribute = imports[name]
            value = import_module(module)
            if attribute is not None:
                try:
                    value = getattr(value, attribute)
                except AttributeError:
                    # like "from package import module"
                    value = import_module(f"{module}.{attribute}")
        elif not name.startswith("_") and find_spec(f"{package}.{name}"):
            # a module of the package that is not listed
            value = import_module(f"{package}.{name}")
        else:
            raise AttributeError(f"module {package!r} has no attribute {name!r}")
        # the next time this function is not needed
        setattr(sys.modules[package], name, value)
        return value

    def __dir__():
        return sorted({*vars(sys.modules[package]), *imports})

    return __getattr__, __dir__, list(imports)
