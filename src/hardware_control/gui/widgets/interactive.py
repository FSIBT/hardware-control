"""Short names for instruments and data, for the interactive Python tab.

Nothing in here needs IPython, so it can also be used in a script.
"""

from collections.abc import Callable, Iterator, Mapping
import difflib
from functools import partial
import keyword
import logging
import math
from typing import TYPE_CHECKING, Any

from PyQt6.QtCore import QEventLoop, Qt, QTimer

from ...base.plot_source import DatasetSource, PlotSource
from ...base.result import Result
from ...base.storage import TIME
from .widget_state import format_value

if TYPE_CHECKING:
    import pandas as pd

    from ...base.App import App

logger = logging.getLogger(__name__)

# longer values are cut in tables
MAX_WIDTH = 50


def make_text_table(header: list[str], rows: list[list[str]]) -> str:
    """Return a table for a font with a fixed width."""
    rows = [
        [t if len(t) <= MAX_WIDTH else f"{t[: MAX_WIDTH - 1]}…" for t in row]
        for row in rows
    ]
    widths = [max(len(row[i]) for row in [header, *rows]) for i in range(len(header))]
    lines = [header, ["-" * width for width in widths], *rows]
    return "\n".join(
        "  ".join(
            text.ljust(width) for text, width in zip(line, widths, strict=True)
        ).rstrip()
        for line in lines
    )


def suggest(name: str, names: list[str]) -> str:
    """Return a hint for a name that does not exist."""
    by_lower_case = {known.casefold(): known for known in names}
    similar = difflib.get_close_matches(str(name).casefold(), by_lower_case, n=3)
    if not similar:
        return ""
    return f". Did you mean {' or '.join(by_lower_case[text] for text in similar)}?"


class InstrumentAccess:
    """An instrument of the App, with its parameters and commands as attributes.

    Everything goes through the normal functions of the App, so hooks, limits, and types
    are used as always. A parameter that does not exist is an error.

    >>> psu.CH1_V  # the last known value  # doctest: +SKIP
    >>> psu.CH1_V_SET = 5  # doctest: +SKIP
    >>> psu.CLEAR()  # call a command  # doctest: +SKIP
    >>> psu["CH1_V"]  # for names that Python does not allow  # doctest: +SKIP

    Parameters
    ----------
    app
        The App
    name
        The name of the instrument
    report
        Called with the :class:`~.result.Result` of everything that is set or called
    """

    def __init__(self, app: "App", name: str, report: Callable[[Result], Any]) -> None:
        # not self._app = ..., since that would set a parameter
        self.__dict__.update(_app=app, _name=name, _report=report)

    def _known(self) -> tuple[list[str], list[str], list[str]]:
        """Return the names that can be read, that can be set, and the commands."""
        return self._app.get_instrument_parameters_and_commands(self._name)

    def _parameters(self) -> list[str]:
        reads, sets, _ = self._known()
        return list(dict.fromkeys([*reads, *sets]))

    def _missing(self, name: str) -> str:
        if not self._app.parameters_known(self._name):
            return (
                f"the parameters of '{self._name}' are not known yet, since it "
                "has not been online"
            )
        names = [*self._parameters(), *self._known()[2]]
        return f"'{self._name}' has no '{name}'{suggest(name, names)}"

    def __getitem__(self, name: str) -> Any:
        reads, sets, commands = self._known()
        if name in reads:
            return self._app.get_instrument_parameter(self._name, name)
        if name in sets:  # it cannot be read, so the best we know
            return self._app.get_instrument_parameter(self._name, name, True)
        if name in commands:
            return partial(self._call, name)
        raise KeyError(self._missing(name))

    def _call(self, command: str, *arguments: Any) -> None:
        self._app.call_instrument_command(
            self._name, command, args=arguments, on_result=self._report
        )

    def __setitem__(self, name: str, value: Any) -> None:
        reads, sets, commands = self._known()
        if self._name in self._app.virtual_instruments and name in reads:
            self._app.update_virtual_instrument_parameter(self._name, name, value)
        elif name in sets:
            self._app.set_instrument_parameter(
                self._name, name, value, on_result=self._report
            )
        elif name in commands:
            raise KeyError(f"'{name}' is a command, call it with {name}()")
        elif name in reads:
            similar = suggest(name, sets)
            raise KeyError(f"'{self._name}-{name}' can only be read{similar}")
        else:
            raise KeyError(self._missing(name))

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as e:
            raise AttributeError(e.args[0]) from None

    def __setattr__(self, name: str, value: Any) -> None:
        try:
            self[name] = value
        except KeyError as e:
            raise AttributeError(e.args[0]) from None

    def __dir__(self) -> list[str]:
        return [*self._parameters(), *self._known()[2]]

    def _ipython_key_completions_(self) -> list[str]:
        return dir(self)

    def __repr__(self) -> str:
        app, name = self._app, self._name
        rows = []
        for parameter in self._parameters():
            value = self[parameter]
            unit = app.get_unit(name, parameter)
            text = "–" if value is None else format_value(value, unit)
            own_name = app.get_name(name, parameter, "")
            rows.append([parameter, text, own_name])
        if not rows:
            return self._missing("")
        header = ["Parameter", "Value", "Name"]
        if not any(row[2] for row in rows):
            header, rows = header[:2], [row[:2] for row in rows]
        online = "online" if app.is_available(name) else "offline"
        return f"{name} ({online})\n\n{make_text_table(header, rows)}"

    def _help(self) -> str:
        """Return all parameters with types and limits, and all commands."""
        app, name = self._app, self._name
        reads, sets, commands = self._known()
        rows = []
        for parameter in self._parameters():
            description = app.get_parameter_description(name, parameter)
            is_virtual = name in app.virtual_instruments
            use = "read, set" if parameter in reads else "set"
            if parameter not in sets and not is_virtual:
                use = "read"
            rows.append(
                [
                    parameter,
                    use,
                    getattr(description.type, "__name__", ""),
                    app.get_unit(name, parameter),
                    allowed_values(
                        app.get_limits(name, parameter), description.choices
                    ),
                    app.get_name(name, parameter, ""),
                ]
            )
        if not rows and not commands:
            return self._missing("")
        header = ["Parameter", "Use", "Type", "Unit", "Allowed", "Name"]
        parts = [name, make_text_table(header, rows)]
        if commands:
            calls = [f"  {command}({self._arguments(command)})" for command in commands]
            parts.append("\n".join(["Commands", *calls]))
        return "\n\n".join(parts)

    def _arguments(self, command: str) -> str:
        texts = []
        arguments = self._app.get_command_arguments(self._name, command)
        for name, d in arguments.items():
            allowed = allowed_values((d.minimum, d.maximum), d.choices)
            texts.append(f"{name}: {allowed}" if allowed else name)
        return ", ".join(texts)


def allowed_values(limits: tuple[float | None, float | None], choices: tuple) -> str:
    """Return the values that can be set as a text, empty if everything is allowed."""
    if choices:
        return ", ".join(str(choice) for choice in choices)
    minimum, maximum = limits
    if minimum is None and maximum is None:
        return ""
    if maximum is None:
        return f"from {minimum:g}"
    if minimum is None:
        return f"up to {maximum:g}"
    return f"{minimum:g} to {maximum:g}"


class _Names(Mapping):
    """Something with names, that says which ones exist."""

    _what = ""

    def __iter__(self) -> Iterator[str]:
        raise NotImplementedError

    def __len__(self) -> int:
        return len(list(iter(self)))

    def __contains__(self, name: object) -> bool:
        return name in list(iter(self))

    def _check(self, name: str) -> None:
        if name not in self:
            raise KeyError(f"no {self._what} '{name}'{suggest(name, list(self))}")

    def _ipython_key_completions_(self) -> list[str]:
        return list(self)


class Instruments(_Names):
    """All instruments of an App by name, e.g. ``hc["power supply"]``."""

    _what = "instrument"

    def __init__(self, app: "App", report: Callable[[Result], Any]) -> None:
        self._app = app
        self._report = report

    def __iter__(self) -> Iterator[str]:
        return iter(self._app.list_instruments())

    def __getitem__(self, name: str) -> InstrumentAccess:
        self._check(name)
        return InstrumentAccess(self._app, name, self._report)

    def __repr__(self) -> str:
        if not len(self):
            return "The App has no instruments"
        rows = [
            [name, "online" if self._app.is_available(name) else "offline"]
            for name in self
        ]
        return make_text_table(["Instrument", "State"], rows)


def with_times(table: "pd.DataFrame") -> "pd.DataFrame":
    """Replace the seconds since 1970 by the local date and time."""
    # both take a while to import, and are only needed here
    from dateutil.tz import tzlocal
    import pandas as pd

    if TIME not in table.columns:
        return table
    times = pd.to_datetime(table[TIME].to_numpy(dtype=float), unit="s", utc=True)
    table = table.drop(columns=TIME)
    table.index = times.tz_convert(tzlocal()).rename("time")
    return table


class DataAccess(_Names):
    """The datasets of an App as pandas tables, e.g. ``data["main"]``.

    A class of your own with the same methods can get the data from somewhere else.
    """

    _what = "dataset"

    def __init__(self, app: "App") -> None:
        self._app = app

    def __iter__(self) -> Iterator[str]:
        return iter(self._app.data_sets)

    def __getitem__(self, name: str) -> "pd.DataFrame":
        """Return all rows since the start of the program."""
        self._check(name)
        return with_times(self._app.data_sets[name].to_pandas(cleanup=False))

    def source(self, name: str) -> PlotSource:
        """Return where a plot gets the data from."""
        self._check(name)
        return DatasetSource(self._app.data_sets[name])

    def __repr__(self) -> str:
        if not len(self):
            return "There are no datasets"
        rows = [[name, str(len(self._app.data_sets[name]))] for name in self]
        return make_text_table(["Dataset", "Rows in memory"], rows)


class InteractiveTools:
    """The names that the interactive Python tab offers.

    Parameters
    ----------
    app
        The App, or None if there are no instruments
    data
        The data for ``data`` and ``plot``. By default the datasets of the App.
    show
        Shows a text to the user, by default ``print``. Problems can show up later, when
        the instrument has answered.
    """

    def __init__(
        self,
        app: "App | None" = None,
        data: DataAccess | None = None,
        show: Callable[[str], Any] = print,
    ) -> None:
        self.app = app
        self.show = show
        self.instruments = None if app is None else Instruments(app, self._report)
        if data is None and app is not None:
            data = DataAccess(app)
        self.data = data
        self.plots: list = []
        self._waiting: list[QEventLoop] = []

    def names(self) -> dict[str, Any]:
        """Return everything except the instruments, by its name in the tab."""
        names = {"wait": self.wait, "help_hc": self.help_hc}
        if self.instruments is not None:
            names["hc"] = self.instruments
        if self.app is not None:
            # only works in dummy mode, and says so otherwise
            names["sim"] = self.app.simulation
        if self.data is not None:
            names["data"] = self.data
            names["plot"] = self.plot
        return names

    def _report(self, result: Result) -> None:
        if result.is_problem:
            self.show(result.text)

    def plot(self, name: str | None = None):
        """Open a window with a plot of a dataset, by default of the first one."""
        from .plot import PlotTool

        if name is None:
            name = next(iter(self.data), None)
            if name is None:
                raise ValueError("there are no datasets")
        source = self.data.source(name)  # an error for an unknown name
        if self.app is None:
            plot = PlotTool(None, source=source)
            plot.set_source(source)
        else:
            plot = PlotTool(self.app)
            plot.set_dataset(name)
        plot.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # the program ends when the main window is closed
        plot.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)
        plot.setWindowTitle(str(name))
        self.plots.append(plot)  # else Python deletes the window
        plot.destroyed.connect(lambda: self.plots.remove(plot))
        plot.resize(800, 600)
        plot.show()
        return plot

    def wait(self, seconds: float) -> None:
        """Wait while the program goes on. ``time.sleep`` would stop all of it.

        Ctrl+C in the tab stops waiting, and what comes after it.
        """
        if not (math.isfinite(seconds) and seconds >= 0):
            raise ValueError("the time to wait must be a positive number of seconds")
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.timeout.connect(loop.quit)
        self._waiting.append(loop)
        try:
            timer.start(round(seconds * 1000))
            loop.exec()
        finally:
            self._waiting.remove(loop)
        if timer.isActive():  # Ctrl+C, or the program ends
            raise KeyboardInterrupt

    def interrupt(self) -> bool:
        """Stop :meth:`wait`, and return False if nothing was waiting."""
        if not self._waiting:
            return False
        for loop in self._waiting:
            loop.quit()
        return True

    def close(self) -> None:
        """Stop waiting and close the plots."""
        self.interrupt()
        for plot in list(self.plots):
            plot.close()

    def help_hc(self, instrument: "str | InstrumentAccess | None" = None) -> None:
        """Print what can be done here, or all about one instrument."""
        if instrument is None:
            print(self.help_text())
            return
        if self.instruments is None:
            raise ValueError("there are no instruments")
        if isinstance(instrument, InstrumentAccess):
            instrument = instrument._name
        print(self.instruments[instrument]._help())

    def help_text(self) -> str:
        """Return a short help with the names of this App."""
        lines = []
        if self.instruments is not None:
            name = next((n for n in self.instruments if is_usable(n)), "psu")
            parameter, settable, command = self._example(name)
            lines += [
                ("hc", "all instruments"),
                (name, "all values of this instrument"),
                (f"{name}.{parameter}", "one value"),
                (f"{name}.{settable} = 5", "set a value"),
                (f"{name}.{command}()", "call a command"),
                ('hc["my psu"]', "for names that Python does not allow"),
                (f'help_hc("{name}")', "units, limits, and commands"),
            ]
        if self.data is not None:
            name = next(iter(self.data), "main")
            lines += [
                ("data", "all datasets"),
                (f'data["{name}"]', "a dataset as a pandas table"),
                (f'plot("{name}")', "a dataset in a new window"),
            ]
        if self.app is not None and self.app.dummy and self.instruments is not None:
            name = next(iter(self.instruments), "psu")
            lines += [
                ("sim", "the active faults of the simulation (dummy mode)"),
                ("sim.faults()", "all faults that can be triggered"),
                (f'sim["{name}"]', "the faults of this instrument"),
                (f'sim["{name}"].offline()', "trigger a fault, returns its id"),
                ("sim.clear()", "clear all faults, or sim.clear(id) one"),
            ]
        lines.append(("wait(2)", "wait 2 s, time.sleep would stop the program"))
        lines.append(("help_hc()", "this help"))
        if self.app is not None:
            lines.append(("app", "the App with all its functions"))
        width = max(len(code) for code, _ in lines)
        return "\n".join(f"{code.ljust(width)}  {text}" for code, text in lines)

    def _example(self, instrument: str) -> tuple[str, str, str]:
        """Return a parameter to read, one to set, and a command."""
        reads, sets, commands = self.app.get_instrument_parameters_and_commands(
            instrument
        )
        reads = [name for name in reads if name != "ONLINE"]

        def first(names: list[str], default: str) -> str:
            return next((name for name in names if is_usable(name)), default)

        return first(reads, "CH1_V"), first(sets, "CH1_V_SET"), first(commands, "CLEAR")


def is_usable(name: str) -> bool:
    """Return True if Python allows this as the name of a variable."""
    return name.isidentifier() and not keyword.iskeyword(name)
