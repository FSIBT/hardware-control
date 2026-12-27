"""Functions that can be used in hooks for instrument parameters and commands.

A hook function takes a single argument, the `value`, and returns the
`modified value` or `None`. If `None` is returned no further hooks (if
they exist) will be executed.

To create a hook function that depends on other variables, you can
create a function that returns another function (similar to
decorators), e.g.:

Example
-------
>>> def create_hook(arg):
...     def hook(value):
...         return value + arg
...
...     return hook


"""

from collections.abc import Callable
from functools import partial
import inspect
import logging
import math
from typing import Any

import numpy as np
from PyQt6.QtCore import QObject, QTimer

from .parameter import to_bool, to_int

logger = logging.getLogger(__name__)


def call_hooks(hooks_list: list[Callable], value: Any) -> Any:
    """Call a list of functions and return the final value.

    See :func:`call_hooks_traced` for details.
    """
    return call_hooks_traced(hooks_list, value)[0]


def call_hooks_traced(
    hooks_list: list[Callable], value: Any
) -> tuple[Any, Callable | None]:
    """Call a list of functions and report which one stopped the value.

    If any of the functions returns None, the final value will be
    ignored and no further hooks will be called.

    Every hook function must take a single parameter: the value of the
    parameter to be set (set to None for commands)

    If a hook needs several parameters, one should pass these in when
    defining the hook using lambda functions, e.g.:

    app.add_hook(instrument, parameter, 'pre_set_hooks', lambda x: change_ui(app, x, widget))

    where app and widget are defined in the environment where add_hook
    is called.

    Parameters
    ----------
    hooks_list
       A list of functions or callable objects
    values
       The value to be manipulated

    Returns
    -------
    The final value and the hook that returned None. Both are None if
    the value was already None, and the hook is None if all hooks passed.
    """
    # an array cannot be compared with a text
    if value is None or (isinstance(value, str) and value == "None"):
        return None, None

    for hook in hooks_list:
        if callable(hook):
            value = hook(value)
            if value is None:
                return None, hook
    return value, None


def list_hook_names(hooks_list: list[Callable]) -> list[str]:
    """List the function names of all hooks in a given list of hooks."""
    return [getattr(hook, "__name__", type(hook).__name__) for hook in hooks_list]


# functions and classes in this module whose result has the unit of the value
SAME_UNIT = frozenset(
    {
        "Ramp",
        "expected_input_validator",
        "format_float",
        "format_int",
        "last_n_values_converter",
        "range_validator",
        "reject_above_limit",
    }
)


def keeps_unit(function: Callable) -> bool:
    """Return True for hooks of this module that don't change the unit of a value.

    For all others, e.g. your own ones, we cannot know.
    """
    if not hasattr(function, "__qualname__"):
        function = type(function)
    return (
        function.__module__ == __name__
        and function.__qualname__.partition(".")[0] in SAME_UNIT
    )


def compares_with_text(function: Callable) -> bool:
    """Return True if a function seems to compare a value with "True" or "False".

    Up to version 4 values that are on or off could be this text. A function that
    handles both, or converts the value to text, is fine.
    """
    if isinstance(function, partial):
        function = function.func
    if not hasattr(function, "__code__"):  # an object, e.g. Ramp
        function = getattr(type(function), "__call__", None)
    code = getattr(inspect.unwrap(function), "__code__", None)
    codes = [code] if code is not None else []
    while codes:
        code = codes.pop()
        codes.extend(c for c in code.co_consts if inspect.iscode(c))
        if "str" in code.co_names:
            continue
        for constant in code.co_consts:
            if not isinstance(constant, tuple | frozenset):
                constant = (constant,)
            if any(c is True or c is False for c in constant):
                continue
            if any(isinstance(c, str) and c in ("True", "False") for c in constant):
                return True
    return False


# Converters
def add_offset(offset):
    """Convert `value` to float and add `offset` to it."""

    def converter(value):
        value = float(value) + float(offset)
        return value

    return converter


def create_converter(lookuptable: dict) -> Callable:
    """Replaces the parameter value with one stored in a dictionary.

    The dictionary consists of "old value":"new value" pairs. The type of the
    old value does not matter: True and "True" are the same, and so are 5 and "5".
    """
    by_text = {str(old): new for old, new in lookuptable.items()}

    def converter(value: Any):
        text = str(value)
        if isinstance(value, float) and value.is_integer() and text not in by_text:
            text = str(int(value))
        if text not in by_text:
            logger.error(f"Value '{value}' not in lookuptable '{lookuptable}'")
            return None
        return by_text[text]

    return converter


def format_bool(value: Any) -> str:
    """Convert True/False to 1/0; also accepts texts such as "True" and "ON".

    Raises
    ------
    ValueError
        If it is not clear what the value means
    """
    return str(int(to_bool(value)))


def format_float(format_type=".17", as_string=True):
    """Convert value to float and format using any f-string format."""

    def converter(value):
        if as_string:
            return f"{float(value):{format_type}}"
        else:
            return float(value)

    return converter


def format_int(value: Any) -> int:
    """Convert value to int; digits after the decimal point are cut off."""
    try:
        return to_int(value)
    except ValueError:
        return int(float(value))


def last_n_values_converter(num_of_values: int) -> Callable:
    """Assume `value` is a list and only return the last `num_of_values` entries."""

    def converter(value):
        # TODO: should do some type checking here and error logging
        n = len(value)
        if n > num_of_values:
            return value[-num_of_values:]
        return value

    return converter


def make_negative(value: Any) -> float:
    """Convert to float and multiple by -1."""
    return -1 * float(value)


def max_len_converter(max_length: int) -> Callable:
    """Ensure that a string is not longer than `max_length`."""

    def converter(value):
        if len(value) > max_length:
            return value[0:max_length]
        return value

    return converter


def scaling_converter(scale_val):
    """Convert `value` to float and scale by `scale_val`.

    A scale such as 1e-6 divides by 1000000 instead, since a division is rounded
    correctly: "5" becomes 5e-06, not 4.9999999999999996e-06.
    """
    divisor = None
    if scale_val and abs(scale_val) < 1:
        inverse = 1 / scale_val
        if abs(inverse - round(inverse)) < 1e-9 * abs(inverse):
            divisor = round(inverse)

    def converter(value):
        if divisor is not None:
            return float(value) / divisor
        return float(value) * scale_val

    return converter


def substring_hook(min_char: int = None, max_char: int = None):
    """Return a substring `value[min_char:max_char]`."""

    def converter(value):
        if min_char is None:
            value = value[:max_char]
        elif max_char is None:
            value = value[min_char:]
        else:
            value = value[min_char:max_char]
        return value

    return converter


def uppercase(value: str) -> str:
    """Convert to uppercase."""
    return value.upper()


def splitter(idx_lst: list, delimiter: str = ","):
    """Split a string into parts and only return n of those parts.

    idx_lst : List
        Indices of elements in split string to return
    delimiter : str
        delimiter to use in split function
    """

    def converter(value):
        values_lst = np.array(value.split(delimiter))
        return delimiter.join(values_lst[idx_lst])

    return converter


# Validators
def expected_input_validator(types: list, default_val=None):
    """Ensures `value` is in a specified list, returns a default if this is not the case.

    The type does not matter: 5 is accepted if the list has "5".
    """
    texts = [str(entry) for entry in types]

    def validator(value):
        is_expected = str(value) in texts
        if not is_expected and default_val is not None:
            logger.info(
                f"Unfamiliar with input '{value}'. Using '{default_val}' instead."
            )
            return default_val
        if not is_expected:
            logger.error(f"Input value of '{value}' is invalid.")
            return
        return value

    return validator


def range_validator(min_val: float, max_val: float):
    """Ensure `value` is in a specified numerical range.

    If the value is outside of the range, the value gets replaces by the min/max value.
    """

    def validator(value):
        value = float(value)
        return max(min(value, max_val), min_val)

    return validator


def reject_above_limit(
    get_limit: Callable[[], float | None], name: str, allow_negative: bool = True
):
    """Reject a value whose magnitude is above a limit, so that it is never sent.

    Unlike :func:`range_validator`, the value is not changed: a value within
    the limit is passed on as it is; for anything else, including NaN and
    text that is not a number, an error is logged and None is returned.

    Parameters
    ----------
    get_limit
        Function that returns the present limit, or None for no limit. The
        sign of the limit is ignored, since it applies to the magnitude.
    name
        Name of the setting for the log message.
    allow_negative
        If False, negative values are rejected too.
    """

    def validator(value):
        limit = get_limit()
        if limit is None:
            return value
        limit = abs(limit)
        try:
            number = float(value)
        except (TypeError, ValueError):
            logger.error(f"{name}: rejected '{value}', it is not a number.")
            return None
        # written so that NaN is rejected
        if not abs(number) <= limit:
            logger.error(f"{name}: rejected {value}, it is above the limit of {limit}.")
            return None
        if number < 0 and not allow_negative:
            logger.error(f"{name}: rejected {value}, it is negative.")
            return None
        return value

    return validator


class Ramp(QObject):
    """Ramp a setting up and down via a timer.

    This can be useful for, e.g., high voltage power supplies that do
    not support ramping.

    The class can be used as a hook. If there are several hooks, this
    should be the first one, so that the ramp units are all in the
    same units as on the UI, e.g. before any scaling happens.

    Parameters
    ----------
    app
        The main app.
    instrument
        The instrument name
    set_parameter
        The instrument parameter for setting the voltage
    ramp_speed
        The change in the parameter (in UI units) per second.
    read_parameter
        The instrument parameter to reading the current voltage (if empty, then set_parameter will be used)
    timer_step
        The time between steps, in ms. (default 500 ms)
    min_value
        Only scan when we are above this value
    epsilon
        Stop when we are within epsilon of target value

    """

    # returning None from this hook means that the value will be set
    # later by the ramp, not that it was rejected
    defers_set = True

    def __init__(
        self,
        app,
        instrument: str,
        set_parameter: str,
        ramp_speed: int,
        read_parameter: str = "",
        timer_step: int = 500,
        min_value: float = 0,
        epsilon: float = 1e-4,
    ):
        super().__init__()
        self.app = app
        self.instrument = instrument
        self.set_parameter = set_parameter
        self.read_parameter = read_parameter or set_parameter

        self.ramp_speed = ramp_speed
        self.timer_step = timer_step  # in ms
        self.min_value = min_value
        self.epsilon = epsilon

        self.target_value = 0
        self.current_value = 0
        self.next_value = 0
        # True while the ramp itself sets a value
        self._is_step = False

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.do_step)

    def _read_current(self) -> float | None:
        """The last value read back, None if there is none yet."""
        value = self.app.get_instrument_parameter(self.instrument, self.read_parameter)
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
        return value if math.isfinite(value) else None

    def do_step(self) -> None:
        """Execute one ramping step.

        Calculated the next value in the ramping cycle and set it via the app.
        """
        if self.current_value is None:
            # the ramp has to start at the value the instrument has now
            self.current_value = self._read_current()
            if self.current_value is None:
                self.app.update_instrument_parameter(
                    self.instrument, self.read_parameter
                )
                return

        delta = self.ramp_speed * (self.timer_step / 1000)

        if self.target_value > self.current_value:
            self.next_value = self.current_value + delta
        else:
            self.next_value = self.current_value - delta

        # no ramping below min_value
        if self.next_value < self.min_value:
            self.next_value = self.min_value

        # if we are close just go directly to the target_value value and stop the timer
        if abs(self.next_value - self.target_value) < self.epsilon + delta:
            self.next_value = self.target_value
            self.timer.stop()

        self._is_step = True
        try:
            self.app.set_instrument_parameter(
                self.instrument, self.set_parameter, self.next_value, priority=2
            )
        finally:
            self._is_step = False
        self.current_value = self.next_value

    def __call__(self, value):
        """This is the function that is used as a hook

        We need to let expected values pass through and start the ramp otherwise.
        """
        value_orig = value
        value = float(value)
        if self._is_step:
            return value_orig

        # there is nothing to ramp below the min value. A ramp that is still going on
        # ends here, e.g. if the user sets 0
        if value < self.min_value + self.epsilon:
            self.timer.stop()
            self.target_value = self.current_value = self.next_value = value
            return value_orig

        # Start a new ramp, also for the value that was set last: the instrument may
        # no longer be there, e.g. after it switched off by itself, or after a ramp
        # that did not finish. It always starts at the value that the instrument has
        # now, so a value that is already there is set in the first step.
        self.target_value = value
        self.current_value = self._read_current()
        if self.current_value is None:
            logger.warning(
                f"Ramp of {self.instrument} {self.set_parameter} to {value}: waiting "
                f"for a value of {self.read_parameter}"
            )
        self.timer.start(self.timer_step)
