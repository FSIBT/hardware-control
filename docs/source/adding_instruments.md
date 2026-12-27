# Add a New Instrument

If there is an instrument you would like to use with Hardware Control
but no driver is available yet, you are encouraged to write your
own. If you are feeling generous, you can contribute it to Hardware
Control for future distributions (see contribution guidelines for
help)! Since most of the work is done in the base class, adding a new
instrument can be relatively straight forward. This step-by-step guide
is designed to help walk you through the process of creating a new
driver.

**Note:** If you're migrating from version 3.x, see the [Migration Guide](migration_guide.md)
for details on the new connection API introduced in version 4.0.0.

## 1. Start With a Template

Start by duplicating an existing driver for the same type of
instrument (e.g.  if you are adding a driver for a new oscilloscope,
the oscilloscope driver 'Keysight_4000X' for the Keysight 4000X
oscilloscope would be a good place to start).  This can help you get
off on the right foot with regard to common tasks such as writing
import statements, configuring logger, and adding parameters and
commands.

## 2. Implement the `__init__()` Function

The instrument base class (which all instrument drivers typically
inherit from) takes care of most things in the init function, but
there are still a few details that need to be written for your
specific instrument driver. A standard driver takes at least two
arguments -- an `instrument_name` and a `connection_address` -- which
need to be set or passed to the instrument base class using
`super().__init__(instrument_name, connection_addr)`. It is also nice
to set `self.manufacturer` and `self.model`, but this is not a
requirement.

After settings these basic variables, the main task is to define all
the possible commands and parameters that are available in the
instrument. This is done by using calls to `self.add_command` and
`self.add_parameter`. `self.add_command` requires that you define an
HC-specific name as a string (for example, `TRIGGER`) and a command
that will be passed to the instrument. `self.add_parameter` also
requires a name (for example, `CH1_VOLTAGE`) and has the option of
initializing two types of commands: a read command and a write command
for reading from and writing to an instrument, respectively. A
parameter can be initialized with a single read command, a single
write command, or both.

When defining these parameters and commands, you can also add custom
hooks that act before calling a command, before setting a value,
and/or after reading a value.

In dummy mode (`--dummy`) a program runs without its instruments. A
parameter then returns its `dummy_return`: what the instrument would reply
to the read command, e.g. `"#BD:00,CMD:OK,VAL:10.0"` for the CAEN R series.
The post hooks of the driver run on it as on a real reply, so dummy mode
also tests the parsing of the driver. `dummy_return` can also be a function,
e.g. for random values, which returns such a reply. A value that is set in
dummy mode is read back as it was set. Set functions of a driver (a
`set_command` that is a function) are called in dummy mode too, and must not
use the connection then (check `self._dummy`).

To make a value follow a value that was set, use a block from
`hardware_control.simulation` as `dummy_return`. It computes a number in the
units of the instrument when the value is read; `dummy_reply` turns it into
the reply:

```python
self.add_parameter(
    f"CH{channel}_V_OUT",
    read_command=f"$BD:00,CMD:MON,CH:{channel},PAR:VMON",
    post_hooks=[_parse_instrument_response],
    dummy_return=Ramp(follow=f"CH{channel}_V_SET", rate=13) + Noise(0.1),
    dummy_reply="#BD:00,CMD:OK,VAL:{}",
)
```

For an instrument that behaves like the real one, write a `Simulator` and name
it in the class attribute `simulator` of the driver. Its methods answer
parameters, in the units of the instrument; a method that returns
`NOT_SIMULATED`, and a parameter without a method, use `dummy_return`:

```python
from hardware_control.simulation import Simulator, simulates, simulates_set


class SupplySimulator(Simulator):
    def __init__(self, instrument, **settings):
        super().__init__(instrument, **settings)
        self.v_set = {}

    @simulates_set("CH{channel}_V_SET")
    def set_voltage(self, value, now, channel):
        self.v_set[channel] = value

    @simulates("CH{channel}_V_OUT")
    def voltage(self, now, channel):
        return self.v_set.get(channel, 0.0)
```

`instruments/caen/caen_simulator.py` is a complete example, with ramps, a
current limit, trips, and faults that `app.simulation` triggers.

The class attribute `settings` holds the defaults of the settings, which the fault tab
and `app.simulation.settings(...)` change, e.g. `settings = {"trip_time": 1.0}`. A new
value must be of the kind of its default (a number for a number, a dict for a dict);
extend `check_settings(values)` for more checks, as the CAEN simulator does for `load`.
How a program uses the faults, and how a world couples simulated instruments, is in
[Simulation and dummy mode](simulation.md).

`tests/test_driver_descriptions.py` checks every driver in dummy mode: it
reads every parameter, and sets every parameter that can be set and reads it
back. Add a new driver to its `DRIVERS` list.

The reason we remap the instrument's command syntax to new command
names in the `add_parameter` and `add_command` functions is to ensure
that the widgets can base their UIs on generic command/parameter names
that can work for all instruments of a similar type. The driver's
purpose is to translate the generic commands to the syntax required
for your specific instrument. Because of this, if you plan on using
your driver with an existing Hardware-Control GUI, you will need to
make sure the `name` field in the calls to `add_parameter` and
`add_command` in your driver agrees with the corresponding names in
the widget interface that you intend to use.

Note that to get a usable instrument driver, you only need to
implement the commands and parameters you want to use. There is no
need to implement every command available to the instrument or the
widget (although this would be nice).

**Important:** When using `add_parameter()`, you must provide at least one of
`read_command` or `set_command`. The base class validates this and will log
an error if neither is provided.

## 3. Implement Connection Methods (If Needed)

*Changed in version 4.0.0*

Most instruments use the standard connection types (VISA, socket, modbus) and
don't need custom connection code. However, if your instrument requires special
connection handling (e.g., USB libraries, custom protocols), you should override
the connection methods.

**Important:** Do NOT override `try_connect()`. It uses the template method pattern
and manages connection state automatically. Override these methods instead:

### `establish_connection()`

Override this to create your device connection. This is called by the base class
when the instrument is not yet online.

```python
def establish_connection(self):
    """Establish connection to the instrument.

    This method should:
    - Create self.device
    - Configure the connection
    - Return True on success, False on failure

    This method does NOT need to:
    - Check if already online (handled by base class)
    - Set self._online (handled by base class)
    - Close old connections (handled by cleanup_connection)
    """
    # Example: USB device using custom library
    self.device = my_usb_library.connect(self.device_id)
    return True  # or False if failed
```

### `cleanup_connection()` (Optional)

Override this only if your device needs custom cleanup beyond calling `.close()`.

```python
def cleanup_connection(self):
    """Clean up connection resources."""
    if self.device is not None:
        self.device.shutdown()  # Custom cleanup
        self.device.release_hardware()
        self.device = None
```

### `on_connect()` (Optional)

Override this to send initialization commands after the connection is established
and verified.

```python
def on_connect(self):
    """Send initialization commands after connection."""
    # Called AFTER establish_connection() succeeds
    # and AFTER check_connection() verifies it works
    self.device.clear_buffer()
    self.device.enable_user_mode()
```

**Benefits of the new API:**
- Automatic resource cleanup (no leaks)
- Automatic state management
- Automatic dummy mode handling
- Simpler, more focused code

See the [Migration Guide](migration_guide.md) for detailed examples and the
rationale behind this change.

## 4. Interfacing with the Instrument through Hardware-Control

To trigger a driver command, use `instance.command(<HC name of the
command>)`. You can read parameters with `instance[<HC name of
parameter>]` and set parameters with `instance[<HC name of
parameter>]=value`.
