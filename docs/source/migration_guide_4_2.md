# Migration Guide to Version 4.2.0

This guide lists what you may have to change in your program when you go from
version 4.1 to 4.2. The [changelog](CHANGELOG.md) has all changes.

Many drivers were corrected with the help of their manuals and simulated
instruments, but not with the real hardware. Please check the settings and
readings of your instruments after the upgrade, before you rely on them.

## Installation

- Python 3.12 or newer is needed.
- `scipy` is no longer installed with hardware-control. If your program imports
  it, install it yourself.
- To build the documentation, use `uv sync --group docs`. The extra
  `hardware-control[docs]` is gone.

## Remote access is off

`hc-query`, `hc-mcp` and other clients get an error until you allow access,
also if they only read. Use the new menu *Remote Access* of `HCMainWindow`, or
your program:

```python
app.set_remote_access("read-only")  # or "full"
```

`persist=True` keeps this after a restart. See {doc}`remote_access`
for time limits and tokens.

## Log files

The log file is no longer `hardware-control.log` in the current directory. It is
now `<program name>.log` in the log directory of the user, for example
`~/.local/state/hardware-control/log` on Linux. The program prints the full path
when it starts. The files have a maximum size of 500 MB in total.

To choose the directory, create `<program name>.toml` in the configuration
directory of the user, on Linux `~/.config/hardware-control`:

```toml
[logging]
directory = "/data/logs"
max_total_mb = 500
```

To get the old location, set the environment variable
`HARDWARE_CONTROL_LOGFILE=hardware-control.log`.

## Limits of power supplies

- A voltage or current above a limit is now **rejected**. Nothing is sent to the
  instrument and the log has an error. Before, some drivers ignored the limit or
  used the nearest allowed value. This affects `Rigol_DP832`, `Keysight_36300`,
  `Caen_RSeries` and `Spellman_SL`.
- `Caen_RSeries`: `CH<X>_I_MAX` is now a limit for `CH<X>_I_SET`. Before, it
  changed the set current. Use `CH<X>_I_SET` to set the current.
- The limits are kept in the program. Set them again after each start.

## Widgets

- `HCSpinBox`, `HCDoubleSpinBox`, `HCDoubleSpinComboBox` and `HCComboBox` only
  send a value that the user changed. If your program calls `setValue` or
  `setCurrentText` to change an instrument, use the App instead:

  ```python
  # before
  spin_box.setValue(5)
  # now
  app.set_instrument_parameter("psu", "CH1_V_SET", 5)
  ```

- The default range of the spin boxes is now +/- 1e9 instead of 0 to 99. Call
  `spin_box.setRange(minimum, maximum)` if, e.g., a negative value must not be
  entered.
- A value typed into an `HCSpinBox` is sent on Enter or when it loses the focus,
  not for every key.
- In number inputs, the left and right keys select a digit, and the up and down
  keys change the value in steps of this digit. This also works in
  `HCLineEdit`.
- `ScanProcessControlWidget` was removed from `gui.controls.RGA`. Use
  `ScanWidget`.

## Names of Qt enums

`import hardware_control` no longer adds the short names of PyQt5 to PyQt6. If
you get an `AttributeError`, use the full name:

```python
Qt.AlignRight  # before
Qt.AlignmentFlag.AlignRight  # now
```

As a quick fix, add this to the start of your program:

```python
import qtpy.QtCore, qtpy.QtGui, qtpy.QtWidgets
```

## Parameters of instruments

| Driver | Change |
|---|---|
| `Keithley_2400`, `Keithley_2001`, `HP_33401A` | `FETCH` and `DATA` are parameters to read, not commands |
| `HP_33401A` | `CONF_RES` and `CONF_4RES` return the present configuration |
| `Keysight_33500B` | `CH<X>_FREQUENCY` is read in MHz, like the set value |
| `Lakeshore_224`, `Lakeshore_372` | `CH<X>_ON-OFF` is "True" or "False"; `CH<X>_READ_TEMP` can only be read |
| `SRS_DG645` | `TRIGGER_SOURCE` takes names such as "INTERNAL"; `CH<X>_OUTPUT_MODE` was removed |
| `Ni_9000` | `CH<X>_TERMINAL_CONFIG` is now used, and is "DEFAULT" if you don't set it |
| `GP_356` | its readings can no longer be set |

Commands and settings that failed before can now act on the instrument, for
example the outputs of `Ni_9000`, the settings of `VQM835`, and the curves of the
Lakeshore monitors. Check what your program sends to them.

## Offline instruments

- `ONLINE` is `"False"` from the start, not `None`.
- `Dataset` records `None` for an instrument that is offline, instead of
  repeating its last value.
- `add_remote_instrument` no longer waits until the remote program runs. The
  instrument is offline until then, and is used as soon as it is available.
  Functions that need the names of its parameters can wait for them with
  `app.when_parameters_known(name, function)`.

- Update hardware-control on both computers, since the messages between the App
  and the remote program changed. Only one App can use a remote instrument: if a
  second one connects, the instrument goes offline in the first one.

## New features

- {doc}`web_monitor`: the state, plots and alarms of your experiments
  in a browser.
- `HealthWidget` shows if an instrument is slow or does not respond:
  `tabs.addTab(hc.gui.HealthWidget(app), "Health")`.
- `Alarm(..., no_data_after=30)` also warns if there are no new values.
- The settings saved with *Save Instrument States* can be loaded again with
  `add_load_settings_hook`. This happens every time the instrument comes
  online. If an output was on when you saved, it is turned on again then, after
  all other settings; remove e.g. `CH1_ENABLE` from the file to avoid this.
