# Add a New Command to Existing Backends

Almost all instruments have commands that are not currently implemented in our instruments
drivers. If you want to add a command to an instrument that is not yet implemented,
this guide will show you how.

## 1. Identify Instrument Syntax

In Hardware Control we distinguid between two different ways of
communicating with an instrument: _commands_ and _parameters_. A
_command_ tells the instrument to perform some action but does not
produce a value to read back. An example of a command would be
triggering an oscilloscope.  A _parameter_ is something that can be read
or written to, such as the output voltage of a power supply. For both,
sending commands and reading or writing parameters, you need to
determine the correct syntax for communicating with the instrument
from the instrument's manual. In most cases, these are just ASCII
strings, often in the form of SCPI instructions.

A command can have arguments. They are checked against their type, and their limits
if there are some, before they are sent:

```python
from hardware_control.base.parameter import Parameter

self.add_command("TRIGGER", "*TRG")
self.add_command(
    "MOVE",
    "MOVE {},{}",
    arguments={"axis": int, "distance": Parameter(float, "mm", 0, 25)},
)
```

In an app, call this with
`app.call_instrument_command("motor", "MOVE", args=(1, 2.5))`. If you use a function
instead of the text, it gets the arguments in the same order.

If your driver notices that something did not work, for example since the instrument
reports an error, call `self.report_problem("the reason")` or raise an exception. The
app then gets "failed" as the result, see `hardware_control.base.result`.

## 2. Linking to an Existing GUI Widget

Once you have added your command or parameter to the instrument driver, you need to
link it to a control or readout in the GUI widget. The `add_parameter` or `add_command`
functions used in your instrument driver require a name. That name is what the
GUI widgets will use to determine which values to set or read back when they interact
with the driver. If you want to connect your new backend instruction to an existing
GUI widget, you need to ensure that the name of your command/parameter matches that
referenced by the GUI. Note that a command/parameter names cannot be repeated
within the same instrument.

If the command you are adding to your instrument is not yet implemented in a
corresponding GUI, you will need to add a widget to the frontend GUI that allows
you to interface with your new command/parameter. For guidance on this, view the
instructions on how to create a new user interface.

## 3. Hooks

You can add pre-hooks or post-hooks to operate on values passed from the GUI to
the backend or from the backend to the GUI, respectively. This is often useful if
the values shown on the GUI need to be scaled or otherwise translated in order to
communicate with the instrument. For example, if a power supply was interfaced
using a control voltage that was scaled by a factor of 10 from the actual output
voltage, you could display the output voltage on the widget, then use a pre and
post hook to translate the display voltage to the scaled control voltage.

Hooks can also be used for validation, such as checking that a value is within a
specified range. If a hook returns `None`, the parameter value will not be set/returned,
or the command will not be sent.

If you only want to know about a new value and not change it, use `app.on_change` instead,
see below.

## 4. Reacting to an Instrument and its Values

Call a function each time an instrument comes online, for example to set it up:

```python
def set_up():
    app.set_instrument_parameter("ps1", "CH1_V_SET", 5)
    app.set_instrument_parameter("ps1", "CH1_I_SET", 0.1)


app.on_online("ps1", set_up)
app.on_offline("ps1", lambda: print("lost the connection"))
```

This also happens when the instrument was only offline for a moment. If you use
`app.add_load_settings_hook` too, the settings in the file are sent after your
function, and what turns an output on comes last.

Call a function each time a value changes:

```python
def pressure_changed(p):
    start_button.setEnabled(p is not None and p < 1e-5)


app.on_change("gauge", "PRESSURE", pressure_changed)
```

- The functions run in the main thread of the program, so they must not take long. Never
  use `time.sleep()` in them.
- An error in a function is logged and does not stop the others.
- `on_change` calls the function with `None` if there was a value, but the instrument now
  sends something that is not one, e.g. an error message instead of a number.
- `on_change` also reads the parameter every second. Use `auto_update=False` if you don't
  want this.

## 5. Names and Limits

Give a parameter a name for people, for example since the driver only knows the channel.
Plots, tables, files, and widgets without their own label use it:

```python
app.set_name("ps1", "CH1_V_OUT", "Heater voltage")
```

Limit what can be set, for example if your heater needs less than the power supply can
deliver:

```python
app.set_limits("ps1", "CH1_V_SET", minimum=0, maximum=12)
```

A value outside the limits is rejected with an error in the log.

## 6. Commands in the Driver After Connecting

If you're writing a custom instrument driver and need to send commands immediately
after connection, it's better to override the `on_connect()` method in your driver
class:

```python
class MyInstrument(Instrument):
    def on_connect(self):
        """Called automatically after connection is established."""
        # Send initialization commands here
        self.device.clear_buffer()
        self.device.set_mode("safe")
```

See the [Adding Instruments](adding_instruments.md) guide for more details on
the `on_connect()` method.

**Complete Example**

`examples/online_hook.py` has a simulated power supply that you can unplug.
