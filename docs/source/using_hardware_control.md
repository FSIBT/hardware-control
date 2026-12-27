# Write a Control Program

In this tutorial you write a program that heats a sample: it sets a voltage, shows and
saves a temperature, and warns you if the sample gets too hot. You don't need any hardware,
since all instruments can be simulated.

Install Hardware Control first, see [Installation](installation.rst). Then put the code of
each step below the code of the step before into a file `heater.py`. The code of all steps
together is the complete program.

## 1. A window

```python
from PyQt6.QtWidgets import QTabWidget, QVBoxLayout, QWidget

import hardware_control as hc
from hardware_control.gui import widgets

window = hc.HCMainWindow(dummy=True)
window.setWindowTitle("Heater")
app = window.app
```

`HCMainWindow` is a normal Qt window with a menu and a status bar. The `app` is the center
of your program: it knows all instruments and their latest values.

`dummy=True` simulates all instruments. Remove it once you want to use the real ones. See
[Simulation and dummy mode](simulation.md) for how to test what your program does when an
instrument fails.

## 2. The instruments

```python
app.add_instrument(hc.instruments.Keysight_36300("supply", "192.168.0.3:5025"))
app.add_instrument(hc.instruments.Lakeshore_224("sensor", "192.168.0.4:7777"))

app.set_name("supply", "CH1_V_SET", "Heater voltage")
app.set_name("supply", "CH1_V_OUT", "Heater readback")
app.set_name("sensor", "CHA_READ_TEMP", "Sample")
app.set_limits("supply", "CH1_V_SET", 0, 12)
```

Each instrument gets a name of your choice, here "supply" and "sensor", and an address. See
[Supported Instruments](supported_instruments.rst) for all drivers. Click on a driver to
see its parameters, such as `CH1_V_SET`.

`set_name` gives a parameter a better name. You will see it everywhere: next to
the widgets, in plots, and in files. `set_limits` rejects a voltage above 12 V, no matter
where it comes from.

An instrument that is switched off is no problem. The program uses it as soon as it is
available.

## 3. What to do when an instrument comes online

```python
def set_up_supply():
    app.set_instrument_parameter("supply", "CH1_I_SET", 1)
    app.set_instrument_parameter("supply", "CH1_V_SET", 5)


app.on_online("supply", set_up_supply)
```

The function is called at the start, and again if the supply was switched off and on.

## 4. Save the data

```python
data = hc.Dataset("temperature", app)
data.track_instrument("sensor", "CHA_READ_TEMP")
data.track_instrument("supply", "CH1_V_OUT", plot_ax=2)
data.start_updates(1)
app.add_dataset(data)
```

This stores a row every second. The data is saved on disk all the time, and is still there
after a restart. To also get a file of your own, e.g. a new one every day, see
[Saving Data](saving_data.md).

## 5. The widgets

```python
page = QWidget()
layout = QVBoxLayout(page)
layout.addLayout(
    widgets.HCGridLayout(
        [
            widgets.HCDoubleSpinBox(app, "supply", "CH1_V_SET"),
            widgets.HCLabel(app, "supply", "CH1_V_OUT"),
            widgets.HCLabel(app, "sensor", "CHA_READ_TEMP"),
        ]
    )
)
layout.addWidget(widgets.PlotTool(app))
```

A widget only needs the app, the instrument, and the parameter. It shows new values by
itself, and sends a value that you change to the instrument. The [widget
gallery](widget_gallery.md) shows all of them.

For most instruments there is also a complete control with everything it can do:

```python
tabs = QTabWidget()
tabs.addTab(page, "Heater")
tabs.addTab(hc.gui.KeysightPowerSupply(app, "supply", [1, 2], ["red", "blue"]), "Supply")
```

## 6. An alarm

```python
app.alarm_manager.add_alarm(
    hc.Alarm("sensor", "CHA_READ_TEMP", "Sample too hot", ">", 350)
)
window.add_to_status_bar(widgets.AlarmButton(app))
```

The button in the status bar turns red if the sample is above 350 K. An alarm can also play
a sound or call a function, for example one that turns off the heater. See [Plots and
Alarms](plots_and_alarms.md).

## 7. A Python tab

```python
tabs.addTab(widgets.Qtconsole(app), "Python")
```

In this tab you can use Python while the program runs, e.g. `supply.CH1_V_SET = 6`, or a
loop that changes the voltage and waits.

## 8. Start the program

```python
window.setCentralWidget(tabs)
window.show()
app.exec()
```

Run it with `uv run heater.py`:

:::{image} images/examples/tutorial.webp
:class: hc-shot
:width: 800px
:alt: The program with the voltage, the temperature, and a plot
:::

## Where to go from here

- The [examples](examples.md), above all `small_lab.py`, a complete program with a camera
  and a scan
- Use the values of your program [from another program or an AI
  assistant](remote_access.rst), or watch them [in a browser](web_monitor.rst)
- [Continue after a crash](after_a_crash.md) with the same settings
- [Add an instrument](adding_instruments.md) for which there is no driver yet
