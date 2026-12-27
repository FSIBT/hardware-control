# Widget Gallery

All widgets with a picture and the code to create them. They are in
`hardware_control.gui.widgets`, or short `hc.gui`. Click on a name for all options.

The code uses the following program. All instruments are simulated:

```python
import hardware_control as hc
from hardware_control.gui.widgets import *

window = hc.HCMainWindow(dummy=True)
app = window.app
app.add_instrument(hc.instruments.Keysight_36300("supply", "192.168.0.3:5025"))
app.add_instrument(hc.instruments.Lakeshore_224("sensor", "192.168.0.4:7777"))
app.add_instrument(hc.instruments.Keysight_4000X("scope", "192.168.0.5:5025"))
app.add_instrument(hc.instruments.Camera("camera"))
```

To see a widget, add it to a layout or a tab, as in the [tutorial](using_hardware_control.md).

## One value

These widgets show or set a single parameter. Name, unit, limits, and choices come from the
driver or from `app.set_name` and `app.set_limits`.

![Widgets for one value](images/widgets/hc_widgets.png){.hc-shot width=520px}

```python
HCLabel(app, "sensor", "CHA_READ_TEMP")  # shows a value
HCLineEdit(app, "supply", "CH1_I_SET")
HCDoubleSpinBox(app, "supply", "CH1_V_SET")
HCComboBox(app, "scope", "TRIGGER_COUPLING")
HCOnOffButton(app, "supply", "CH1_ENABLE", show_icon=True)
HCOnOffIndicator(app, "supply", "ONLINE", show_icon=True)
HCPushButton(app, "scope", "SINGLE_TRIGGER", "Trigger")  # calls a command
```

In all inputs for numbers, the left and right keys select a digit, and up and down change
it:

```{video} digits
:width: 520
```

See {doc}`gui/widgets/hc_widgets`.

## Plot

Shows a dataset over time, with the limits of alarms. See [Plots and
Alarms](plots_and_alarms.md) and {doc}`gui/widgets/plot`.

```{video} plot
```

```python
data = hc.Dataset("temperature", app)
data.track_instrument("sensor", "CHA_READ_TEMP")
data.start_updates(1)
app.add_dataset(data)

PlotTool(app)
```

## Table of the data

Shows the rows of a dataset, and saves or erases them. See {doc}`gui/widgets/data_widget`.

![Table of the data](images/widgets/data_widget.png){.hc-shot width=700px}

```python
DataWidget(app, "Data")
```

## Traces

Shows traces, for example from an oscilloscope. See {doc}`gui/widgets/trace_plotter`.

![Traces](images/widgets/trace_plotter.png){.hc-shot width=700px}

```python
TracePlotter(app, "scope", "Traces", [1, 2], ["Pickup", "Trigger"], ["V", "V"])
app.add_auto_update_instrument_parameter("scope", "CH1_WAVEFORM")
app.add_auto_update_instrument_parameter("scope", "CH2_WAVEFORM")
```

## Pictures

Shows the live picture of a camera or any other array with two dimensions. See [Pictures
and Traces](pictures_and_traces.md) and {doc}`gui/widgets/image`.

![A picture](images/widgets/image.png){.hc-shot width=500px}

```python
ImageWidget(app, "camera")
```

## Scan

Changes a parameter in steps, and calls your function at each step. See
{doc}`gui/widgets/scan_widget`.

```{video} scan
```

```python
def measure():
    print(app.get_instrument_parameter("sensor", "CHA_READ_TEMP"))


ScanWidget(
    app,
    "Scan",
    actions={"Measure": measure},
    scan_parameters={"supply": ["CH1_V_SET"]},
)
```

## Alarms

The table shows all alarms and clears them. The button does the same in the status bar, where
it needs little space. See {doc}`gui/widgets/alarm_widgets`.

![Table of the alarms](images/widgets/alarm_panel.png){.hc-shot width=700px}

```python
app.alarm_manager.add_alarm(
    hc.Alarm("sensor", "CHA_READ_TEMP", "Sample too hot", ">", 350)
)
AlarmPanel(app)
window.add_to_status_bar(AlarmButton(app))
```

In this video a sample gets too hot. Its value gets an orange border, the time is marked in
the plot, and the button in the status bar turns red:

```{video} alarm
```

## Status bar

Small buttons for the status bar. A click shows more. See {doc}`gui/widgets/status_bar`.

![Status bar](images/widgets/status_bar.png){.hc-shot width=700px}

```python
window.add_to_status_bar(StatusValue(app, "sensor", "CHA_READ_TEMP"))
window.add_to_status_bar(InstrumentsButton(app))
window.add_to_status_bar(SavingButton(app))
window.add_to_status_bar(HealthButton(app))
```

## Connections and health

`StatusTool` shows which instruments are online, and `HealthWidget` how busy the program
and each instrument are. See {doc}`gui/widgets/connection_status` and
{doc}`gui/widgets/health`.

![Connection status](images/widgets/connection_status.png){.hc-shot width=500px}

![Health](images/widgets/health.png){.hc-shot width=700px}

```python
StatusTool(app)
HealthWidget(app)
```

## Faults in dummy mode

`SimulationWidget` triggers the faults of the instruments in dummy mode, with their
parameters, shows the active faults with a button to clear each, and changes the settings
of the simulators. A click on "Dummy" in the status bar opens it as a window. See
{doc}`gui/widgets/simulation`.

![SimulationWidget](images/widgets/simulation.png){.hc-shot width=700px}

```python
SimulationWidget(app)
```

A program adds it like the Health tab, with
`if app.dummy: tabs.addTab(SimulationWidget(app), "Simulation")`.

## Your own functions

A button that calls a function, here with a countdown of 30 s that starts at a click. See
{doc}`gui/widgets/function_runner`.

![A button with a countdown](images/widgets/function_runner.png){.hc-shot width=420px}

```python
FunctionRunnerTool("Pump", "Start", measure, countdown=30)
```

## Python

A Python console in your program. See {doc}`gui/widgets/qtconsole`.

![Python console](images/widgets/qtconsole.png){.hc-shot width=600px}

```python
Qtconsole(app)
```

## Complete controls

For most instruments there is a control with all of its functions, see {doc}`gui_index`:

![Oscilloscope](images/controls/Oscilloscope.png){.hc-shot width=800px}

```python
hc.gui.Oscilloscope(app, "scope", [1, 2, 3, 4], ["V", "V", "V", "V"])
```
