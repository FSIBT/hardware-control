"""The description of an instrument parameter: its type, unit, limits, and choices."""

from collections.abc import Sequence
from dataclasses import dataclass, fields
import json
import math
from numbers import Integral, Real
from typing import Any

import numpy as np

TRUE_TEXTS = frozenset({"true", "1", "on"})
FALSE_TEXTS = frozenset({"false", "0", "off"})

# the types a parameter can have, by the name that is sent to other programs
TYPES = {
    "float": float,
    "int": int,
    "bool": bool,
    "str": str,
    "dict": dict,
    "array": np.ndarray,
}
TYPE_NAMES = {python_type: name for name, python_type in TYPES.items()}


def to_bool(value: Any) -> bool:
    """Convert a value with an obvious meaning to True or False.

    Text is not simply passed to ``bool``, since every text that is not empty,
    also "False", would be True.

    Raises
    ------
    ValueError
        If it is not clear what the value means
    """
    if isinstance(value, bool | np.bool_):
        return bool(value)
    if isinstance(value, Real) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        text = value.strip().casefold()
        if text in TRUE_TEXTS:
            return True
        if text in FALSE_TEXTS:
            return False
        try:
            return to_bool(float(text))
        except ValueError:
            pass
    raise ValueError(f"'{value}' is neither on nor off")


def to_number(value: Any) -> int | float:
    """Convert a number, or a text with a number, and keep whole numbers whole.

    Raises
    ------
    ValueError
        If the value is not a number, which includes True and False
    """
    if isinstance(value, bool | np.bool_):
        raise ValueError(f"'{value}' is not a number")
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        return float(value)
    if isinstance(value, str):
        for number_type in (int, float):
            try:
                return number_type(value)
            except ValueError:
                pass
    raise ValueError(f"'{value}' is not a number")


def to_int(value: Any) -> int:
    """Convert a whole number, also one that is written as 5.0 or "+5.0E+00".

    Raises
    ------
    ValueError
        If the value is not a whole number
    """
    number = to_number(value)
    if isinstance(number, float):
        if not number.is_integer():
            raise ValueError(f"'{value}' is not a whole number")
        number = int(number)
    return number


def to_array(value: Any) -> np.ndarray:
    """Convert lists, or a text with lists in the JSON format, to an array.

    Raises
    ------
    ValueError
        If this is not possible
    """
    if isinstance(value, str):
        value = json.loads(value)
    return np.asarray(value)


def to_dict(value: Any) -> dict:
    """Return a dictionary as it is; nothing can be converted to one."""
    if not isinstance(value, dict):
        raise ValueError(f"'{value}' is not a dictionary")
    return value


def to_json(value: Any) -> Any:
    """Convert values that JSON does not know, for the ``default`` of ``json.dumps``."""
    if isinstance(value, np.ndarray | np.generic):
        return value.tolist()
    return str(value)


CONVERTERS = {
    float: lambda value: float(to_number(value)),
    int: to_int,
    bool: to_bool,
    str: str,
    dict: to_dict,
    np.ndarray: to_array,
}


def is_change(old: Any, new: Any) -> bool:
    """Return True if a new value is different from the old one.

    An array always counts as different. Comparing large ones takes time, and a driver
    can use the memory of the old one again.
    """
    if isinstance(old, np.ndarray) or isinstance(new, np.ndarray):
        return True
    if old is None or new is None:
        return old is not new
    if old != old and new != new:  # NaN
        return False
    # 1 and True are equal, but not the same
    return isinstance(old, bool) is not isinstance(new, bool) or bool(old != new)


@dataclass(frozen=True)
class Parameter:
    """What is known about a parameter before it has a value.

    Parameters
    ----------
    type
        One of float, int, bool, str, dict, numpy.ndarray, or None if it is not
        known. Values are then passed on as they are.
    unit
        The unit of the value, e.g. "V"
    minimum, maximum
        The smallest and the largest value that can be set
    choices
        The values that can be set
    restore
        If the App can set the last value again after a crash of the program

    Raises
    ------
    ValueError
        If the description does not make sense
    """

    type: Any = None
    unit: str = ""
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple = ()
    restore: bool = False

    def __post_init__(self) -> None:
        if self.type is not None and self.type not in CONVERTERS:
            raise ValueError(
                f"unknown type {self.type}, use one of {', '.join(TYPES)}, or None"
            )
        if self.has_limits() and self.type not in (int, float, None):
            raise ValueError("only numbers can have a minimum or maximum")
        if None not in (self.minimum, self.maximum) and self.minimum > self.maximum:
            raise ValueError(
                f"the minimum {self.minimum} is above the maximum {self.maximum}"
            )
        # a list or the keys of a dictionary are fine too
        choices = () if self.choices is None else tuple(self.choices)
        if self.type is not None:
            choices = tuple(self.convert(choice) for choice in choices)
        object.__setattr__(self, "choices", choices)

    def has_limits(self) -> bool:
        """Return True if there is a minimum or a maximum."""
        return self.minimum is not None or self.maximum is not None

    def convert(self, value: Any) -> Any:
        """Convert a value that was read to the type of the parameter.

        Raises
        ------
        ValueError
            If this is not possible
        """
        if self.type is None:
            return value
        return CONVERTERS[self.type](value)

    def check(self, value: Any) -> Any:
        """Return the value to set, converted to the type of the parameter.

        A value that is not allowed is never changed to one that is, but upper
        and lower case do not matter for a choice. A whole
        number stays one, also for the type float: the instrument gets 5 if the
        user entered 5.

        Raises
        ------
        ValueError
            If the value cannot be converted, or is not allowed
        """
        if self.type is not str and isinstance(value, str) and not value.strip():
            raise ValueError("the value is empty")
        if self.type is float or (self.type is None and self.has_limits()):
            value = to_number(value)
            if math.isnan(value):
                raise ValueError("NaN cannot be set")
        else:
            value = self.convert(value)
        if self.minimum is not None and value < self.minimum:
            raise ValueError(f"{value} is below the minimum of {self.minimum}")
        if self.maximum is not None and value > self.maximum:
            raise ValueError(f"{value} is above the maximum of {self.maximum}")
        if self.choices and value not in self.choices:
            # "Sine" and "SINE" are the same
            same = [
                c for c in self.choices if str(c).casefold() == str(value).casefold()
            ]
            if len(same) == 1:
                return same[0]
            choices = ", ".join(str(choice) for choice in self.choices)
            raise ValueError(f"'{value}' is not one of: {choices}")
        return value

    def as_dict(self) -> dict:
        """Return the description for a message; :meth:`from_dict` reads it."""
        return {
            "type": TYPE_NAMES.get(self.type),
            "unit": self.unit,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "choices": list(self.choices),
            "restore": self.restore,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Parameter":
        """Create a description from the result of :meth:`as_dict`."""
        # a later version can have more of them
        known = {f.name for f in fields(cls)}
        data = {name: value for name, value in data.items() if name in known}
        return cls(**{**data, "type": TYPES.get(data.get("type"))})


def check_arguments(descriptions: dict[str, Parameter], values: Sequence) -> list:
    """Return the arguments of a command, converted to their types.

    Raises
    ------
    ValueError
        If the number of arguments is wrong, or one of them is not allowed
    """
    if len(values) != len(descriptions):
        names = ", ".join(descriptions) or "none"
        raise ValueError(
            f"needs {len(descriptions)} arguments ({names}), got {len(values)}"
        )
    checked = []
    for (name, description), value in zip(descriptions.items(), values, strict=True):
        try:
            checked.append(description.check(value))
        except (ValueError, TypeError) as e:
            raise ValueError(f"{name}: {e}") from e
    return checked
