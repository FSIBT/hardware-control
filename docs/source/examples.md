Examples
========

We provide several examples applications that highlight some of the
functionality or just show the different controls that can be used for
the instrument driver we have.

If you have the same hardware you will have to update the instrument
address in the example code to run them. In case you want to run them
without any hardware connected, you should add `--dummy` to the
command line, which will start them in dummy mode.

To get logging output you can add `--console` to reroute the logging
output to the console (otherwise it goes into a file, whose path is
printed at the start). You can also change the loglevel
to `--info` or if you want a lot more output to `--debug`.

## Featured Examples

### Virtual Instrument Demo

**File:** `examples/virtual_instrument.py`

Demonstrates virtual instruments for integrating non-hardware data sources
(web APIs, calculations, user input) into the Hardware Control framework.

**Features:**
- Random number generator updating a virtual parameter every second
- User input via QLineEdit updating another virtual parameter
- HCLabels automatically displaying both parameters
- Dataset tracking and plotting values over time
- Full integration with hooks, alarms, and widgets

**Usage:**
```bash
python examples/virtual_instrument.py --dummy --console
```

**What you'll learn:**
- Creating virtual instruments with `app.add_virtual_instrument()`
- Updating parameters with `app.update_virtual_instrument_parameter()`
- How virtual instruments work seamlessly with existing widgets
- Logging virtual instrument data in datasets

### Dataset and Plotting

**File:** `examples/dataset_plotting.py`

Shows how to create datasets, track instrument parameters over time,
and display data in plots.

### Camera

**File:** `examples/camera.py`

Shows the live picture of a camera and saves one every few seconds. Use
`--camera=1` for the second camera of your computer, or the address of a network camera.
With `--dummy` the camera is simulated.

### Save Traces

**File:** `examples/save_traces.py`

A simulated oscilloscope sends 10 million points each second. All traces are saved in the
background, while the plot shows the newest one. See
[Pictures and Traces](pictures_and_traces.md).

### Alarms

**File:** `examples/alarm.py`

Demonstrates the alarm system with audio notifications when parameters
exceed thresholds.

### Hooks

**File:** `examples/hooks.py`

Shows how to use hooks to transform data, validate inputs, and trigger
custom actions based on parameter values.

### Set Up an Instrument When it Comes Online

**File:** `examples/online_hook.py`

A simulated power supply forgets its voltage when it is unplugged. The program notices
this and sends the settings again when it is back.

**Usage:**
```bash
python examples/online_hook.py
```

**What you'll learn:**
- Calling a function with `app.on_online()`, `app.on_offline()`, and `app.on_change()`
- Giving a parameter a name with `app.set_name()`
- Writing a small driver

### Status Bar

**File:** `examples/status_bar.py`

Two simulated power supplies with an alarm. The status bar shows the alarms, the
instruments, if the data is saved, and how the program is doing.

**Usage:**
```bash
python examples/status_bar.py
```

**What you'll learn:**
- Adding widgets to the status bar with `self.add_to_status_bar()`
- Making a `StatusButton` of your own
