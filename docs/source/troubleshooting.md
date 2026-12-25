# If Something Does Not Work

First look at the messages of the program. All examples, and programs that use
`hc.setup_logging_docopt`, have these options:

```console
$ uv run my_program.py --console          # messages in the terminal, not in a file
$ uv run my_program.py --console --debug  # everything, also what is sent to the instruments
```

Without `--console` the messages are in a file. The program prints its name at the start; on Linux
it is in `~/.local/state/hardware-control/log`.

## The program does not start

**`Could not load the Qt platform plugin "xcb"`**
: Linux only: a library is missing. On Debian, Ubuntu, and Raspberry Pi OS, run
  `sudo apt install libxcb-cursor0`.

**A module is not found**
: Start the program with `uv run my_program.py` in the folder of your project. Some parts need an
  [extra package](installation.rst), e.g. `uv add "hardware-control[camera]"`.

**An error after an update from version 4**
: See the [migration guide](migration_guide_5_0.md).

## The window opens, but something is wrong

**The widgets of an instrument are gray**
: The instrument is offline. Is the address correct, and is it switched on? Can you reach it with
  `ping`, and does another program use it? Many instruments accept only one connection. The program
  tries again by itself, so there is no need to restart it.

**A serial or USB instrument stays offline on Linux**
: You may not have the permission to use it. For serial ports, run
  `sudo usermod -aG dialout $USER`, then log out and in again. USB instruments may need a udev rule.

**A value never appears**
: The value is `None` until it was read once. The log shows if the instrument did not answer, or if
  the answer could not be converted. `App.get_instrument_parameters_and_commands` lists the names
  that a driver knows.

**A widget has a red border**
: The last value was not set. Point at the widget with the mouse to see why, for example since it is
  outside the limits. An orange border is an active alarm.

**A widget does not appear at all**
: Add it to a layout or a tab. Qt deletes a widget that is not used anywhere.

**The window freezes**
: A function of yours takes too long, for example with `time.sleep`. While it runs, nothing else
  can happen. In the Python tab, use `wait(2)`. Data that takes long to handle belongs into
  `app.on_data(..., in_thread=True)`. The [HealthWidget](widget_gallery.md) shows how busy the
  program and each instrument are.

## Instruments on another computer

**It stays offline**
: Start the remote program with an address that begins with `0.0.0.0`, and not with `127.0.0.1`,
  which only accepts connections from the same computer. The firewall of the remote computer has to
  allow the port. The name must be the same in both programs, and so must the token.

**The log says that it runs version 4.x**
: Install the same main version on all computers.

See [](remote_instruments.rst).

## hc-query and hc-mcp

**No running hardware-control Apps found**
: The program has to run on the same computer and as the same user.

**Remote access is off**
: Switch it on in the menu "Remote Access" of the program. See [](remote_access.rst).

## Data

**Where is my data?**
: Programs save all values of their datasets, also without `start_autosave()`. On Linux they are in
  `~/.local/share/hardware-control/history`. Open the folder with
  [`hc-data-browser`](data_browser.rst).

**The plot does not follow new values**
: You zoomed in. Click on "autoscale X" and "autoscale Y", or on the house in the toolbar.

## Still stuck?

Try the program with `dummy=True` or `--dummy`: if the problem is still there, it has nothing to do
with the instrument. Then open an [issue](https://github.com/FSIBT/hardware-control/issues) with the
messages from `--console --debug` and the version that this command shows:

```console
$ uv run hc-query --version
```

Remove tokens and addresses that should not be public before you post the messages.
