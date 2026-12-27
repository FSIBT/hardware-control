"""Faults that every instrument offers in dummy mode."""

from __future__ import annotations

from typing import Any

import numpy as np

from .simulator import Fault

GENERIC_FAULTS: dict[str, Fault] = {
    "offline": Fault("The instrument does not connect."),
    "not_responding": Fault("The instrument is connected but answers nothing."),
    "frozen": Fault("A reading stays at its last value.", parameter=str),
    "offset": Fault("A reading is off by a value.", parameter=str, value=float),
    "drift": Fault(
        "A reading drifts away by a rate per second.", parameter=str, rate=float
    ),
    "refuse_set": Fault("The instrument refuses a value.", parameter=str),
}
"""The generic faults; ``parameter`` is filled in for each instrument."""


def is_number(value: Any) -> bool:
    """Whether offset and drift apply to a value."""
    return isinstance(value, int | float | np.number) and not isinstance(
        value, bool | np.bool_
    )


def apply_value_faults(
    value: Any, faults: list[tuple[str, dict, float]], now: float
) -> Any:
    """Add the offsets and drifts of ``faults`` (name, params, start) to a number."""
    if not is_number(value):
        return value
    kind = type(value)
    for name, params, start in faults:
        if name == "offset":
            value = value + params["value"]
        elif name == "drift":
            value = value + params["rate"] * (now - start)
    if issubclass(kind, int | np.integer):
        # an integer parameter stays one, e.g. a count
        return kind(round(value))
    return value
