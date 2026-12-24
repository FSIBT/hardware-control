"""The packages import their contents when they are first used."""

import importlib
import subprocess
import sys

import pytest

from hardware_control._lazy import find_imports

HEAVY = ("scipy", "pandas", "matplotlib", "pyqtgraph", "qtconsole")


def python(program):
    """Run a program in a new process and return what it prints."""
    result = subprocess.run(
        [sys.executable, "-c", program], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def loaded_after(program):
    return python(
        f"import sys\n{program}\nprint(*(m for m in {HEAVY} if m in sys.modules))"
    )


@pytest.mark.parametrize(
    "program",
    [
        "import hardware_control as hc; hc.App; hc.Dataset",
        "import hardware_control as hc; hc.gui.HCLineEdit",
        "import hardware_control as hc; hc.instruments.Keysight_36300",
        "from hardware_control.gui import ScanWidget, AlarmPanel; ScanWidget; AlarmPanel",
    ],
)
def test_heavy_packages_are_not_loaded(program):
    assert loaded_after(program) == ""


def test_controls_only_load_pyqtgraph():
    # for the Oscilloscope; the controls are imported together
    program = "import hardware_control as hc; hc.gui.MultiPowerSupply"
    assert loaded_after(program) == "pyqtgraph"


@pytest.mark.parametrize(
    "package",
    [
        "hardware_control",
        "hardware_control.gui",
        "hardware_control.gui.widgets",
        "hardware_control.instruments",
    ],
)
def test_all_listed_names_exist(package):
    module = importlib.import_module(package)
    with open(module.__file__) as file:
        names = find_imports(package, file.read())
    assert names and set(names) <= set(dir(module))
    for name in names:
        getattr(module, name)
    assert not hasattr(module, "no_such_name")
    with pytest.raises(ImportError):
        exec(f"from {package} import no_such_name")


def test_star_import():
    assert python(
        "from hardware_control import *\n"
        "from hardware_control.gui import *\n"
        "from hardware_control.instruments import *\n"
        "print(App.__name__, PlotTool.__name__, Keysight_36300.__name__)"
    ) == ("App PlotTool Keysight_36300")


@pytest.mark.parametrize(
    "first",
    [
        # a module and its class have the same name
        "from hardware_control.gui.controls.RGA import RGA",
        "import hardware_control.gui.controls.RGA",
        "from hardware_control.instruments.keysight.Keysight_36300 import Keysight_36300",
        "from hardware_control.base.App import App",
    ],
)
def test_classes_are_found_after_importing_their_module(first):
    assert (
        python(
            f"{first}\nimport hardware_control as hc\n"
            "print(*(isinstance(c, type) for c in"
            " (hc.gui.RGA, hc.gui.controls.RGA, hc.App, hc.instruments.Keysight_36300)))"
        )
        == "True True True True"
    )


def test_modules_are_found():
    assert (
        python(
            "import hardware_control as hc\n"
            "print(hc.gui_control.__name__, hc.gui.widgets.plot.__name__,"
            " hc.instruments.utility.__name__)"
        )
        == "hardware_control.base.gui_control hardware_control.gui.widgets.plot"
        " hardware_control.instruments.utility"
    )
