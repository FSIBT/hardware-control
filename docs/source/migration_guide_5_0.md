# Migration Guide to Version 5.0.0

This guide lists what you may have to change in your program when you go from
version 4.2 to 5.0. The [changelog](CHANGELOG.md) has all changes.

Read the first three parts before you start an old program with version 5: here, a program can
run without an error and still do something else than before.

## First: programs with a Keysight E36300 power supply

The control `KeysightPowerSupply` no longer changes settings when your program starts.
Before, it set the mode, voltages, currents, and the overvoltage protection. **Without
the following code your program no longer sets them**, and the supply keeps what it has:

```python
def setup_supply():
    app.call_instrument_command("supply", "ALLOW_NEG_OUTPUT")
    app.set_instrument_parameter("supply", "CH2_V_PROT", 6)
    app.set_instrument_parameter("supply", "CH3_V_PROT", -6)
    app.set_instrument_parameter("supply", "CH1_V_SET", 5)
    app.set_instrument_parameter("supply", "CH2_V_SET", 5)
    app.set_instrument_parameter("supply", "CH2_I_SET", 0.5)
    app.set_instrument_parameter("supply", "CH3_V_SET", -5)
    app.set_instrument_parameter("supply", "CH3_I_SET", 0.5)

app.on_online("supply", setup_supply)
```

- These are the values from before. Change them to what your setup needs.
- `ALLOW_NEG_OUTPUT` also selects the mode in which one button switches all channels.
  Without it, the single button of the control may only switch channel 1. The program
  logs an error in this case.
- The overvoltage protection now takes effect. The command had a typing error before, so
  the limits were probably ignored. An output that is above its limit switches off, so check
  the limits before you connect to a supply that is in use.
- `CH<X>_I_PROT` is now on or off (`True` or `False`). The current at which it switches
  off is `CH<X>_I_SET`.

## Second: update all computers together

Programs with version 4 and 5 cannot talk to each other. If you use remote
instruments, update all computers at the same time. A program that is still on
version 4 is reported in the log.

## Third: hooks that compare with text

- Hooks get numbers, `True` and `False`, and no longer text. This also applies
  to `ONLINE`: change `if value == "True"` to `if value`.
- The program logs a warning at the start for a hook that still compares with the
  text "True" or "False".
- `make_negative` and `scaling_converter` return a float, `format_int` an int.
  Before, the result was text.
- `format_bool` accepts `True`, `1`, "True", "ON" and the same for off, and
  raises an error for anything else. Before, everything except the text "True"
  switched off.
- To react to a value without changing it, the new `app.on_change` is easier: it is only
  called for a new value, and you don't have to return anything. `app.on_online` replaces a
  hook for `ONLINE`.

## Remote instruments

Your calls of `ZMQSingleInstrument` and `add_remote_instrument` still work.

- The App and the remote program now use only one connection, which the App opens. If you
  use a firewall, only the port of the remote program has to be open. The App no longer
  needs an open port.
- If others can reach the remote computer, set a token, see "Instruments on Another Computer" in the How To section.
- The remote program connects to its instrument when it starts, and no longer waits
  for the App.

## Datasets and files

- The time is now a number: replace `float(dataset.data["time:time"][-1])` by
  `dataset.last("time:time")`.
- `dataset.data` has only the latest 100,000 rows. Use `dataset.read(start, end).data` or
  `dataset.to_pandas(start=..., end=...)` for older ones, or set `dataset.max_rows`.
- `start_autosave()` writes an SQLite file now, not JSON. To keep JSON, use
  `start_autosave(file_format="JSON")`. The rows are added to an existing file; a file
  from version 4 is not changed, and the new rows go to a file with `-2` in its name.
- If you read the files in your own programs, use `hc.Dataset.load(filename)`. It also
  reads the JSON, pickle, and npy files from version 4. If you read them directly, note that
  there is a new key `_info`, and that arrays in JSON files are dictionaries.
- The format TXT is now CSV. Read it with `pandas.read_csv(filename, comment="#")`.
- A format of your own (`add_save_format`) gets the dataset as before. Use `dataset.read()`
  in it instead of `dataset.data` to save also the older rows.

See [Saving Data](saving_data.md) for all formats and settings.

## Plots and alarms

- If you zoom in a plot, it stays like this until you click on the house in the toolbar or
  on "autoscale".
- `plot.axes` is no longer cleared for each update: add lines or change the scale only once,
  and not in each update.
- A class of your own based on `PlotTool` that changes the plot in `update()` has to do this
  in `draw()`.
- Plots show the time of the time zone of the computer, and no longer always the one of
  California. Use `PlotTool(app, time_zone="America/Los_Angeles")` for the old behavior.
- An alarm with an unknown comparator, or without a threshold, raises an error now.

See [Plots and Alarms](plots_and_alarms.md) for what is new.

## Widgets

- `HCLabel` and the spin boxes show the unit of the parameter by themselves. If your label
  has it already, e.g. "Voltage [V]" or "Voltage (V)", it is not added. Use `unit=""` for no
  unit.
- `HCLabel` only uses prefixes such as "mV" for units where this makes sense, so 0.5 °C is no
  longer "500 m°C". Use `use_prefix=True` for the old behaviour.
- The spin boxes use the limits of the parameter, unless you set a range.
- Widgets are disabled while their instrument is offline. `setEnabled()` still works, and
  applies when the instrument is online.
- If you have your own class with `value_change()`, use `self.send_value(value)` to set the
  parameter. The widget then shows if this did not work.

## Your own drivers

Tell `add_parameter` the type of each parameter, and if you like also its unit
and what can be set:

```python
self.add_parameter(
    "CH1_V_SET",
    read_command="VOLT? (@1)",
    set_command="VOLT {},(@1)",
    type=float,
    unit="V",
    minimum=0,
    maximum=60,
)
```

- The post hooks run first, then the value is converted. If this fails, the
  error is logged once and the value is `None` until there is a correct one. Widgets
  then show "unknown", datasets have no value, and functions of `app.on_change` get `None`.
- A value to set is converted and checked first, then the pre hooks run. With
  `type=bool` a pre hook gets `True` and not the text `"True"`. Hooks such as
  `lambda value: "ON" if value == "True" else "OFF"` have to be changed to
  `lambda value: "ON" if value else "OFF"`.
- Without a type nothing is converted or checked. A function that sets a value
  then gets what the program or the widget has sent, e.g. `5.0`, and no longer
  always text.
- To return an array, use `type=numpy.ndarray` and not text in the JSON format.

## Names

A name for a parameter is now defined once for the whole program, and not in every
dataset. `Dataset.define_alias` and the argument `alias` raise an error:

```python
# before
dataset.track_instrument("psu", "CH1_V_OUT", alias="Heater voltage")

# now
app.set_name("psu", "CH1_V_OUT", "Heater voltage")
dataset.track_instrument("psu", "CH1_V_OUT")
```

A widget with `label=None` now shows this name. Use `label=""` for no label.

## Values of the drivers

All drivers now return numbers, `True` and `False`, and not text:

```python
if app.get_instrument_parameter("psu", "CH1_V_OUT") > 5:  # no float() needed
```

The value is `None` as long as nothing was read. Arrays are read-only; use
`value.copy()` if you want to change one.

You can still set a parameter with text. These have changed in another way:

- SRS DG535: set `CH<X>_DELAY` to a number and `CH<X>_RELATIVE_TO` to the name of
  a channel, not to a text such as "1,1e-6".
- `CH<X>_STATUS` of CAEN and Spellman contains `True` and `False`.
- Rigol DS1000Z: use "BOTH" and not "RFALI" for `TRIGGER_EDGE`.
- A value outside the limits is rejected. Some drivers used the nearest limit
  before, e.g. the Adam 6024 set 10 V if 12 V was asked for.

## Results

The App now knows if a value was set. This is optional, existing calls work as
before:

```python
def show(result):
    if not result.done:
        print(result.status, result.message)  # e.g. "rejected", "11 is above ..."


app.set_instrument_parameter("psu", "CH1_V_SET", 11, on_result=show)
```

`hc-query` and `hc-mcp` wait for this result, so `success` now means that the driver
sent the value to the instrument without an error.
