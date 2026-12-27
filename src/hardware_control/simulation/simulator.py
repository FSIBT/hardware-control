"""A Simulator makes an instrument behave like the real one in dummy mode.

Write a subclass for a driver and mark its methods with the parameters they
answer::

    class CaenSimulator(Simulator):
        @simulates("CH{channel}_V_OUT")
        def v_out(self, now, channel):
            return self.channels[channel].voltage(now)

        @simulates_set("CH{channel}_V_SET")
        def v_set(self, value, now, channel):
            self.channels[channel].v_set = value

All values are in the units of the instrument: a set method gets the value
after the pre hooks, and what a get method returns goes through
``dummy_reply`` and the post hooks of the parameter, as a real reply would.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
import math
import re
import threading
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..base.Instrument import Instrument


class _NotSimulated:
    def __repr__(self) -> str:
        return "NOT_SIMULATED"


NOT_SIMULATED: Any = _NotSimulated()
"""Returned by a get method to use the ``dummy_return`` of the parameter."""

_KINDS = ("get", "set", "call")


def _mark(kind: str, pattern: str) -> Callable[[Callable], Callable]:
    def decorator(function: Callable) -> Callable:
        # a method can answer several patterns
        marks = getattr(function, "_hc_simulates", [])
        function._hc_simulates = [(kind, pattern), *marks]  # type: ignore[attr-defined]
        return function

    return decorator


def simulates(pattern: str) -> Callable[[Callable], Callable]:
    """Mark ``method(self, now, **fields)`` as the reply to reading a parameter.

    ``{channel}`` in the pattern matches digits and is passed as an int; any
    other field such as ``{name}`` matches letters, digits and _ and is passed
    as a str. Return :data:`NOT_SIMULATED` to use the ``dummy_return``. The
    first pattern that matches a parameter wins, in the order of the class, so
    put a general pattern such as ``"CH{channel}_{name}"`` last.
    """
    return _mark("get", pattern)


def simulates_set(pattern: str) -> Callable[[Callable], Callable]:
    """Mark ``method(self, value, now, **fields)`` as what happens on a set."""
    return _mark("set", pattern)


def simulates_call(pattern: str) -> Callable[[Callable], Callable]:
    """Mark ``method(self, arguments, now, **fields)`` as what a command does."""
    return _mark("call", pattern)


def _compile(pattern: str) -> tuple[re.Pattern, dict[str, type]]:
    regex = ""
    types: dict[str, type] = {}
    position = 0
    for match in re.finditer(r"\{(\w+)\}", pattern):
        regex += re.escape(pattern[position : match.start()])
        name = match.group(1)
        if name == "channel":
            regex += rf"(?P<{name}>\d+)"
            types[name] = int
        else:
            regex += rf"(?P<{name}>[A-Za-z0-9_]+?)"
            types[name] = str
        position = match.end()
    regex += re.escape(pattern[position:])
    return re.compile(regex + r"\Z"), types


def _convert(name: str, value: Any, kind: type) -> Any:
    """Convert a parameter of a fault to ``kind``; ValueError if it is not one."""
    wrong = ValueError(f"{name}={value!r} is not a {kind.__name__}")
    if kind in (int, float):
        if isinstance(value, bool):
            raise wrong
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise wrong from None
        if not math.isfinite(number):
            raise wrong
        if kind is int:
            if number != int(number):
                raise wrong
            return int(number)
        return number
    try:
        return kind(value)
    except (TypeError, ValueError):
        raise wrong from None


@dataclass
class Fault:
    """A fault of a simulator, e.g. ``Fault("too much current", channel=range(4))``.

    Each parameter is either the values it may take or a type it is converted to.
    """

    description: str
    parameters: dict[str, Iterable | type] = field(default_factory=dict)

    def __init__(self, description: str, **parameters: Iterable | type) -> None:
        self.description = description
        self.parameters = parameters

    def check(self, params: dict[str, Any]) -> dict[str, Any]:
        """Return the parameters of a trigger, converted; raise ValueError if wrong."""
        unknown = set(params) - set(self.parameters)
        if unknown:
            raise ValueError(
                f"unknown parameter {sorted(unknown)[0]!r}; "
                f"it has {list(self.parameters) or 'none'}"
            )
        checked = {}
        for name, allowed in self.parameters.items():
            if name not in params:
                raise ValueError(f"missing parameter {name!r}")
            value = params[name]
            if isinstance(allowed, type):
                checked[name] = _convert(name, value, allowed)
                continue
            choices = list(allowed)
            kinds = {type(choice) for choice in choices}
            if len(kinds) == 1 and type(value) not in kinds:
                # e.g. the text "2" from a front end for a channel
                try:
                    value = _convert(name, value, next(iter(kinds)))
                except ValueError:
                    pass
            if isinstance(value, bool) and bool not in {type(c) for c in choices}:
                value = None  # True == 1, but is no channel
            if value is None or value not in choices:
                raise ValueError(f"{name}={params[name]!r} is not one of {choices}")
            checked[name] = value
        return checked


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _same_kind(value: Any, default: Any) -> bool:
    if isinstance(default, bool):
        return isinstance(value, bool)
    if _is_number(default):
        return _is_number(value)
    return isinstance(value, type(default))


def _kind_name(default: Any) -> str:
    return "number" if _is_number(default) else type(default).__name__


class FaultHolder:
    """Faults that start with ``start_<name>`` and stop with ``stop_<name>``.

    A subclass has ``faults``, ``active`` (id -> (name, parameters)) and ``lock``.
    """

    faults: dict[str, Fault] = {}
    active: dict[int, tuple[str, dict]]
    lock: threading.RLock

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        missing = [
            f"start_{name}"
            for name in cls.faults
            if not callable(getattr(cls, f"start_{name}", None))
        ]
        if missing:
            raise TypeError(
                f"{cls.__name__} lists the fault {missing[0][6:]!r}, "
                f"but has no method {missing[0]}(fault_id, now, **params)"
            )

    def trigger(self, fault_id: int, name: str, params: dict, now: float) -> None:
        """Start the fault ``name``; ValueError if it or its parameters are wrong."""
        if name not in self.faults:
            raise ValueError(
                f"{type(self).__name__} has no fault {name!r}; "
                f"it has {sorted(self.faults)}"
            )
        params = self.faults[name].check(params)
        with self.lock:
            getattr(self, f"start_{name}")(fault_id, now, **params)
            self.active[fault_id] = (name, params)

    def clear(self, fault_id: int, now: float) -> None:
        """Stop a fault that was started by :meth:`trigger`."""
        with self.lock:
            if fault_id not in self.active:
                return
            name, params = self.active.pop(fault_id)
            stop = getattr(self, f"stop_{name}", None)
            if stop is not None:
                stop(fault_id, now, **params)

    def end(self, fault_id: int) -> None:
        """Forget a fault that ended by itself, e.g. a trip."""
        with self.lock:
            self.active.pop(fault_id, None)


class Simulator(FaultHolder):
    """The behavior of an instrument in dummy mode.

    ``faults`` lists the faults a subclass offers; a fault ``name`` is started
    by ``start_<name>(fault_id, now, **params)`` and, if the subclass defines it,
    stopped by ``stop_<name>(fault_id, now, **params)``. ``settings`` holds the
    defaults of the settings, which ``**settings`` changes for one instance.
    """

    faults: dict[str, Fault] = {}
    settings: dict[str, Any] = {}
    _handlers: dict[str, list[tuple[re.Pattern, dict[str, type], str, str]]] = {
        kind: [] for kind in _KINDS
    }

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        handlers: dict[str, list] = {kind: [] for kind in _KINDS}
        seen = set()
        for klass in cls.__mro__:
            for name, function in vars(klass).items():
                if name in seen:
                    continue
                seen.add(name)
                for kind, pattern in getattr(function, "_hc_simulates", []):
                    regex, types = _compile(pattern)
                    handlers[kind].append((regex, types, name, pattern))
        cls._handlers = handlers

    def __init__(self, instrument: Instrument, **settings: Any) -> None:
        self.instrument = instrument
        unknown = set(settings) - set(type(self).settings)
        if unknown:
            raise ValueError(
                f"{type(self).__name__} has no setting {sorted(unknown)[0]!r}; "
                f"it has {sorted(type(self).settings)}"
            )
        self.settings = dict(type(self).settings)
        self.check_settings(settings)
        self.settings.update(settings)
        self.lock = threading.RLock()
        self.active: dict[int, tuple[str, dict]] = {}
        self._found: dict[tuple[str, str], tuple[Callable, dict] | None] = {}
        names = {
            "get": set(instrument.read_commands)
            | set(instrument.dummy_returns)
            | set(instrument.descriptions),
            "set": set(instrument.set_commands),
            "call": set(instrument.commands),
        }
        for kind, handlers in self._handlers.items():
            for regex, _types, _name, pattern in handlers:
                if not any(regex.match(name) for name in names[kind]):
                    raise ValueError(
                        f"{type(self).__name__}: '{pattern}' matches no "
                        f"parameter of {instrument.name}"
                    )

    def _find(self, kind: str, name: str) -> tuple[Callable, dict] | None:
        key = (kind, name)
        if key not in self._found:
            self._found[key] = None
            for regex, types, method, _pattern in self._handlers[kind]:
                match = regex.match(name)
                if match:
                    fields = {k: types[k](v) for k, v in match.groupdict().items()}
                    self._found[key] = (getattr(self, method), fields)
                    break
        return self._found[key]

    def get(self, parameter: str, now: float) -> Any:
        """Return the reply for a parameter, or NOT_SIMULATED."""
        found = self._find("get", parameter)
        if found is None:
            return NOT_SIMULATED
        method, fields = found
        with self.lock:
            return method(now, **fields)

    def set(self, parameter: str, value: Any, now: float) -> bool:
        """Take a value that was set; return whether a method handled it."""
        found = self._find("set", parameter)
        if found is None:
            return False
        method, fields = found
        with self.lock:
            method(value, now, **fields)
        return True

    def call(self, command: str, arguments: tuple, now: float) -> bool:
        """Run a command; return whether a method handled it."""
        found = self._find("call", command)
        if found is None:
            return False
        method, fields = found
        with self.lock:
            method(arguments, now, **fields)
        return True

    def update_settings(self, now: float, **values: Any) -> None:
        """Change settings at ``now``; ValueError for a setting that does not exist.

        A simulator that computes its state lazily brings it up to ``now`` first,
        so that the new settings act from now on.
        """
        self.check_settings(values)
        with self.lock:
            self.settings.update(values)

    def check_settings(self, values: dict[str, Any]) -> None:
        """Raise ValueError for a setting that does not exist or is of another kind.

        A value must be of the kind of the default: a number for a number, a dict
        for a dict, and so on; a default of None takes anything. Extend it for
        more checks, and call ``super().check_settings(values)``.
        """
        unknown = set(values) - set(self.settings)
        if unknown:
            raise ValueError(
                f"no setting {sorted(unknown)[0]!r}; it has {sorted(self.settings)}"
            )
        for name, value in values.items():
            default = type(self).settings.get(name)
            if default is None or _same_kind(value, default):
                continue
            raise ValueError(
                f"setting {name}={value!r} is not a {_kind_name(default)}, "
                f"e.g. {default!r}"
            )

    def state(self) -> dict:
        """Return the inner state, e.g. for the fault tab; empty by default."""
        return {}
