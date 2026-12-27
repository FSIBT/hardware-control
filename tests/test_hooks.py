"""Test internal hooks"""

import functools

import pytest

import hardware_control as hc


class TestSimpleHooks:
    def test_call_hooks(self):
        """check that the call_hooks works as expected"""

        # no hook should leave value as is
        out = hc.hooks.call_hooks([], "test")
        assert out == "test"

        # hooks should change value
        def hook1(value):
            return "test1"

        def hook2(value):
            return "test2"

        def hook3(value):
            return "test3"

        out = hc.hooks.call_hooks([hook1, hook2, hook3], "test")
        assert out == "test3"

        # a None return value should break the chain of functions called
        def hook_stop(value):
            return None

        out = hc.hooks.call_hooks([hook1, hook_stop, hook3], "test")
        assert out is None

    def test_add_offset(self):
        func = hc.hooks.add_offset(3)

        assert func("1") == 4
        assert func("2") == 5

    def test_lookup_table(self):
        lookup = {"1": "one", "2": "two"}
        func = hc.hooks.create_converter(lookup)

        assert func("1") == "one"
        assert func("2") == "two"
        assert func("doesn't exist") == None

    def test_format_bool(self):
        func = hc.hooks.format_bool

        assert func("True") == "1"
        assert func("False") == "0"
        assert func(True) == "1"
        assert func("OFF") == "0"
        with pytest.raises(ValueError):
            func("garbage")

    def test_format_float(self):
        func = hc.hooks.format_float(".1E")
        assert func("1") == "1.0E+00"

        func = hc.hooks.format_float(".2E")
        assert func("1") == "1.00E+00"

    def test_format_int(self):
        func = hc.hooks.format_int

        assert func("1.0") == 1
        assert func("1.7") == 1
        assert isinstance(func(1.7), int)

    def test_last_n_values_converter(self):
        func = hc.hooks.last_n_values_converter(3)

        assert func([1]) == [1]
        assert func([1, 2]) == [1, 2]
        assert func([1, 2, 3]) == [1, 2, 3]
        assert func([1, 2, 3, 4]) == [2, 3, 4]
        assert func([1, 2, 3, 4, 5]) == [3, 4, 5]

    def test_make_negative(self):
        func = hc.hooks.make_negative

        assert func("1") == -1.0
        assert func(-1) == 1.0

    def test_max_len(self):
        func = hc.hooks.max_len_converter(5)

        assert func("1") == "1"
        assert func("12") == "12"
        assert func("123") == "123"
        assert func("1234") == "1234"
        assert func("12345") == "12345"
        assert func("123456") == "12345"
        assert func("1234567") == "12345"

    def test_scaling_converter(self):
        func = hc.hooks.scaling_converter(2)

        assert func("1") == 2.0
        assert func(1.5) == 3.0

    def test_substring_hook(self):
        func = hc.hooks.substring_hook(2, 5)
        assert func("0123456789") == "234"

        func = hc.hooks.substring_hook(2, -1)
        assert func("0123456") == "2345"

    def test_uppercaser(self):
        func = hc.hooks.uppercase

        assert func("1") == "1"
        assert func("ABC") == "ABC"
        assert func("abc") == "ABC"
        assert func("aBc") == "ABC"

    def test_expected_input_validator(self):
        func = hc.hooks.expected_input_validator(["A", "B"])

        assert func("A") == "A"
        assert func("B") == "B"

        func = hc.hooks.expected_input_validator(["A", "B"], default_val="C")

        assert func("A") == "A"
        assert func("B") == "B"
        assert func("1") == "C"

    def test_range_validator(self):
        func = hc.hooks.range_validator(0, 10)

        assert func("-1") == 0.0
        assert func("0") == 0.0
        assert func("1") == 1.0
        assert func("5") == 5.0
        assert func("10") == 10.0
        assert func("11") == 10.0


class MockApp:
    def __init__(self):
        self.data = [0]

    def get_instrument_parameter(self, inst, parameter):
        return self.data[-1]

    def set_instrument_parameter(self, inst, parameter, value, priority=2):
        self.data.append(value)


class MockConnection:
    def __init__(self):
        self.func = None

    def connect(self, func):
        self.func = func


class MockTimer:
    def __init__(self):
        self.timeout = MockConnection()

    def start(self, dt=1):
        for i in range(5):
            self.timeout.func()

    def stop(self):
        pass


class TestRampHook:
    def test_steps_and_min_value(self):
        app = MockApp()
        ramp = hc.hooks.Ramp(
            app,
            "instrument_dummy",
            "parameter_dummy",
            ramp_speed=1,
            timer_step=1000,
            min_value=10,
            epsilon=1,
        )

        ramp.timer = MockTimer()
        ramp.timer.timeout.connect(ramp.do_step)

        ramp(20)
        assert app.data == [0, 10, 11, 12, 13, 14]

        app = MockApp()
        ramp = hc.hooks.Ramp(
            app,
            "instrument_dummy",
            "parameter_dummy",
            ramp_speed=1,
            timer_step=500,
            min_value=10,
            epsilon=1,
        )

        ramp.timer = MockTimer()
        ramp.timer.timeout.connect(ramp.do_step)

        ramp(20)
        assert app.data == [0, 10, 10.5, 11, 11.5, 12]

        app = MockApp()
        ramp = hc.hooks.Ramp(
            app,
            "instrument_dummy",
            "parameter_dummy",
            ramp_speed=2,
            timer_step=500,
            min_value=10,
            epsilon=1,
        )

        ramp.timer = MockTimer()
        ramp.timer.timeout.connect(ramp.do_step)

        ramp(20)
        assert app.data == [0, 10, 11, 12, 13, 14]

    def test_call_function(self):
        app = MockApp()
        ramp = hc.hooks.Ramp(
            app,
            "instrument_dummy",
            "parameter_dummy",
            ramp_speed=1,
            timer_step=1000,
            min_value=10,
            epsilon=1,
        )
        ramp.timer = MockTimer()
        ramp.timer.timeout.connect(ramp.do_step)

        # no ramps below min_value
        ramp.next_value = 10
        assert ramp("10") == "10"
        assert ramp("10.2") == "10.2"
        assert ramp("9.8") == "9.8"
        assert ramp("0") == "0"

        # also the value that was set last is ramped: the instrument may not be there
        ramp.next_value = 15
        assert ramp("15") is None

        # this should start the ramp
        app.data = [0]
        ramp("20")
        assert app.data == [0, 10, 11, 12, 13, 14]


class TestHookCombinations:
    """Test combinations of multiple hooks."""

    def test_multiple_hooks_in_sequence(self):
        """Test chaining multiple hooks together."""
        # Create a chain: add_offset(5) -> scaling_converter(2)
        hook1 = hc.hooks.add_offset(5)
        hook2 = hc.hooks.scaling_converter(2)

        result = hc.hooks.call_hooks([hook1, hook2], "10")
        # 10 + 5 = 15, then 15 * 2 = 30
        assert result == 30.0

    def test_hook_chain_with_formatter(self):
        """Test hook chain ending with formatter."""
        # Chain: scaling_converter(2) -> format_float(".2f")
        hook1 = hc.hooks.scaling_converter(2)
        hook2 = hc.hooks.format_float(".2f")

        result = hc.hooks.call_hooks([hook1, hook2], "3.14159")
        # 3.14159 * 2 = 6.28318, formatted to .2f = "6.28"
        assert result == "6.28"

    def test_hook_chain_with_validation(self):
        """Test hook chain with validator."""
        # Chain: add_offset(10) -> range_validator(0, 100)
        hook1 = hc.hooks.add_offset(10)
        hook2 = hc.hooks.range_validator(0, 100)

        result = hc.hooks.call_hooks([hook1, hook2], "50")
        # 50 + 10 = 60, within range
        assert result == 60.0

        result = hc.hooks.call_hooks([hook1, hook2], "95")
        # 95 + 10 = 105, clamped to 100
        assert result == 100.0

    def test_hook_chain_breaking_early(self):
        """Test that None breaks the chain."""
        hook1 = hc.hooks.add_offset(5)
        hook2 = hc.hooks.expected_input_validator(["A", "B"])  # Will return None
        hook3 = hc.hooks.scaling_converter(2)  # Should not be called

        result = hc.hooks.call_hooks([hook1, hook2, hook3], "10")
        # hook1: 10 + 5 = 15
        # hook2: "15" not in ["A", "B"], returns None
        # hook3: never called
        assert result is None

    def test_string_manipulation_chain(self):
        """Test chaining string manipulation hooks."""
        # Chain: substring_hook -> uppercase
        hook1 = hc.hooks.substring_hook(0, 3)
        hook2 = hc.hooks.uppercase

        result = hc.hooks.call_hooks([hook1, hook2], "hello world")
        # Substring [0:3] = "hel", uppercase = "HEL"
        assert result == "HEL"

    def test_numeric_conversion_chain(self):
        """Test numeric conversion and formatting."""
        # Chain: format_int -> add_offset(10) -> format_float(".1f")
        hook1 = hc.hooks.format_int  # "3.7" -> "3"
        hook2 = hc.hooks.add_offset(10)  # "3" + 10 -> 13
        hook3 = hc.hooks.format_float(".1f")  # 13 -> "13.0"

        result = hc.hooks.call_hooks([hook1, hook2, hook3], "3.7")
        assert result == "13.0"

    def test_lookup_with_fallback(self):
        """Test lookup table with default value."""
        lookup = {"on": "1", "off": "0"}
        hook1 = hc.hooks.create_converter(lookup)
        # If lookup returns None, we'd want a default

        result = hc.hooks.call_hooks([hook1], "on")
        assert result == "1"

        result = hc.hooks.call_hooks([hook1], "off")
        assert result == "0"

        result = hc.hooks.call_hooks([hook1], "invalid")
        assert result is None

    def test_scaling_and_clamping(self):
        """Test scaling followed by range validation."""
        # Scale by 0.5, then clamp to [0, 5]
        hook1 = hc.hooks.scaling_converter(0.5)
        hook2 = hc.hooks.range_validator(0, 5)

        result = hc.hooks.call_hooks([hook1, hook2], "8")
        # 8 * 0.5 = 4.0, within [0, 5]
        assert result == 4.0

        result = hc.hooks.call_hooks([hook1, hook2], "20")
        # 20 * 0.5 = 10.0, clamped to 5.0
        assert result == 5.0

    def test_negative_and_scale(self):
        """Test make_negative followed by scaling."""
        hook1 = hc.hooks.make_negative
        hook2 = hc.hooks.scaling_converter(2)

        result = hc.hooks.call_hooks([hook1, hook2], "5")
        # 5 -> -5.0, then -5.0 * 2 = -10.0
        assert result == -10.0

    def test_empty_hook_list(self):
        """Test that empty hook list returns value unchanged."""
        result = hc.hooks.call_hooks([], "test_value")
        assert result == "test_value"

        result = hc.hooks.call_hooks([], "123")
        assert result == "123"

    def test_single_hook(self):
        """Test single hook in list."""
        hook = hc.hooks.add_offset(100)
        result = hc.hooks.call_hooks([hook], "50")
        assert result == 150

    def test_max_len_with_formatting(self):
        """Test max_len combined with formatting."""
        hook1 = hc.hooks.format_float(".6f")  # Format to 6 decimals
        hook2 = hc.hooks.max_len_converter(5)  # Truncate to 5 chars

        result = hc.hooks.call_hooks([hook1, hook2], "3.14159")
        # "3.14159" -> "3.141590", truncate to "3.141"
        assert len(result) <= 5

    def test_bool_conversion_chain(self):
        """Test boolean conversion and validation."""
        hook1 = hc.hooks.format_bool  # Convert to "1" or "0"
        hook2 = hc.hooks.expected_input_validator(["0", "1"])

        result = hc.hooks.call_hooks([hook1, hook2], "True")
        assert result == "1"

        result = hc.hooks.call_hooks([hook1, hook2], "False")
        assert result == "0"

    def test_offset_then_format_int(self):
        """Test adding offset then formatting as int."""
        hook1 = hc.hooks.add_offset(5.7)
        hook2 = hc.hooks.format_int

        result = hc.hooks.call_hooks([hook1, hook2], "10.2")
        # 10.2 + 5.7 = 15.9, format_int -> 15
        assert result == 15


def test_ramp_waits_for_the_first_value():
    class App:
        def __init__(self):
            self.read, self.sent, self.requests = None, [], 0

        def get_instrument_parameter(self, instrument, parameter):
            return self.read

        def update_instrument_parameter(self, instrument, parameter):
            self.requests += 1

        def set_instrument_parameter(self, instrument, parameter, value, priority):
            self.sent.append(value)

    class Timer:
        def start(self, step):
            pass

        def stop(self):
            pass

    app = App()
    ramp = hc.hooks.Ramp(app, "PSU", "V", ramp_speed=10, timer_step=1000)
    ramp.timer = Timer()
    assert ramp("100") is None
    ramp.do_step()
    app.read = "nan"
    ramp.do_step()
    assert app.sent == [] and app.requests == 2
    app.read = "50"  # the output is on: the ramp starts there
    ramp.do_step()
    assert app.sent == [60]


class CallableHook:
    def __call__(self, value):
        return value == "True"


@pytest.mark.parametrize(
    "function, expected",
    [
        (lambda value: value == "True", True),
        (lambda value: value if value != "False" else None, True),
        (lambda value: value in ("True", "ON"), True),
        (lambda value: [v for v in value if (lambda: v == "True")()], True),
        (functools.partial(lambda a, value: value == "False", 1), True),
        (CallableHook().__call__, True),
        (CallableHook(), True),
        (lambda value: value is True, False),
        (lambda value: value in (True, "True"), False),
        (lambda value: str(value) == "True", False),
        (lambda value: print("True or False") or value, False),
        (hc.hooks.create_converter({"True": 1}), False),
        (hc.hooks.format_bool, False),
        (float, False),
    ],
)
def test_hooks_that_expect_text_are_found(function, expected):
    assert hc.hooks.compares_with_text(function) is expected


class SteppedRamp:
    """An App with a ramp whose timer only runs if the test calls ``step``."""

    def __init__(self, value, **settings):
        self.value, self.sent, self.running = value, [], False
        settings = {"ramp_speed": 10, "timer_step": 1000} | settings
        self.ramp = hc.hooks.Ramp(self, "PSU", "V", **settings)
        self.ramp.timer = self

    def get_instrument_parameter(self, instrument, parameter):
        return self.value

    def set_instrument_parameter(self, instrument, parameter, value, priority=1):
        value = self.ramp(value)
        if value is not None:
            self.value = float(value)
            self.sent.append(self.value)

    def start(self, step):
        self.running = True

    def stop(self):
        self.running = False

    def set(self, value):
        self.set_instrument_parameter("PSU", "V", value)

    def step(self):
        if self.running:
            self.ramp.do_step()


@pytest.mark.parametrize("value", [0, 20])  # off, and stay where it is
def test_a_value_that_is_not_ramped_ends_the_ramp(value):
    app = SteppedRamp(0)
    app.set(100)
    app.step()
    app.step()
    assert app.sent == [10, 20]
    app.set(value)
    for _ in range(3):
        app.step()
    assert app.sent == [10, 20, value]
    app.set(value + 25)
    for _ in range(5):
        app.step()
    assert app.sent[3:] == [value + 10, value + 25]


def high_voltage(value=0):
    """A ramp like the one of a high voltage supply: jump to 30 kV, then 0.5 kV steps."""
    return SteppedRamp(value, ramp_speed=1, timer_step=500, min_value=30, epsilon=0.1)


def test_a_high_voltage_jumps_to_the_min_value_and_then_ramps():
    app = high_voltage()
    app.set(60)
    for _ in range(4):
        app.step()
    assert app.sent == [30, 30.5, 31, 31.5]


def test_the_same_value_again_ramps_if_the_instrument_is_not_there():
    """E.g. the supply switched off by itself and the user sets the value again."""
    app = high_voltage()
    app.set(32)
    for _ in range(10):
        app.step()
    assert app.sent[-1] == 32
    assert not app.running

    app.value = 0  # tripped, the setpoint of the App is still 32
    app.sent = []
    app.set(32)
    assert app.sent == []  # nothing set directly
    for _ in range(10):
        app.step()
    # the last step can be up to epsilon larger
    assert app.sent == [30, 30.5, 31, 32]


def test_the_same_value_again_is_set_at_once_if_it_is_there():
    app = high_voltage()
    app.set(32)
    for _ in range(10):
        app.step()
    app.sent = []
    app.set(32)
    app.step()
    assert app.sent == [32]
    assert not app.running


def test_a_new_ramp_starts_at_the_value_that_was_read():
    """A ramp that did not finish, e.g. since the instrument was slower."""
    app = high_voltage()
    app.set(40)
    for _ in range(3):
        app.step()
    assert app.sent == [30, 30.5, 31]
    app.value = 30.2  # what the instrument reached
    app.sent = []
    app.set(40)
    app.step()
    assert app.sent == [30.7]


@pytest.mark.parametrize(
    "scale, reply, expected",
    [(1e-6, "5", 5e-6), (1e-3, "7", 7e-3), (1e6, "5e-06", 5.0), (2.5, "2", 5.0)],
)
def test_scaling_gives_the_closest_float(scale, reply, expected):
    assert hc.hooks.scaling_converter(scale)(reply) == expected
