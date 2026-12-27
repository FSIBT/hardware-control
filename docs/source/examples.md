# Examples

The examples are in the folder
[examples](https://github.com/FSIBT/hardware-control/tree/main/examples). All of them run
without any hardware:

```bash
git clone https://github.com/FSIBT/hardware-control.git
cd hardware-control
uv run --extra camera examples/small_lab.py --dummy
```

With `--dummy` the instruments are simulated. To use your own instrument, leave it out and
change the address in the example. The demos for single instruments also take the address as
`--conn_addr=192.168.0.2`.

Log messages go into a file, its path is printed at the start. `--console` shows them in the
terminal instead, and `--info` or `--debug` show more of them.

## Start here

### A first program

`first_program.py`: a power supply and a temperature monitor with a plot, in 35 lines. The
[tutorial](using_hardware_control.md) explains such a program step by step.

![first_program.py](images/examples/first_program.webp){.hc-shot width=600px}

### A complete program

`small_lab.py`: a sample is heated in a vacuum chamber. It has controls, plots, a camera, an
alarm, a scan, saved data, and a Python tab. The instruments are always simulated.

```{video} plot
```

## Data and plots

### Dataset and plot

`dataset_plotting.py`: tracks values over time, and shows them in a plot and a table. See
[Saving Data](saving_data.md).

![dataset_plotting.py](images/examples/dataset_plotting.webp){.hc-shot width=600px}

### Scan

`scan_widget.py`: changes the current of a power supply in steps, and calls a function at
each step.

![scan_widget.py](images/examples/scan_widget.webp){.hc-shot width=800px}

### Save traces

`save_traces.py`: a simulated oscilloscope sends 10 million points each second. All traces
are saved in the background, while the plot shows the newest one. See [Pictures and
Traces](pictures_and_traces.md).

![save_traces.py](images/examples/save_traces.webp){.hc-shot width=600px}

### Camera

`camera.py`: shows the live picture of a camera, and saves one every few seconds. Use
`--camera=1` for the second camera of your computer, or the address of a network camera.

```{video} camera
:width: 600
```

## React to values

### Alarms

`alarm.py`: two alarms that play a sound if a flow is too high. See [Plots and
Alarms](plots_and_alarms.md).

![alarm.py](images/examples/alarm.webp){.hc-shot width=700px}

### Hooks

`hooks.py`: hooks change or check a value on its way from or to the instrument.

![hooks.py](images/examples/hooks.webp){.hc-shot width=400px}

### When an instrument comes online

`online_hook.py`: a simulated power supply forgets its voltage when it is unplugged. The
program notices this and sends the settings again when it is back. It also shows how to
write a small driver.

![online_hook.py](images/examples/online_hook.webp){.hc-shot width=500px}

## More for your window

### Status bar

`status_bar.py`: the status bar shows the alarms, the instruments, if the data is saved, and
how the program is doing. One of the buttons is made in the example.

![status_bar.py](images/examples/status_bar.webp){.hc-shot width=700px}

### Python tab

`interactive_python.py`: use Python while the program runs.

![interactive_python.py](images/examples/interactive_python.webp){.hc-shot width=600px}

### Values that don't come from an instrument

`virtual_instrument.py`: a random number and an input of the user are used like the values of
an instrument, for example from a web page or a calculation. See [Virtual
Instruments](virtual_instruments.md).

![virtual_instrument.py](images/examples/virtual_instrument.webp){.hc-shot width=600px}

## Several programs

### An instrument on another computer

`remote_instrument/`: `client.py` runs where the instrument is connected, and `main_app.py`
uses it as if it were a local one. See [Instruments on Another
Computer](remote_instruments.rst).

### Web monitor

`web_monitor_demo.py` sends values to a server and reads them back.
`web_client_standalone.py` does the same without Hardware Control, e.g. for a small
computer. Both need a server, see [Web Monitor](web_monitor.rst).

## Dummy mode

### Faults and a world

`dummy_lab.py`: real drivers in dummy mode: a high voltage supply, a getter heater, an ADAM
6024 that reads a vacuum gauge and a detector, and a Picoscope. A world couples them: the
pressure follows the heater current, the detector rate the voltage and the pressure, and
breakdowns happen more often at high voltage. In the Simulation tab you trigger a vacuum
leak, an over current, or a breakdown, and see how the program reacts. It runs only with
`--dummy`.

![dummy_lab.py](images/examples/dummy_lab.webp){.hc-shot width=700px}

## Controls for single instruments

These are in the folder `Single_Instrument_Demos`. Each one shows the control for one
instrument.

::::{grid} 1 2 2 3
:gutter: 3

:::{grid-item-card} Keysight E36300 power supply
:img-bottom: images/examples/KeysightPowerSupply_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/KeysightPowerSupply_demo.py

`KeysightPowerSupply_demo.py`
:::

:::{grid-item-card} Rigol DP832 power supply
:img-bottom: images/examples/RigolPowerSupply_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/RigolPowerSupply_demo.py

`RigolPowerSupply_demo.py`
:::

:::{grid-item-card} TDK-Lambda GenH power supply
:img-bottom: images/examples/TDKLGenH_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/TDKLGenH_demo.py

`TDKLGenH_demo.py`
:::

:::{grid-item-card} CAEN R14xxET high voltage
:img-bottom: images/examples/Caen14xxET_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/Caen14xxET_demo.py

`Caen14xxET_demo.py`
:::

:::{grid-item-card} Keysight 4000X oscilloscope
:img-bottom: images/examples/Oscilloscope_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/Oscilloscope_demo.py

`Oscilloscope_demo.py`
:::

:::{grid-item-card} Rigol DS1000Z oscilloscope
:img-bottom: images/examples/Oscilloscope_demo_Rigol.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/Oscilloscope_demo_Rigol.py

`Oscilloscope_demo_Rigol.py`
:::

:::{grid-item-card} PicoScope
:img-bottom: images/examples/Picoscope_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/Picoscope_demo.py

`Picoscope_demo.py`
:::

:::{grid-item-card} Keysight 33500B function generator
:img-bottom: images/examples/FunctionGenerator_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/FunctionGenerator_demo.py

`FunctionGenerator_demo.py`
:::

:::{grid-item-card} Siglent SDG function generator
:img-bottom: images/examples/FunctionGenerator_demo_Siglent.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/FunctionGenerator_demo_Siglent.py

`FunctionGenerator_demo_Siglent.py`
:::

:::{grid-item-card} SRS DG535 delay generator
:img-bottom: images/examples/DelayGenerator_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/DelayGenerator_demo.py

`DelayGenerator_demo.py`
:::

:::{grid-item-card} Trinity Power TPI microwave generator
:img-bottom: images/examples/MicrowaveController_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/MicrowaveController_demo.py

`MicrowaveController_demo.py`
:::

:::{grid-item-card} Lake Shore 224 temperature monitor
:img-bottom: images/examples/TempMonitor_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/TempMonitor_demo.py

`TempMonitor_demo.py`
:::

:::{grid-item-card} Alicat flow controller
:img-bottom: images/examples/FlowController_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/FlowController_demo.py

`FlowController_demo.py`
:::

:::{grid-item-card} SRS CIS gas analyzer
:img-bottom: images/examples/RGA_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/RGA_demo.py

`RGA_demo.py`
:::

:::{grid-item-card} NI 9000 inputs and outputs
:img-bottom: images/examples/IOModule_demo.webp
:link: https://github.com/FSIBT/hardware-control/blob/main/examples/Single_Instrument_Demos/IOModule_demo.py

`IOModule_demo.py`
:::

::::
