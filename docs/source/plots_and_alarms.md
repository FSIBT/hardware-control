# Plots and Alarms

## Plots

`PlotTool` shows a dataset over time. New rows are drawn as they arrive:

```python
import hardware_control as hc

dataset = hc.Dataset("temperatures", app)
dataset.track_instrument("oven", "HEATER")
dataset.track_instrument("oven", "PRESSURE", plot_ax=2)  # the axis on the right
dataset.start_updates(1)
app.add_dataset(dataset)

plot = hc.gui.PlotTool(app)
```

Without `plot.set_dataset("temperatures")` it shows the first dataset, and the list in the
plot has all others. Names and units are the ones from `app.set_name`.

- Zoom and move with the toolbar. This switches "autoscale" off, so that new data does not
  change what you look at. The house in the toolbar shows everything again.
- The list with the times ("since start", "1 hour", ...) selects what is shown. This
  includes data from before the program was started, see [Saving Data](saving_data.md). In
  your program, use `plot.set_time_range(3600)`, or `math.inf` for everything.
- If an instrument is offline or your program did not run, the line has a gap.

A plot stays fast with millions of rows: it draws the smallest and the largest value of
each short time, so that no spike is lost, and every single value once you zoom in. The data
is read in the background, at most 10 times per second (`max_redraws`), and only if the
plot is visible.

You can use the `fig` and `axes` of matplotlib. What you add stays there:

```python
plot.axes.set_yscale("log")
plot.axes.axhline(300, color="gray")
```

`PlotTool(app, backend="pyqtgraph")` draws faster. Use this for many lines or fast data. It
has no `fig` and `axes`; `plot.canvas.plot_item` is the `PlotItem` of pyqtgraph.

`MiniPlotTool` is a small plot without axes. To plot a file, use a `FileSource`:

```python
from hardware_control.base.plot_source import FileSource

plot = hc.gui.PlotTool(None, source=FileSource("autosave_temperatures.sqlite"))
```

## Alarms

An alarm goes off if a value is above or below a limit:

```python
app.alarm_manager.add_alarm(
    hc.Alarm("oven", "HEATER", "Oven too hot", ">", 300, duration=5, action="siren.wav")
)
```

- `duration`: the value must be too high for this many seconds.
- `action`: a sound file, or a function that gets the alarm.
- `no_data_after=60`: the alarm also goes off if there is no value for 60 s, for example
  since the instrument is offline.

The name can be left out: `hc.Alarm("oven", "HEATER", threshold=300)`.

A readback that does not follow its setpoint is an alarm with `compare_to`:

```python
hc.Alarm("psu", "CH1_V", compare_to="CH1_V_SET", threshold=0.5, duration=10)
```

This one goes off if the two differ by more than 0.5 for longer than 10 s. Choose a
duration that is longer than it takes to reach a new setpoint.

An alarm stays on until you clear it, for example in the `AlarmPanel`. It goes off again if
the condition is still met.

Plots show the limit of an alarm as a dashed line, and the times in which the condition was
met in light red. Use `show_alarms=False` for a plot without them.
