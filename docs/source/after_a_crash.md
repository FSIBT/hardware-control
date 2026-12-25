# Settings after a Crash

The program can save what was set, and set it again at the next start if it crashed. This helps most
after a power cut, when the instruments have lost their settings too. It is off by default.

![](images/restore_settings.png)

Choose the mode in the menu "Settings", "Restore settings after a crash":

- **Off**: nothing is saved. Choosing this deletes the saved settings.
- **Ask first**: a window lists the settings from before the crash, and the values that the
  instruments have now. Remove the check mark of everything that you don't want. The program goes
  on while the window is open. If you close it without a decision, the same menu shows it again.
- **Always, without asking**: for a computer that runs unattended. If the settings are older than
  24 hours, the program asks.

The choice is kept in the configuration file `<program name>.toml`, on Linux in
`~/.config/hardware-control`. You can also write it there yourself:

```toml
[restore]
mode = "always"
max_age_hours = 72
```

## What is restored

- Only values that a driver sent to its instrument without an error. A program that ends normally
  restores nothing at the next start.
- Each instrument gets its settings when it is online, after the functions of `App.on_online()`
  and the settings files. Values that it already has are not set again, and limits come first.
- Your hooks are used, so ramps and limits work as if you had entered the values.
- **Nothing is turned on.** Switches for outputs, voltages that are at the output right away (for
  example of a DAQ module), gas flows, filaments, and laser power are not restored. The window and
  the log show what they were.
- Values that were changed at the front panel are not known to the program. It would set the value
  from before again.
- In dummy mode nothing is saved or restored.

The settings are written about one second after a change, so the last second can be missing. The
files of the last five starts stay in the same directory, on Linux
`~/.local/state/hardware-control/settings/<program name>`. If two programs with the same name run at
the same time, only the first one saves its settings.

## Your own drivers

Mark the parameters that can be restored:

```python
self.add_parameter(
    "CH1_V_SET",
    read_command="VOLT?",
    set_command="VOLT {}",
    type=float,
    unit="V",
    restore=True,
)
```

Don't mark anything that turns something on or starts something. Parameters with a name such as
`CH1_ENABLE` or `RF_ON` are never restored, also if they are marked.
