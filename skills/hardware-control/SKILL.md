---
name: hardware-control
description: Write programs and instrument drivers with the Python package hardware-control (import hardware_control as hc), i.e. PyQt6 programs for laboratory instruments with controls, live plots, alarms, scans, and saved data. Use it when a project uses hardware_control, or when the user wants to control or log power supplies, oscilloscopes, sensors, cameras, or other lab instruments with it.
---

# hardware-control

For version 5. Check it with `uv run hc-query --version`: names and types differ in version 4.
The documentation is at https://hardware-control.readthedocs.io/en/latest/, and all examples are
at https://github.com/FSIBT/hardware-control/tree/main/examples.

## Safety

These programs switch real voltages, heaters, and motors.

- Run and test with simulated instruments: `--dummy`, or `HCMainWindow(dummy=True)`. Only connect
  to real instruments, or use `hc-query set` and `hc-query call`, if the user asked for it.
- Never turn an output on at the start of a program unless the user asked for it.
- Ask for limits you don't know, and set them with `app.set_limits`. Don't guess SCPI commands:
  take them from the manual or an existing driver, and say what was not tested with the
  instrument.

## How it works

- There is one `App` with all instruments, also as `window.app`. Each instrument has its own thread. An
  instrument that is offline does not stop the program and is connected once it is back.
- Everything is addressed by two names: the instrument, and a parameter (read, set, or both) or a
  command (an action). Widgets, datasets, alarms, and hooks all use these.
- Values are numbers, `True`/`False`, text, dictionaries, or numpy arrays, never numbers as text.
- `app.get_instrument_parameter` returns the last value and does not wait. It is `None` as long as
  there is none, so always handle `None`.
- `app.set_instrument_parameter` returns at once. Use `on_result=` to get the outcome. With `--dummy`
  nothing is set.
- Your functions run in the thread of the window. Never use `time.sleep` or a long loop there: use
  `QTimer`, `app.on_change`, or `ScanWidget`.

## Before you write a driver

List the drivers and the parameters of one of them:

```console
uv run python -c "import hardware_control as hc; print(dir(hc.instruments))"
uv run python -c "import hardware_control as hc; i = hc.instruments.Keysight_36300('x', 'localhost:1'); print(*i.descriptions.items(), sep='\n'); print(list(i.commands))"
```

Controls such as `hc.gui.MultiPowerSupply` or `hc.gui.Oscilloscope` are ready-made interfaces for
all instruments of a kind. The [table of
instruments](https://hardware-control.readthedocs.io/en/latest/supported_instruments.html) shows
which one fits.

## A driver

```python
# my_driver.py
import random

import hardware_control as hc


class MySupply(hc.Instrument):
    """A power supply with SCPI commands."""

    def __init__(self, instrument_name="supply", connection_addr=""):
        super().__init__(instrument_name, connection_addr)  # "192.168.0.3:5025"
        self.manufacturer = "Example"
        self.model = "X1"
        self.add_parameter(
            "CH1_V_SET",
            read_command="VOLT?",
            set_command="VOLT {}",
            type=float,
            unit="V",
            minimum=0,
            maximum=30,
            dummy_return=0.0,
            restore=True,  # can be set again after a crash; never for outputs
        )
        self.add_parameter(
            "CH1_V_OUT",
            read_command="MEAS:VOLT?",
            type=float,
            unit="V",
            dummy_return=lambda: random.gauss(5, 0.1),
        )
        self.add_parameter(
            "CH1_ENABLE",
            read_command="OUTP?",
            set_command="OUTP {}",
            pre_hooks=[hc.hooks.format_bool],  # True -> "1"
            type=bool,
            dummy_return=False,
        )
        self.add_command("CLEAR", "*CLS")
```

- `read_command` and `set_command` can be functions instead of text.
- `dummy_return` is what the instrument replies (or a function returning it): in dummy mode the
  post hooks run on it as on a real reply, e.g. `"VAL:10.0"` for a parser that strips `VAL:`. A
  set function must not use the connection when `self._dummy` is True. In hardware-control itself,
  add the driver to `DRIVERS` in `tests/test_driver_descriptions.py`, which checks it in dummy mode.
- Use the parameter names of similar drivers, so that the same controls work.
- For another connection than a socket or VISA, override `establish_connection` (create
  `self.device`, return `True` or `False`), never `try_connect`. Send what is always needed after
  connecting in `on_connect`.
- If the instrument refuses a value, raise an exception or call `self.report_problem("why")`.

## A program

```python
# my_program.py
"""Heater control.

Usage:
  my_program.py [--dummy] [--debug] [--info] [--console]
"""

import logging
import sys

from docopt import docopt
from PyQt6.QtWidgets import QVBoxLayout, QWidget

import hardware_control as hc
from hardware_control.gui.widgets import (
    HCDoubleSpinBox,
    HCGridLayout,
    HCLabel,
    HCOnOffButton,
    PlotTool,
)
from my_driver import MySupply

arguments = docopt(__doc__)
hc.setup_logging_docopt(logging.getLogger(__name__), arguments)

app = hc.App(app_name="heater", dummy=arguments["--dummy"])
window = hc.HCMainWindow(app)

app.add_instrument(MySupply("supply", "192.168.0.3:5025"))
# one name for widgets, plots, and files
app.set_name("supply", "CH1_V_SET", "Heater voltage")
app.set_name("supply", "CH1_V_OUT", "Measured voltage")
app.set_limits("supply", "CH1_V_SET", 0, 12)

data = hc.Dataset("heater", app)
data.track_instrument("supply", "CH1_V_OUT")
data.start_updates(1)  # a new row every second, always saved to the history
data.start_autosave(filename="heater", new_file="daily")  # and to files of its own
app.add_dataset(data)

app.alarm_manager.add_alarm(
    hc.Alarm("supply", "CH1_V_OUT", "Too high", ">", threshold=12, duration=5)
)

page = QWidget()
layout = QVBoxLayout(page)
layout.addLayout(
    HCGridLayout(
        [
            HCDoubleSpinBox(app, "supply", "CH1_V_SET"),
            HCLabel(app, "supply", "CH1_V_OUT"),
            HCOnOffButton(app, "supply", "CH1_ENABLE", label="Output"),
        ]
    )
)
layout.addWidget(PlotTool(app))
window.setCentralWidget(page)
window.show()
sys.exit(app.exec())
```

Widgets know the name, unit, limits, and choices of their parameter: don't repeat them. They also
read their parameter every second, so no timer is needed for this.

## React to instruments and values

```python
def set_up():
    """Runs each time the supply comes online."""
    app.set_instrument_parameter("supply", "CH1_V_SET", 5)


def voltage_changed(voltage):
    if voltage is None:  # not known at the moment
        return
    app.update_virtual_instrument_parameter("power", "watts", voltage**2 / 50)


def report(result):
    if result.is_problem:
        print(result.text)


app.add_virtual_instrument("power", ["watts"])  # for calculated values
app.on_online("supply", set_up)
app.on_change("supply", "CH1_V_OUT", voltage_changed)
app.set_instrument_parameter("supply", "CH1_V_SET", 3, on_result=report)
app.call_instrument_command("supply", "CLEAR")
```

- `app.add_hook(instrument, parameter, when, function)` changes or rejects a value (return `None`
  to reject). `when` is `"pre_set_hooks"`, `"post_read_hooks"`, or `"pre_call_hooks"`. Only to be told about a value, use
  `on_change`.
- `ScanWidget` steps a parameter and calls your functions at each value. `hc.hooks.Ramp` changes a
  value slowly.
- Pictures and fast traces: `app.on_data`, see `examples/camera.py`.
- An instrument on another computer: `ZMQSingleInstrument` there and `app.add_remote_instrument`
  here, see `examples/remote_instrument`. Use the same `token=` on both sides unless the network is
  private.

## Read the data

```python
import hardware_control as hc

table = hc.Dataset.load(filename).to_pandas()  # also for .csv, .h5, and .parquet
```

`uv run hc-data-browser <file or directory>` plots saved files.

## Test it

1. Start the program without a display: `QT_QPA_PLATFORM=offscreen timeout 10 uv run
   my_program.py --dummy --console`. It has to run until the time is over, without errors in the
   output. With `--debug`, it also shows what is sent.
2. Take a picture of the window to check the layout: `window.grab().save("window.png")`, e.g. from
   `QTimer.singleShot(3000, ...)`.
3. A program that runs and has remote access switched on (menu "Remote Access") can be read with
   `uv run hc-query list` and `uv run hc-query get supply.CH1_V_OUT`.
4. Check how the program reacts when something goes wrong: in dummy mode, trigger faults with
   `app.simulation.trigger("supply", "offline")`, or e.g.
   `app.simulation.trigger("supply", "drift", parameter="CH1_V_OUT", rate=0.1)`;
   `app.simulation.faults()` lists all faults with their parameters. A
   `hardware_control.simulation.World` couples simulated instruments, e.g. a pressure that
   follows a heater current. Use it only in dummy mode (`if app.dummy:`). See
   https://hardware-control.readthedocs.io/en/latest/simulation.html.

## Common mistakes

- Values as text: `"5"`, or `value == "True"`. This was version 4.
- Setting values in the constructor of a window: the instrument is not online yet. Use
  `app.on_online`.
- A widget that is not in a layout or a tab: Qt deletes it.
- `dataset.define_alias` and `alias=`: use `app.set_name`.
- Several `App`s in one process: only one is possible.
