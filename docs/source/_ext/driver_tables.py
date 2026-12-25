"""Add what the source code knows to the pages of the drivers and controls.

- Each driver gets the controls that work with it, and tables with its parameters and
  commands. They are made from what it declares with ``add_parameter`` and
  ``add_command``, so they are always up to date. The descriptions are taken from the
  lists PARAMETERS and COMMANDS in the docstring, which the tables replace.
- Each control gets the instruments that work with it.
- ``.. instruments::`` is a table of all instruments with a search.
- ``.. video:: name`` shows a video made by ``docs/make_pictures.py``.

Which control works with which driver is taken from the section "See Also" of the
control, which ``tests/test_controls_with_drivers.py`` checks.
"""

from functools import cache
import importlib
import inspect
from pathlib import Path
import pkgutil
import re

from docutils import nodes
from docutils.parsers.rst import directives
from docutils.statemachine import StringList
from sphinx.util.docutils import SphinxDirective

from sphinx.util import logging

logger = logging.getLogger(__name__)

# drivers for which the parameters depend on how they are created
ARGUMENTS = {
    "Ni_9000": {
        "modules": [1, 2],
        "analog_channels": {1: ["i0", "o0"]},
        "digital_channels": {2: ["i0", "o0"]},
    },
    "Picoscope": {"pico_series": "2000a", "channels": [0]},
}


def create(cls):
    arguments = dict(ARGUMENTS.get(cls.__name__, {}))
    if "connection_addr" in inspect.signature(cls).parameters:
        arguments["connection_addr"] = "None"
    return cls(instrument_name="docs", **arguments)


def values(description) -> str:
    """The values that can be set, e.g. "0 to 5" or "ON, OFF"."""
    if description.choices:
        return ", ".join(str(c) for c in description.choices)
    low, high = description.minimum, description.maximum
    if low is not None and high is not None:
        return f"{low:g} to {high:g}"
    if low is not None:
        return f"at least {low:g}"
    if high is not None:
        return f"at most {high:g}"
    return ""


def table(title: str, header: list[str], rows: list[list[str]]) -> list[str]:
    lines = [
        "",
        f".. rubric:: {title}",
        "",
        ".. list-table::",
        "   :header-rows: 1",
        "",
    ]
    for row in [header, *rows]:
        for i, cell in enumerate(row):
            text = str(cell).replace("\\", "\\\\").replace("*", "\\*")
            lines.append(f"   {'* -' if i == 0 else '  -'} {text}".rstrip())
    return [*lines, ""]


def combine_channels(names: dict[str, tuple]) -> dict[str, tuple]:
    """Use one row for CH1_V, CH2_V, ... if everything else about them is the same."""
    groups: dict[tuple, list[str]] = {}
    for name, about in names.items():
        match = re.match(r"CH([^_]+)(_.+)", name)
        key = (f"CH<X>{match[2]}", about) if match else (name, about)
        groups.setdefault(key, []).append(match[1] if match else name)
    result = {}
    for (name, about), channels in groups.items():
        if name.startswith("CH<X>") and len(channels) == 1:
            result[f"``CH{channels[0]}{name[5:]}``"] = about
        elif name.startswith("CH<X>"):
            result[f"``{name}`` (X: {', '.join(channels)})"] = about
        else:
            result[f"``{name}``"] = about
    return result


def take_descriptions(lines: list[str]) -> dict[str, str]:
    """Remove the lists PARAMETERS and COMMANDS, and return the text for each name."""
    found: dict[str, str] = {}
    names: list[str] = []
    rest, inside = [], False
    for line in lines:
        if line in ("PARAMETERS", "COMMANDS"):
            inside, names = True, []
        elif inside and line.strip() and not line.startswith(" "):
            inside = False
        if not inside:
            rest.append(line)
        elif match := re.match(r" {4}\* (.+)", line):
            text = re.sub(r"\(.*", "", match[1])  # without the type
            names = [name.strip() for name in text.split(",")]
            found |= dict.fromkeys(names, "")
        elif line.strip() and names:
            text = line.strip().removeprefix("* ")
            for name in names:
                found[name] = f"{found[name]} {text}".strip()
    lines[:] = rest
    return found


def describe(names, descriptions: dict[str, str], used: set[str]) -> dict[str, str]:
    """The description of each parameter or command, also for names such as CH<X>_V."""
    result = {}
    for name in names:
        result[name] = ""
        for pattern, text in descriptions.items():
            # <X> is the name of a channel, and others, e.g. <bit>, are any text
            regex = re.sub(r"<\w+>", ".+", pattern.replace("<X>", "[^_]+"))
            if re.fullmatch(regex, name):
                result[name] = text
                used.add(pattern)
                break
    return result


def without_empty_columns(header: list[str], rows: list[list[str]]):
    keep = [i for i in range(len(header)) if any(row[i] for row in rows)]
    return [header[i] for i in keep], [[row[i] for i in keep] for row in rows]


def parameter_table(instrument, texts: dict[str, str]) -> list[str]:
    parameters = {}
    for name, description in instrument.descriptions.items():
        can = [
            word
            for word, known in (
                ("read", instrument.read_commands),
                ("set", instrument.set_commands),
            )
            if name in known
        ]
        kind = getattr(description.type, "__name__", "")
        parameters[name] = (
            ", ".join(can),
            kind,
            description.unit,
            values(description),
            texts[name],
        )
    rows = [[name, *about] for name, about in combine_channels(parameters).items()]
    header = ["Name", "Access", "Type", "Unit", "Values", "Description"]
    return table("Parameters", *without_empty_columns(header, rows))


def command_table(instrument, texts: dict[str, str]) -> list[str]:
    commands = {
        name: (", ".join(instrument.command_arguments.get(name, {})), texts[name])
        for name in instrument.commands
    }
    rows = [[name, *about] for name, about in combine_channels(commands).items()]
    header = ["Name", "Arguments", "Description"]
    return table("Commands", *without_empty_columns(header, rows))


# ---- which control works with which driver


@cache
def controls_and_drivers() -> list[tuple[type, type]]:
    import hardware_control.gui.controls as package
    from hardware_control.base.gui_control import ValidatedControl
    from hardware_control.gui.widgets import ImageWidget
    from hardware_control.instruments import Camera

    pairs = [(ImageWidget, Camera)]
    for info in pkgutil.iter_modules(package.__path__):
        module = importlib.import_module(f"{package.__name__}.{info.name}")
        for _, control in inspect.getmembers(module, inspect.isclass):
            if control.__module__ != module.__name__:
                continue
            if not issubclass(control, ValidatedControl):
                continue
            text = control.__doc__ or ""
            for path in re.findall(r"hardware_control\.instruments\.[\w.]+", text):
                parent, name = path.rsplit(".", 1)
                pairs.append((control, getattr(importlib.import_module(parent), name)))
    return pairs


def link(cls) -> str:
    return f":class:`~{cls.__module__}.{cls.__qualname__}`"


def controls_of(driver) -> list[str]:
    return [link(c) for c, d in controls_and_drivers() if d is driver]


def about_driver(driver, descriptions: dict[str, str]) -> list[str]:
    lines = ["", ".. rubric:: Control", ""]
    controls = controls_of(driver)
    if controls:
        lines.append(f"Ready to use: {', '.join(controls)}.")
    else:
        lines.append("There is no ready-made control for it yet.")
    lines += [
        "All :doc:`widgets </gui/widgets/hc_widgets>` can show and set each parameter.",
        "",
    ]
    instrument = create(driver)
    used: set[str] = set()
    parameters = describe(instrument.descriptions, descriptions, used)
    commands = describe(instrument.commands, descriptions, used)
    if instrument.descriptions:
        lines += parameter_table(instrument, parameters)
    if instrument.commands:
        lines += command_table(instrument, commands)
    if unknown := descriptions.keys() - used:
        logger.warning(f"{driver.__name__} describes, but does not have: {unknown}")
    return lines


def remove_see_also(lines: list[str]) -> None:
    """Remove the box "See also", in which the control lists its drivers."""
    rest, inside = [], False
    for line in lines:
        if line.startswith(".. seealso::"):
            inside = True
        elif inside and line.strip() and not line.startswith(" "):
            inside = False
        if not inside:
            rest.append(line)
    lines[:] = rest


def about_control(control) -> list[str]:
    drivers = [link(d) for c, d in controls_and_drivers() if c is control]
    if not drivers:
        return []
    return ["", ".. rubric:: Instruments", "", f"Works with {', '.join(drivers)}.", ""]


def add_tables(app, what, name, obj, options, lines) -> None:
    from hardware_control.base import Instrument

    if what != "class" or not inspect.isclass(obj):
        return
    try:
        if not issubclass(obj, Instrument):
            if instruments := about_control(obj):
                remove_see_also(lines)
                lines += instruments
        # not for the base classes, and the web server has the parameters of its
        # experiment
        elif (
            obj.__module__.startswith("hardware_control.instruments")
            and not obj.__name__.lower().endswith("base")
            and obj.__name__ != "HCWebServer"
        ):
            lines += about_driver(obj, take_descriptions(lines))
    except Exception as e:
        logger.warning(f"cannot describe {name}: {e!r}")


# ---- the table of all instruments

# type, name, address of the maker, connection, driver, picture
INSTRUMENTS = [
    ("Power supply", "CAEN R14xxET", "https://www.caen.it/subfamilies/rack-up-to-15-kv-reversible-polarity/", "", "Caen_RSeries", "CAENR14xxET.jpg"),
    ("Power supply", "CAEN R803x", "https://www.caen.it/subfamilies/up-to-6-kv-family-r803x/", "", "Caen_RSeries", "CAENR803x.jpg"),
    ("Power supply", "Keysight E36300", "https://www.keysight.com/us/en/products/dc-power-supplies/bench-power-supplies/e36300-series-triple-output-power-supply-80-160w.html", "", "Keysight_36300", "Keysight_E36312A.webp"),
    ("Power supply", "Rigol DP832", "https://www.rigolna.com/products/dc-power-loads/dp800/", "", "Rigol_DP832", "RigolDP800.png"),
    ("Power supply", "Spellman SL", "", "", "Spellman_SL", "SpellmanSL120P300.png"),
    ("Power supply", "TDK-Lambda GenH", "https://www.us.lambda.tdk.com/products/programmable-power/genesys.html", "", "TDKL_GenH", "TDKLGenH.jpg"),
    ("Power supply", "Tenma 72-2710", "", "", "TENMA_72_2710", "Tenma-ps-72-2710.png"),
    ("Oscilloscope", "Keysight 4000X", "https://www.keysight.com/en/pcx-x205209/infiniivision-4000-x-series-oscilloscopes?cc=US&lc=eng", "LAN", "Keysight_4000X", "Keysight4000X.jpeg"),
    ("Oscilloscope", "Pico Technology PicoScope", "https://www.picotech.com/oscilloscope/picoscope-6000-series", "", "Picoscope", "Pico_6000.jpg"),
    ("Oscilloscope", "Rigol DS1000Z", "https://www.rigolna.com/products/digital-oscilloscopes/1000z/", "LAN", "Rigol_DS1000Z", "RigolDS100Z.png"),
    ("Function generator", "Keysight 33500B", "https://www.keysight.com/us/en/products/waveform-and-function-generators/trueform-series-waveform-and-function-generators.html", "LAN", "Keysight_33500B", "Keysight33500B.webp"),
    ("Function generator", "Siglent SDG", "https://www.siglent.eu/waveform-generators", "LAN", "Siglent_SDG", "SDG1000X.webp"),
    ("Microwave generator", "Trinity Power TPI", "https://rf-consultant.com/products/tpi-1001-b-signal-generator/", "USB", "TPI", "TPI.jpg"),
    ("Delay generator", "Stanford Research Systems DG535", "https://www.thinksrs.com/products/DG535.htm", "GPIB, with a USB adapter", "SRS_DG535", "DG535.jpg"),
    ("Delay generator", "Stanford Research Systems DG645", "https://www.thinksrs.com/products/dg645.html", "", "SRS_DG645", ""),
    ("Temperature monitor", "Lake Shore 224", "https://www.lakeshore.com/products/categories/overview/temperature-products/cryogenic-temperature-monitors/model-224-temperature-monitor", "", "Lakeshore_224", "Lake_Shore_224.png"),
    ("Temperature monitor", "Lake Shore 372", "https://www.lakeshore.com/products/categories/overview/temperature-products/ac-resistance-bridges/model-372-ac-resistance-bridge-temperature-controller", "", "Lakeshore_372", "Lake_Shore_372.png"),
    ("Temperature monitor", "Advantech ADAM-6015", "https://www.advantech.com/products/a67f7853-013a-4b50-9b20-01798c56b090/adam-6015/mod_9c835a28-5c91-49fc-9de1-ec7f1dd3a82d", "LAN", "Adam_6015", "ADAM-6015.jpg"),
    ("Flow controller", "Alicat M-Series", "https://www.alicat.com/product/mass-flow-meters/", "LAN, Modbus", "Alicat_M_Series", "Alicat_M-Series.jpg"),
    ("Pressure gauge", "Granville-Phillips 356", "https://www.mksinst.com/f/356-micro-ion-plus-modules", "", "GP_356", "GP356.jpg"),
    ("Gas analyzer", "Granville-Phillips 835", "https://www.mksinst.com/f/835-vacuum-quality-monitor", "USB", "VQM835", "GP_VQM835.jpg"),
    ("Gas analyzer", "Stanford Research Systems CIS", "https://www.thinksrs.com/products/cis.html", "RS-232", "SRS_CIS200", "SRS_CIS.webp"),
    ("Inputs and outputs", "Advantech ADAM-6024", "https://www.advantech.com/products/a67f7853-013a-4b50-9b20-01798c56b090/adam-6024/mod_99d243cd-2f38-48a3-a82c-eeb5e0f4e278", "LAN", "Adam_6024", "ADAM-6024.jpg"),
    ("Inputs and outputs", "National Instruments 9000", "https://www.ni.com/en-us/shop/compactdaq.html", "LAN, USB", "Ni_9000", "NI9000.jpeg"),
    ("Multimeter", "HP 34401A", "", "", "HP_33401A", "HP-34401A.jpg"),
    ("Multimeter", "HP 3478A", "", "", "HP_3478A", "HP-3478A.jpg"),
    ("Multimeter", "Keithley 2001", "", "", "Keithley_2001", ""),
    ("Source meter", "Keithley 2400", "", "", "Keithley_2400", "Keithley_2400.jpg"),
    ("Laser", "Vortran Stradus", "https://vortranlaser.com/product/stradus-laser-diode-modules/stradus-laser-diode-modules-blue/", "USB", "Stradus", "Vortran_laser.jpg"),
    ("Camera", "Webcams, network cameras, video files", "https://opencv.org", "USB, LAN", "Camera", ""),
]  # fmt: skip


class InstrumentTable(SphinxDirective):
    """``.. instruments::``, a table of all instruments."""

    def run(self) -> list[nodes.Node]:
        import hardware_control.instruments as drivers

        lines = [
            ".. list-table::",
            "   :header-rows: 1",
            "   :class: hc-search",
            "   :widths: 15 20 25 15 25",
            "",
        ]
        header = ["", "Type", "Instrument", "Connection", "Driver and control"]
        lines += [f"   {'* -' if i == 0 else '  -'} {h}" for i, h in enumerate(header)]
        for kind, name, url, connection, driver, picture in sorted(INSTRUMENTS):
            driver = getattr(drivers, driver)
            links = [link(driver), *controls_of(driver)]
            image = f".. image:: /images/{picture}" if picture else ""
            lines += [
                f"   * - {image}".rstrip(),
                f"     - {kind}",
                f"     - `{name} <{url}>`__" if url else f"     - {name}",
                f"     - {connection}".rstrip(),
                f"     - {links[0]}",
                *(f"       with {control}" for control in links[1:]),
            ]
        node = nodes.container()
        self.state.nested_parse(StringList(lines, "instruments"), 0, node)
        return node.children


class Video(SphinxDirective):
    """``.. video:: plot``, a silent video from ``_static/videos`` that repeats."""

    required_arguments = 1
    option_spec = {"width": directives.positive_int}

    def run(self) -> list[nodes.Node]:
        name = self.arguments[0]
        for ending in ("mp4", "webp"):
            path = f"_static/videos/{name}.{ending}"
            if not Path(self.env.srcdir, path).exists():
                raise self.error(f"there is no {path}")
        file = "../" * self.env.docname.count("/") + f"_static/videos/{name}"
        width = self.options.get("width", 900)
        html = (
            f'<video class="hc-shot" style="width: {width}px; max-width: 100%"'
            f' poster="{file}.webp" controls muted loop playsinline preload="none">'
            f'<source src="{file}.mp4" type="video/mp4"></video>'
        )
        return [nodes.raw("", html, format="html")]


def setup(app) -> dict:
    app.add_directive("video", Video)
    app.add_directive("instruments", InstrumentTable)
    app.connect("autodoc-process-docstring", add_tables)
    return {"parallel_read_safe": True}
