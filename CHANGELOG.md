# Changelog
All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).


## [Unreleased]

## [5.2.0] 2026-12-28

### Added
- A plot with `backend="pyqtgraph"` has a toolbar like the one of matplotlib: Home, Pan,
  Zoom, and Save (png, svg, or csv)
- Errors are also shown on the console when the log goes into a file, e.g. a channel of
  an instrument that does not exist. The same error is shown at most once every 10
  minutes and without its traceback; the file still has everything

### Changed
- `MultiPowerSupply` shows each channel in a compact box with its name as title: an
  On/Off button, below it the power and the statuses that are on, and the rows set, out,
  and max. A green arrow shows ramping, a reading at its max is red, and a setting above
  its max is red and is not sent. Channels whose name is `None` or empty are not shown
- The `MicrowaveController` shows the online state as a green "online" or a red
  "offline", and the power and frequency that the instrument reads back. The power uses
  the names of the levels and is 0 W while the output is off

### Fixed
- An `HCLabel` keeps its width when a number gets another digit, so widgets next to it,
  e.g. in a status bar, do not move. It keeps room for `min_width` digits, or for the
  widest text it showed, and shows the value at the right
- A `TracePlotter` does not show its plot as a window of its own, which flashed at startup
- On macOS a program with a Python tab (`Qtconsole`) sometimes could not be activated at
  startup: its window took no clicks and could not be closed. The tab now connects to its
  kernel once the program is active
- Pan and zoom of a plot with `backend="pyqtgraph"` move the right axis too
- An instrument cannot have an empty name, a `:` in its name, or the name `time`, which
  datasets cannot use: the App logs an error and does not add it
- An `HCOnOffButton` keeps its width when it turns on or off
- The TPI keeps what was set in dummy mode, so its output can be turned on there

## [5.1.0] 2026-12-27

### Added
- Blocks make a value in dummy mode follow a value that was set, e.g.
  `dummy_return=Ramp(follow="CH0_V_SET", rate=13) + Noise(0.1)`. They are in
  `hardware_control.simulation` (`Ramp`, `Lag`, `Noise`), compute a number in the units of
  the instrument, and `dummy_reply` (a format string or a function) turns it into the reply
  that the post hooks parse
- A `Simulator` makes a driver behave like the instrument in dummy mode. Its methods answer
  parameters with `@simulates("CH{channel}_V_OUT")`, take values that were set with
  `@simulates_set`, and see commands with `@simulates_call`. `Instrument.simulator` names
  it, and it can offer faults and settings; a setting must be of the kind of its default,
  and `check_settings` can check more
- Every instrument offers faults in dummy mode: offline, not responding, a frozen reading,
  an offset, a drift, and a refused value
- `app.simulation` triggers, lists and clears faults, shows the state of a simulator,
  changes its settings, and replaces it. It works only in dummy mode
- The CAEN R series has a simulator: the outputs ramp, the set current into a load limits
  them, and a channel trips after a time at the limit. Faults: over current, a slow ramp,
  and kill
- In dummy mode the Python tab has `sim`: `sim["caen"].over_current(channel=0)` triggers a
  fault, with tab completion, `sim` lists the active faults, and `sim.clear()` clears them
- `hc.gui.SimulationWidget(app)`, the fault tab: it triggers the faults of the instruments
  with their parameters, lists and clears the active faults, and changes the settings of
  the simulators. Add it with `if app.dummy: tabs.addTab(hc.gui.SimulationWidget(app),
  "Simulation")`
- In dummy mode the status bar shows "Dummy" with the number of active faults; a click
  opens `SimulationWidget` as a window
- In dummy mode, with full remote access, hc-query has `faults`, `trigger`, `clear` and
  `simulation`, and hc-mcp the tools `list_faults`, `trigger_fault`, `clear_faults`,
  `get_simulation` and `set_simulation`; `HardwareControlClient` has a method for each.
  `access_info` (the hc-mcp tool `get_access_status`) and `app_info` (`hc-query info`)
  say whether the App runs in dummy mode
- `ZMQSingleInstrument(..., dummy=True)` runs a remote instrument in dummy mode, with its
  simulator. The remote program and the App tell each other their mode, and an App only
  uses a remote instrument of its own mode. Otherwise the instrument stays offline, with an
  error in the log and the state "dummy mode differs" in the Health tab. A remote program
  of version 5.0 counts as not in dummy mode, and an App in dummy mode never takes it from
  another App. `app.simulation` (and so the fault tab, hc-query and hc-mcp) reaches the
  faults, settings and state of remote instruments in dummy mode; `use()` does not work
  for them
- `hc.simulation.World` couples the instruments of an App in dummy mode: `follow` (e.g.
  through `Ramp(1000)` or `Lag(30)`), `compute` from several values, `events` that trigger a
  fault at random times with a rate that may depend on values, and faults of its own,
  which are those of the instrument "world". Set it with `app.simulation.world = world`;
  the App computes it every 0.1 s and sends the values to the instruments, also to those
  in other programs, where they go through `dummy_reply`, the post hooks and the faults.
  An instrument cannot be called "world": the App refuses it with an error in the log
- The ADAM 6024 has a simulator: inputs read back the outputs they are connected to
  (setting `connections`), through a lag, and the others read a level, with noise
- The Picoscope has a simulator: the traces cover the timebase that was set, with noise,
  and the fault `breakdown` puts one breakdown into the next trace of a channel
- The example `dummy_lab.py`: real drivers in dummy mode, coupled by a world, with the fault
  tab
- Docs: a page "Simulation and dummy mode" about faults, worlds, and tests, the reference
  of `hardware_control.simulation`, and a section on the landing page about developing
  without the hardware

### Changed
- hc-mcp says that `set_parameters` and `call_commands` act on real hardware only outside
  of dummy mode
- `HCMainWindow` always has a status bar, with the remote access mode at the left. Until
  now it showed it at the right, and only in programs that used a status bar.
  `HCMainWindow(remote_access_indicator=False)` and `remove_remote_access_indicator()`
  hide it
- In dummy mode the App sends values that are set to the instruments, so that set
  functions run and simulators see them. Until now it answered every set with `skipped`.
  An instrument in another program is only used if that program runs in the same mode,
  see below
- In dummy mode the post hooks of a driver run on `dummy_return`, which is now what the
  instrument replies, e.g. `"#BD:00,CMD:OK,VAL:10.0"` for the CAEN R series. So dummy mode
  also tests the parsing of a driver. All drivers in hardware-control are changed. A driver
  of your own whose `dummy_return` is an already parsed value logs an error in dummy mode
  that names the parameter, and needs the reply instead. Only dummy mode is affected
- A value that is set in dummy mode is read back as it was set, without the post hooks

### Fixed
- `hooks.scaling_converter` with a scale such as 1e-6 gave 4.9999999999999996e-06 for 5,
  e.g. for a current of the CAEN R series; it now gives 5e-06
- The CAEN R series showed its currents in dummy mode as 15 A instead of 15 uA
- Setting a value in dummy mode raised an error or logged one for the camera, the
  Picoscope, the SRS DG535, and the Vortran Stradus
- A value or command that comes while the App stops, e.g. the next step of a scan while
  the program closes, is logged as information instead of as an error

## [5.0.1] 2026-12-26

### Changed
- Vortran lasers need vortran_lbl 1.0.1 or newer, which is installed automatically. With
  1.0.0 the fault code did not work
- Newer versions of the packages for the instruments are required: nidaqmx 1.3.0,
  picoscope 0.7.33, pyserial 3.5, pyusb 1.3.1, and pyvisa 1.16.1. They support the Python
  versions we support, and have fixes for closing connections and for USB

### Fixed
- Instruments with a VISA address (USB, serial, GPIB, `TCPIP::...`) could not connect after
  a new installation, unless pyvisa-py was installed by hand. It is now installed with
  hardware-control
- `hooks.Ramp`: setting the value that was set last again went there in one step, e.g.
  after a high voltage supply had switched off by itself, or after a ramp that did not
  finish. A value is now always ramped from the value that was read, so it first goes to
  `min_value` and then in small steps

## [5.0.0] 2026-12-25

### Breaking changes
- Plots: zooming or moving switches "autoscale" off, and what you add to `plot.axes` is
  no longer deleted. `update()` is no longer called for new data; a class of your own
  based on `PlotTool` needs `draw()` instead. `plot_obj_lst` and `ax_lst` are gone
- Plots use the time zone of the computer. Before, the default was "America/Los_Angeles"
- `Alarm(...)` raises an error for an unknown comparator or without a threshold. Before,
  such an alarm never went off. Without an `action` it only shows the alarm
- Datasets keep the latest 100,000 rows in memory (`Dataset.max_rows`), and at most
  500 MB of arrays such as traces (`Dataset.max_array_memory`). Older ones are
  read from files with `Dataset.read()` and `Dataset.to_pandas()`. The time in
  `Dataset.data["time:time"]` is a number and not text
- `Dataset.start_autosave()` writes SQLite files by default. It never replaces an old
  file: before, JSON, pickle, and npy files were replaced at the next start of the
  program. The default filename has the name of the dataset
- The format TXT is replaced by CSV, and `save_txt()`, `save_json()`, `save_pickle()`,
  `save_npy()`, and `header_get_instruments()` of a Dataset by `save()`
- A column that gets another unit is written to a new file with `-2` in its name, so that a
  file never has values with different units in one column
- The files have a description of the columns, in JSON, pickle, and npy files with the
  key `_info`
- "Save Data" in the menu saves a file for each dataset
- Keysight E36300: the control `KeysightPowerSupply` no longer sets the mode,
  voltages, currents, and the overvoltage protection when it is created. Do this
  in a function for `App.on_online()`, see the migration guide
- Keysight E36300: `CH<X>_I_PROT` switches the overcurrent protection on or off.
  Before, it sent a command that does not exist. Along the manual, not tested
  with the instrument
- The hooks `make_negative` and `scaling_converter` return a float and
  `format_int` an int, instead of text
- `format_bool` raises an error for a value that is neither on nor off. Before,
  everything except the text "True" switched off, also "ON"
- All drivers return numbers and True/False instead of text. A value that is
  not possible is rejected with an error in the log; some drivers changed it
  silently to the nearest limit or to a default (Adam 6024, SRS DG535 and
  DG645, Keysight 4000X and 33500B)
- SRS DG535: `CH<X>_DELAY` takes the delay in s and `CH<X>_RELATIVE_TO` the
  name of a channel. The driver keeps the other one of the two; before, both
  needed the text "channel number,delay". `TRIGGER_MODE` is read as "Internal",
  "External", "Single", or "Burst"
- CAEN and Spellman: `CH<X>_STATUS` has True and False for each flag. The
  single flags of the Spellman are True and False, and no longer "TRUE" and
  "FALSE"
- Rigol DS1000Z: the `TRIGGER_EDGE` for both edges is "BOTH"; the old "RFALI"
  was a typing error that the scope does not know
- The App and the instruments exchange values with their type instead of text.
  `App.get_instrument_parameter()`, hooks, and Datasets get numbers, `True`,
  and `False`. `ONLINE` is `True` or `False`, also in hooks, and values of
  virtual instruments are no longer converted to text
- Programs with version 4 and 5 cannot talk to each other: update all
  computers with remote instruments at the same time. A message from version 4
  is reported in the log
- `CH<X>_WAVEFORM` of the oscilloscopes is a numpy array and not text
- The new dependency `msgspec`
- `Dataset.define_alias()`, the argument `alias` of `Dataset.track_instrument()`,
  and `Dataset.channel_names` are gone. Use `App.set_name()`, which also applies
  to widgets
- A widget with `label=None` shows the name of the parameter. Use `label=""` for
  no label
- Widgets are disabled while their instrument is offline
- `HCLabel` and the spin boxes show the unit of the parameter, unless the label has it or
  `unit` is given. Prefixes, e.g. "mV", are only used for units where this makes sense
- `HCWebServer`: channels are numbers, or text for a state, and `<experiment>_online` is
  `True` or `False`. Before, everything was text. If the server cannot be reached,
  `<experiment>_online` is `False` and no longer "nan"
- `WebPublisher.publish()` sends parameters that are True/False or text as a state, unless
  `kind` is given. Before, all were sent as numbers
- Remote instruments: the App and the remote program use a single connection, to
  the port of the remote program. The App has no open port anymore, and
  `App.zmq_publisher_address` is gone

### Added
- Web monitor: `WebPublisher.publish_picture()` shows the newest picture of a camera. The
  server keeps one picture for each channel, up to 10 MB (`max_picture_mb`), and rejects
  larger ones. The database is updated when the server starts; after that, an
  older version cannot read it
- Web monitor: the pages show the names from `App.set_name()` and the units of the
  drivers, and `HCWebServer` knows the units of its channels
- Settings can be restored after a crash of the program, see the menu "Settings". This is off
  by default. The program can ask first, or always do it. Outputs are never turned on.
  Drivers mark what can be restored with `add_parameter(..., restore=True)`
- `ImageWidget` shows live pictures, and the driver `Camera` works with webcams, network
  cameras, and video files (`pip install "hardware-control[camera]"`)
- `save_every(folder, seconds)` saves pictures or traces of a stream, `save_image()` a single
  one. The examples `camera.py` and `save_traces.py` show how to use them
- Streams for pictures and traces: `App.on_data()` calls a function with every new array,
  or only with the newest one, also in its own thread. Drivers use `add_stream()` and
  `send_stream()`. Only a few arrays wait at any time, and the `HealthWidget` shows how
  many were dropped
- `Instrument.on_data()` saves or reduces the data of a stream in the program where the
  instrument runs, before it is sent to the App
- An oscilloscope or camera on another computer can send arrays of any size without losing
  the connection
- The program `hc-data-browser <file or directory>` shows saved data: a tab with a plot for
  each dataset, daily files put together, export of the visible part, and Python
- Interactive Python tab: instruments by their name, e.g. `psu.CH1_V_SET = 5`, with tab
  completion, and an error for a misspelled parameter. `data["main"]` is a pandas
  table, `plot("main")` opens a plot, `wait(2)` waits without stopping the program, and
  `help_hc()` shows a short help. Ctrl+C stops a loop with `wait`. A value that was not
  set is reported in the tab
- `App.get_command_arguments()`
- Widgets for the status bar: `AlarmButton` (a click shows the alarms and clears them),
  `InstrumentsButton`, `SavingButton`, `ScanButton`, `HealthButton`, and `StatusValue`. Add
  them, or your own `StatusButton`, with `HCMainWindow.add_to_status_bar()`
- Widgets show with a red border and a tooltip that a value was not set, and with an orange
  border that an alarm of their parameter went off
- Spin boxes use the limits of the parameter, and `HCComboBox` its choices if no items are
  given. A line edit for a text accepts text
- Plots stay fast with millions of rows: 10 days with 8 lines and a row each second
  take 0.04 s to draw. The data is read in the background, and every value is shown after zooming in
- Plots show older data from the history, also from before the program was started, with
  a new list for the time range and `PlotTool.set_time_range()`
- `PlotTool(app, backend="pyqtgraph")` draws faster than matplotlib, which is still the
  default
- Plots show the limits of alarms and the times in which an alarm was active
- `PlotTool(None, source=FileSource(filename))` plots a file
- `Alarm(..., compare_to="CH1_V_SET")` goes off if a readback does not follow its setpoint
- The name of an alarm is optional, and `Alarm.times` has the times in which its
  condition was met
- Datasets can be saved as SQLite, CSV, HDF5, and Parquet. All formats keep the exact
  values and types, and `Dataset.load()` reads them again. HDF5 and Parquet need
  `pip install "hardware-control[hdf5]"` or `[parquet]`
- The App keeps the history of all datasets, also over a restart, and a crash loses at
  most the last 10 s. The files have at most 1 GB, then the oldest data is deleted. See
  "Saving Data" in the How To section for the settings
- `Dataset.start_autosave(new_file="daily")` starts a new file every day
- Files are written in the background and no longer stop the program for a moment. If
  this fails, e.g. since the disk is full, the data is kept and written later
- Parameters can be numpy arrays, lists, dictionaries, and text with spaces.
  Large arrays are not copied between a driver and the App if the parameter is
  added with `copy=False`
- `App.on_online()` and `App.on_offline()` call a function each time an instrument
  comes online or is lost, e.g. to set it up
- `App.on_change()` calls a function for each new value of a parameter. Unlike a
  hook it cannot change or lose the value
- `App.set_name()` gives a parameter a name and unit for plots, tables, files, and
  widgets without a label of their own
- `App.set_limits()` limits what can be set in your program, in addition to the
  limits of the driver
- `Dataset.last()` returns the last value of a column
- An optional token for remote instruments:
  `ZMQSingleInstrument(instrument, address, token=...)` and
  `App.add_remote_instrument(name, address, token=...)`. Only an App with the same
  token can connect, and the data is encrypted
- `ZMQSingleInstrument(..., keep_running=True)` waits for the next App when the App
  is closed
- Setting a parameter or calling a command has a result: done, rejected, failed,
  replaced by a newer value, or no answer. `App.set_instrument_parameter()` and
  `App.call_instrument_command()` have the new option `on_result` for a function
  that gets it. Without it, everything that did not work is logged
- Commands can have arguments: `add_command(name, command, arguments={...})` and
  `App.call_instrument_command(instrument, command, args=(...))`
- `Instrument.report_problem()` for drivers that notice that something did not work
- `hc-query call` and `hc-query parameters`, and `call_commands` in its config files
- `hc-query` and `hc-mcp` describe large arrays by type and shape. `hc-query --format json`
  returns all values
- `skills/hardware-control/SKILL.md` teaches AI coding assistants how to write programs and
  drivers with hardware-control
- A warning for hooks that compare a value with the text "True" or "False"
- `App.get_parameter_description()` returns the type, unit, limits, and choices
  of a parameter
- `Instrument.add_parameter()` has the new options `type`, `unit`, `minimum`,
  `maximum`, `choices`, and `restore`. Values are converted to the type, and a
  value that is not allowed is rejected with an error in the log before
  anything is sent to the instrument
- `add_lookup()` of a parameter with the type `str` also sets its choices
- The hooks `format_bool`, `create_converter`, and `expected_input_validator`
  accept text and other types, e.g. both `True` and "True"
- All drivers have types, units, and, where known, limits and choices for their
  parameters. Upper and lower case do not matter for choices
- Simulated values for the drivers that had none
- Documentation: a searchable table of all instruments, tables with the parameters and
  commands of each driver, and pictures of all controls and widgets
- Docs: a tutorial that writes a complete program, and galleries of all widgets and
  all examples with pictures and short videos, help to choose the right widget or function, and a
  page for problems
- Examples `first_program.py` and `small_lab.py`, a complete program with simulated
  instruments

### Changed
- With `--dummy`, the oscilloscopes show a damped oscillation instead of random values
- A driver in dummy mode reads back a value that was set, unless it has a function for it.
  An App with `--dummy` still does not set anything. The simulated temperatures of Lake
  Shore change slowly
- The indicators for remote access and the web monitor have a colored dot, and the one
  for the web monitor shows its message after a click
- A widget that cannot show a value shows "unknown" and logs one error with the instrument
  and parameter. Before, some raised an error or kept the old value
- A spin box shows a value outside of its range as it is, and not the limit
- Plots are only drawn if they are visible and there is new data, at most 10 times per
  second. Missing values are a gap in the line; before, the line went on
- Every alarm is logged. An error in the function of an alarm no longer stops the
  others, and a parameter that does not exist is reported
- A value that the driver does not allow is already rejected in the App
- `hc-query`, `hc-mcp`, and the Python client wait for the result of the
  instrument, up to 5 s. `success` now means that the driver sent the value
  without an error, and not only that it got the value
- `App.add_load_settings_hook()`: the settings are sent after the functions of
  `App.on_online()` and all hooks for `ONLINE`. With several files, outputs are
  turned on after the settings of all of them
- The example `online_hook.py` has a simulated instrument
- A lost connection to a remote program is noticed within a moment if the program
  ended, and within about 10 s if the network is gone. A remote program that waits
  for a slow instrument stays online
- If a second App connects to a remote instrument, the first one shows it as
  offline and does not take it back until the second one is closed
- A remote program connects to its instrument when it starts, also if no App is
  there yet
- Values and commands that were sent just before the App is closed are still done,
  for up to 3 s per instrument. The rest of a scan or ramp (priority 2) is not, and the
  log has the number of values that were left out
- A value that was read and cannot be converted, e.g. an error message instead of a number,
  makes the parameter unknown (`None`) for widgets, datasets, and `app.on_change`
- A parameter is read back right after it was set, if it can be read
- On/off buttons and indicators understand all forms of on and off, e.g. "ON"
  and 1, and show an unclear value as unknown. A click on a button that shows
  unknown turns off

### Fixed
- `hooks.Ramp`: a value that is not ramped, e.g. 0 to switch off, now ends a ramp that is
  still going on. Before, the ramp went on and raised the value again
- Requests to a busy instrument keep their order if it matters. Before, off, on, and off
  again ended with on, since the second "off" took the place of the first one
- "Save Data" and the export of `hc-data-browser` ask before they replace a file, also if the
  ending was not entered. Datasets with similar names no longer overwrite each other
- "Erase Dataset data" and a change of the autosave file no longer lose the last rows
- An error in a hook or a widget no longer stops the messages of all other instruments
- Drivers for CAEN, Spellman, Adam, TPI, SRS DG535, Lake Shore, and Picoscope report a value
  that the instrument refused as failed (only tested with simulated instruments)
- Picoscope: a value that was refused is no longer read back as if it was set
- `hc-query` and `hc-mcp`: one value that cannot be sent no longer blocks all replies
- An input field that has the focus from the start showed 0 and not the first value
- A plot without a dataset logged an error every second. It now shows the first one
- The time axis of plots shows the date if there is more than a day
- Two datasets with autosave and no filename wrote to the same file
- The table with the data was slow with many rows, showed True as 1, and did not show
  datasets that were added later
- An array in a dataset could change later if the driver uses its memory again
- Keysight E36300: the command for the overvoltage protection (`CH<X>_V_PROT`) had
  no comma before the channel. It now takes effect: an output above its limit
  switches off. Along the manual, not tested with the instrument
- An address without a port gets an error that says so
- Outputs of the Keysight 36300, Keysight 33500B, TDKL GenH, and TPI were
  switched off by the text "ON"
- TDKL GenH: the output was read as off if the power supply answers with 1
- Keysight 4000X: `TRIGGER_EDGE` "BOTH" sent a value the scope does not know
- Trigger coupling "LFReject" and "HFReject" (Keysight 4000X, Rigol DS1000Z)
  and the trigger channel of the Rigol DS1000Z are read with the same name
  that is used to set them
- SRS DG535: the trigger mode "Internal" of the control was not accepted
- Vortran Stradus: `RATED_POWER` could not be read
- Vortran Stradus: `FAULT_CODE` is the complete code and not only the first of several
  faults. It needs vortran_lbl 1.0.1 or newer
- SRS CIS200: an RGA that was switched on or plugged in after the start of the program
  stayed offline (not tested with the instrument)
- An alarm with a `Path` as the action was ignored. It now plays the sound
- The package can be used without an audio library. Only alarms with a sound need it
- Controls that are made larger keep their rows together at the top
- Web monitor: small values such as a pressure are shown as `2.1e-6` and not `0.0000021`
- The App forgets widgets that Qt deleted, for example with their window. Before,
  each new value raised an error
- The example `remote_instrument` failed at the start, and `alarm.py` and
  `IOModule_demo.py` only found their files when started from their own folder

## [4.2.0] 2026-12-25

### Breaking changes
- Remote access is now off by default. `hc-query` and other clients get an
  error, also for reads, until it is turned on in the App with the new menu
  or status bar indicator, or with `app.set_remote_access()`
- Requires Python 3.12 or newer (the minimum of the current numpy)
- Power supplies: a voltage or current above a limit is now rejected with an
  error in the log, and nothing is sent. The Rigol DP832 stored `CH<X>_V_MAX`
  and `CH<X>_I_MAX` but ignored them, and on the Keysight 36300 setting a value
  failed once `max_V` or `max_I` was used. These limits are kept in the
  program, so set them again after a restart. `hc-query set` still reports
  success for a rejected value, see the log (not tested on hardware)
- `Caen_RSeries`: `CH<X>_I_MAX` is now a limit for `CH<X>_I_SET`. Before,
  setting it changed the set current of the channel. Use `CH<X>_I_SET` to set
  the current (not tested on hardware)
- `Spellman_SL`: values outside of 0 to 120 kV and 0 to 2.5 mA are rejected
  instead of changed to the nearest allowed value (not tested on hardware)
- `HCSpinBox`, `HCDoubleSpinBox`, `HCDoubleSpinComboBox` and `HCComboBox` only
  send values that the user changed. Calling `setValue` or `setCurrentText`
  from a program no longer changes the instrument: use
  `app.set_instrument_parameter`. A value typed into a `HCSpinBox` is sent on
  Enter or when it loses the focus, no longer for every key
- The default range of `HCSpinBox`, `HCDoubleSpinBox` and `HCDoubleSpinComboBox`
  is +/- 1e9, no longer 0 to 99. If your program relied on it, e.g. so that
  nobody can enter a negative value, call `setRange(minimum, maximum)`
- `import hardware_control` no longer always loads qtpy (used by `Qtconsole`),
  which adds the short enum names of PyQt5 back to PyQt6. A program that uses,
  e.g., `Qt.AlignRight` can now fail with an `AttributeError`: use
  `Qt.AlignmentFlag.AlignRight`, or add `import qtpy.QtCore, qtpy.QtGui,
  qtpy.QtWidgets` at the start of the program for now
- `scipy` is no longer installed with hardware-control, since nothing in it uses
  it any more. If your own program imports it, install it yourself (`pip install
  scipy`).
- `Keithley_2400`, `Keithley_2001` and `HP_33401A`: `FETCH` and `DATA` are now
  parameters to read, not commands. As commands, their reply was never read and
  returned as the value of the next parameter. `HP_33401A`: `CONF_RES` and
  `CONF_4RES` return the present configuration (not tested on hardware)
- The log file is no longer `hardware-control.log` in the current directory. It
  is now `<program name>.log` in the log directory of the user, on Linux
  `~/.local/state/hardware-control/log`, and the full path is printed at the
  start. Set `HARDWARE_CONTROL_LOGFILE=hardware-control.log` to get the old
  location, or set a directory in the new configuration file

### Added
- Remote access modes: off, read-only and full control, with an optional time
  limit, an option to keep the settings after a restart, and an optional token
  that clients provide with `HC_TOKEN`
- `HCMainWindow`: Remote Access menu, and an indicator in the status bar if
  the program uses one, which both open a small popup with these settings
- `call_commands` remote request and `HardwareControlClient.call_commands`
- `access_info` remote request and `HardwareControlClient.get_access_info`

- Web monitor: the `hc_web` server (install with `hardware-control[server]`,
  run with the new `hc-web` command) shows the state, plots of the last days
  and alarms of several experiments in a browser, with passkey login, API
  tokens and desktop notifications. Behind a reverse proxy it trusts
  `proxy_hops` proxies (default 1). Online state follows the server's clock
  (a push dated far ahead gets 400), the config file is validated, and the
  database is versioned and created with mode 0600
- `hardware_control.web.WebPublisher` publishes chosen parameters and the
  alarms of an App to the server, with a backlog while the server is not
  reachable (one file per server and token, kept across restarts), and
  `WebPublisherIndicator` for the status bar
- `src/hc_web/client.py`, a standard library only client that can be copied
  into projects that do not use hardware-control
- `HCWebServer` driver and `ChannelHistory` to read channels of other
  experiments from the server into an App, including gaps and `to_pandas`
- `examples/web_monitor_demo.py` and `examples/web_client_standalone.py`
- `Alarm(..., no_data_after=30)` also triggers the alarm if there is no new
  number for 30 seconds, e.g. since the instrument is offline. Off by default
- Number inputs (`HCSpinBox`, `HCDoubleSpinBox`, `HCDoubleSpinComboBox` and
  `HCLineEdit`): the left and right keys select a digit, which is highlighted for
  a few seconds, and the up and down keys change the value in steps of this
  digit, e.g. by 100, 10, 1 or 0.1
- `ValidatedControl`: `_optional_parameters` for the documentation, and
  `for_channels` to require parameters only for the channels in use
- A configuration file for each program, `<program name>.toml` in the
  configuration directory of the user. For now it sets the directory, total size
  and number of log files, see `setup_logging_docopt`
- Web monitor: administrators can log a user out everywhere. Everybody has to log in
  once more after the upgrade, because older logins cannot be ended this way
- Web monitor: a limit for login attempts per client address (`login_rate_limit`).
  Login attempts of unknown clients are no longer stored in the database
- `HealthWidget`, for example for a tab: the state of every instrument, the time since
  its last message, its queue and the CPU usage of its thread, together with the CPU
  usage, memory and uptime of the program. `hc.health.HealthMonitor` collects the same
  numbers without a widget
- `Instrument.command_delay`: the minimum time between two commands. It is 0.1 s
  for `TENMA_72_2710` and `SRS_CIS200` (not tested on hardware)
- Web monitor: the administrator page lists open invites and can revoke them. The
  unused invites of an administrator who is deleted or demoted stop working

### Changed
- `hc-mcp` rewritten for `mcp >= 2.3.0`, supporting the 2026-07-28 protocol. It
  returns JSON, adds `call_commands` and `get_access_status`, and only offers
  the tools that the access mode allows
- The documentation dependencies moved from the `docs` extra (and the `dev`
  extra) to a `docs` dependency group that needs Python 3.13 or newer:
  `uv sync --group docs` instead of `pip install hardware-control[docs]`
- Faster startup: `hardware_control` imports its instruments, GUI widgets and
  controls when they are first used, so a program loads only what it uses
  (`import hardware_control` and using `App`: 0.15 s instead of 0.55 s on Python
  3.13). An import error of an optional package also appears only then. Python
  3.15+ uses its lazy imports (PEP 810) for this
- `ONLINE` is `"False"` as soon as an instrument is added, not `None`. Hooks on
  `ONLINE` are still only called when the value changes. A lost connection is
  reported at once instead of at the next check
- `add_remote_instrument` no longer waits forever if the remote program is not
  running. The App starts, the instrument is offline, and it is used as soon as
  the program is available, also after a restart of the program. Before the
  first connection, widgets, hooks and datasets accept any parameter name. Names
  that don't exist are then logged, and their widgets are hidden
- The value of a parameter set with `instrument.PARAMETER = value` is no longer
  stored in the driver object, where it hid the value of the instrument
- Requires pymodbus 3.10 or newer
- `Dataset` records no value (`None`) for an instrument that is offline, instead
  of repeating the last value
- `ScanWidget`: Continue after Stop goes on with the values that are left; after
  a finished scan it adds the values entered now. It refuses if another
  parameter is selected
- Removed `ScanProcessControlWidget` from `gui.controls.RGA`, which always failed
  when it was created. Use `ScanWidget`
- Log files have a maximum size, 500 MB in total by default, and older ones are
  kept as `.log.1` to `.log.9`. A second copy of a program that is already
  running logs to `<name>-2.log`, a third one to `<name>-3.log`
- The process title is the name of the program. Before, it was the name of the
  instrument that started last. Each instrument thread now has the name of its
  instrument, e.g. in `top -H`
- Web monitor: `max_body_mb`, `max_push_points` and `max_data_points` in the
  server config limit the size of one request, which gets a 413 if it is larger.
  The plots and `HCWebServer` then ask for less at a time. The CSV download is
  sent while it is read, and no longer has a limit
- Web monitor: a push blocks other publishers for a shorter time. What to store is
  worked out first, and a large push is stored in several steps. Times that are
  close together no longer leave a short gap if they arrive after newer ones
- Web publisher: a row is only dropped if the server can never accept it. If the
  clock of the publishing computer is wrong, the rows are kept and sent once it is
  right again. A batch that is too large is split. Rows with a time in the future,
  recorded while the clock was wrong, no longer block the others

### Fixed
- Virtual instruments are no longer queried for the `ONLINE` parameter in the
  update loop, which logged an error for each of them
- `hc-mcp` crashed on startup with current versions of `mcp`
- Remote requests are no longer written to the debug log, since they can
  contain a token
- `Caen_RSeries`: replies that report an error are logged, and no longer
  read as a value (not tested on hardware)
- `Spellman_SL`: reading voltage and current failed; both now also have
  decimals. Error replies are logged, and a lost connection marks the
  instrument as offline (not tested on hardware)
- `HCSpinBox`, `HCDoubleSpinBox` and `HCDoubleSpinComboBox`: a readback outside
  of 0 to 99 was changed to fit, and could be sent back to the instrument. They
  also no longer send on loss of focus without an edit. While the readback is
  `nan` or outside of the range, the value can be typed but not changed in steps
- `HCDoubleSpinComboBox`: choosing another unit changed the value of the
  instrument, now only the display changes
- `HCComboBox`: a readback was sent back to the instrument
- `HCOnOffButton`: a click while the state was not known turned the output on;
  now it turns it off
- `MultiPowerSupply`: "Enable All" and "Disable All" stopped after the first
  channel
- `IOModule`: digital inputs, e.g. interlocks, that were "False" were shown as
  high
- `Oscilloscope` could not be created with any driver, since it required
  `CH<X>_WAVEFORM` to be settable. It works again with `Keysight_4000X`
- An instrument no longer receives messages for another instrument whose name
  starts with its own name. With `PSU` and `PSU2`, setting a voltage on `PSU2`
  also set it on `PSU`, and with `PSU` and `PSU_B` the thread of `PSU` stopped
- `IOModule`, `MultiPowerSupply`, `DataWidget`, `ScanWidget`, `HCFixedLabel` and
  the trace plots work without the old enum names that qtpy adds to PyQt6.
  They failed on Python 3.15
- An error in an instrument driver no longer ends the thread of the instrument.
  If the thread does stop, the instrument is shown as offline and the App can
  still be closed
- `App.close` also returns if an instrument hangs, and datasets are saved before
  the connections are closed
- Waiting messages for an instrument are handled without a delay of up to 0.1 s
  each, and the connection is checked every 5 s also if the instrument is busy
- `set CH1 ...` no longer removes a waiting `set CH10 ...`
- `add_load_settings_hook` only loads the settings when the instrument comes
  online, not also when it goes offline, and skips unknown parameters instead of
  the rest of the file
- Sets that an instrument cannot handle, e.g. a value with a space, are logged
- Remote instruments: an App can connect again after a crash, a request always
  gets a reply, and the connection to the instrument is closed at the end. If a
  second App connects, it replaces the first one
- Modbus instruments, e.g. the Alicat M series, work with current versions of
  pymodbus, and error replies are logged (not tested on hardware)
- A socket that the instrument closed is a lost connection. Before, reading from
  it never ended
- `HardwareControlClient` can be used again after a communication error
- "Save Instrument States" and `App.save_settings` failed with a `TypeError`. The
  saved file can now also be used for `add_load_settings_hook`
- `Dataset` files are only replaced once the new file is complete, so a full disk
  or a crash while saving does not destroy the old data. A failing autosave is
  logged instead of ending the program
- `Dataset.to_pandas` uses the time as the index, `Dataset.get_columns` always
  returns a dictionary, and parameters that are added later no longer make
  `to_pandas` fail
- `HCDoubleSpinComboBox` for a parameter that the instrument does not have is
  hidden like other widgets. Before, creating it failed
- `Oscilloscope` works with `Rigol_DS1000Z` and `Picoscope`, and
  `FunctionGenerator` with `Siglent_SDG` and one-channel generators. They refused
  instruments without all the parameters they can show, also for channels that
  are not used. Now these are hidden (not tested on hardware)
- Parameters that can only be set are no longer read every second, which logged an
  error each time
- `TracePlotter` and `Oscilloscope` work with a single channel
- `ScanWidget`: a scan failed at its first value with an exception, which ends a
  PyQt6 program. Also: the first value was never set (it was measured at the
  value from before), Stop could be undone by the next step, a range could go
  one step past its end, Continue failed unless it was a GP scan, and a file
  with one number per line was read as one number. The functions for measuring,
  each cycle and the end are now optional, as documented; an error in one is
  logged and stops the scan. Instrument and parameter are locked during a scan,
  and only parameters that can be set are listed
- `PlotTool` and `MiniPlotTool`: a channel without data no longer hides the
  other channels, and `time_zone` is used (the default is still
  "America/Los_Angeles")
- `AlarmPanel` shows the duration, the new `no_data_after`, and alarms that are
  added or removed later
- `KeysightPowerSupply`: `channels` such as `[1, 3]` show these channels instead
  of the first two, and a `persona` other than "3631A" shows a button for each
  channel (not tested on hardware)
- `SRS_DG645`: the driver could never connect, and its connection check would have
  triggered the DG645 each time. AB and CD used the same output, and
  `TRIGGER_SOURCE` now takes names such as "INTERNAL". The driver is now part of
  `hardware_control.instruments`. Removed `CH<X>_OUTPUT_MODE`, which the DG645
  does not have (not tested on hardware)
- `SRS_CIS200`: reading the initial and final mass and the scan rate sent an empty
  command. Settings without a query can now only be set (not tested on hardware)
- `Ni_9000`: analog outputs, digital inputs and outputs, and
  `DISPLAY_CONFIGURATION` failed with an exception, and `CH<X>_TERMINAL_CONFIG` was
  ignored. Its default is now "DEFAULT", the setting of the module, which was in
  effect before (not tested on hardware)
- `Lakeshore_372` could not be created. `Lakeshore_224` and `Lakeshore_372`:
  setting a curve was sent without the comma from the manual, `CH<X>_ON-OFF` is
  now "True" or "False" and turning a channel on selects its curve again, and
  `CH<X>_READ_TEMP` can no longer be set (not tested on hardware)
- `Keysight_33500B`: `CH<X>_FREQUENCY` was read with a wrong exponent and is now in
  MHz like the set value, `CH<X>_OFFSET` returned the amplitude,
  `CH<X>_IMPEDANCE` returns "50-OHM" or "Hi-Z", and `CH<X>_VOLTS_DIV` can be used
  (not tested on hardware)
- `GP_356`: reading sent the text "{self.ins_add}" instead of the address, and
  its readings can no longer be set. `VQM835`: setting a parameter did not send
  the value (not tested on hardware)
- `TENMA_72_2710`: `CH1_STATUS` failed or was empty (not tested on hardware)
- `Siglent_SDG`: frequency, amplitude and offset were cut to their first digits.
  They are now also found if the generator sends other fields, and "Ramp" is no
  longer read as "Triangle" (not tested on hardware)
- `TPI`: damaged replies were printed and still used as a value. Now the
  instrument is marked as offline and connects again. Replies to another command
  are logged, and dummy mode works for sets (not tested on hardware)
- `Rigol_DP832`: reading `CH<X>_I_OUT` sent a misspelled command (not tested on hardware)
- `Caen_RSeries`: `CH<X>_RAMP_UP`, `CH<X>_RAMP_DOWN` and `CH<X>_RAMP_UPDOWN` returned
  the whole reply (not tested on hardware)
- `hc-query config` exits with 1 if any of its entries failed, like `get` and
  `set`
- `setup_logging(logger, "console")` logs to the console, as documented, instead
  of a file with this name
- An exception in a hook, slot or timer is logged, and the program goes on. Before,
  this depended on whether the program had loaded pyqtgraph; without it, PyQt6
  ends the program
- Remote instruments: if a second App connects to the same instrument, the first
  one now shows it as offline. Before, it still showed it as online, its settings
  were lost without an error, and closing it stopped the remote program. Update
  hardware-control on both computers
- `Ramp`: if there is no readback yet, e.g. when settings are loaded at the start,
  the ramp waits for one instead of failing
- Settings loaded with `add_load_settings_hook` turn outputs on last, after the
  voltages and limits are set, and an error for one setting no longer stops the
  others
- A request that is not valid text raised an exception in the App
- `HCMainWindow.statusBar()` failed after `setStatusBar(None)`

## [4.1.2] 2026-11-01

### Changed
- Remote access: `set_parameters` now reports what happened for each entry
  (`success`, `deferred`, `skipped` or `error`) instead of always reporting
  `success`. Unknown parameters, read-only parameters, commands, offline
  instruments, values with whitespace and values rejected by a hook are now
  errors, so `hc-query set` exits with 1 for them
- Remote access: `get_parameters` and `list_parameters` report unknown
  instruments and parameters as errors instead of returning `None`
- Python 3.15 added to CI and the classifiers

### Fixed
- `App.handle_request`: always reply, since one malformed request stopped the
  socket from answering any client
- `HardwareControlClient`: reconnect after a timeout, since all later
  requests failed otherwise
- `ZMQSingleInstrument`: reply to `STOP` before closing the socket and exit
  cleanly, and answer malformed `APP` requests
- `App.call_continuous_commands`: an offline instrument no longer skips the
  commands of all other instruments
- `Stradus`: read parameters raised `NameError`, and `LASER_STATUS` read the
  wrong attribute
- Scan widget: Gaussian process scans used the step size as start and end
- `TracePlotter`: no longer shares a mutable default for `loading_hooks`
- Replaced bare `except:` clauses
- `App.handle_request`: avoid `NameError` (and deadlocked REQ socket) when an
  unrecognised ZMQ command is received; `value` is now initialised to a safe
  error string before the command-dispatch branch
- `App.save_settings`: prevent `KeyError` when iterating `_data` entries that
  have no `set_value` key (commands and the internal `__capabilities__` entry)
- `Alarm.alarm_id`: replaced `id(self)` with a class-level monotonic counter so
  that IDs are unique for the lifetime of the process; `id()` can be reused
  after garbage collection, causing `AlarmManager` to mis-match sound players
- `ZMQRemoteAdapter.join`: added a 5 s receive timeout on the STOP/ACK exchange
  so that a hung or unreachable remote process no longer blocks app shutdown
  indefinitely
- `Dataset.define_alias`: replaced `np.array(self.instruments)[:, :2]` slice
  with a plain list comprehension; the numpy slice raised `IndexError` when
  `self.instruments` was empty and required a fragile workaround for the
  single-element case
- `logging.py`: third-party loggers (zmq, pyvisa, …) are now silenced at
  `WARNING` instead of `CRITICAL`, so their warnings are no longer hidden
- Various typos in docstrings: "Currenlty" → "Currently" (`AlarmManager`),
  "autosaveing" → "autosaving" (`Dataset`)

### Docs
- `Alarm.evaluate`: document the intentional manual-clear (latch) behaviour —
  a latched alarm stays latched until `clear()` is called explicitly
- `Instrument.__getattr__`: add a comment explaining the recursion risk if
  subclass code accesses instrument attributes before `super().__init__()`

## [4.1.1] 2026-11-01

### Changed
- The repository moved from Bitbucket to https://github.com/FSIBT/hardware-control
- CI now runs on GitHub Actions and releases are published on `v*` tags

## [4.1.0] 2026-04-07

### Added
- GUI parameter validation system with auto-registration
  - `ValidatedControl` base class for controls that validate instrument parameters
  - HC widgets automatically register their parameters during creation
  - Strict validation with helpful error messages listing missing parameters
  - Auto-generated parameter documentation in class docstrings
  - Developer guide: `docs/source/creating_gui_controls.rst`
  - All 12 GUI controls now use ValidatedControl pattern
- Remote access system for querying and controlling Apps
  - Registry-based App discovery in platform-specific cache directories
  - IPC-based communication via ZMQ REQ/REP sockets
  - `hc-query` CLI tool for querying/setting parameters with multiple output formats (table, json, markdown, csv, compact)
  - `hc-mcp` MCP server for LLM access to hardware-control Apps
  - Python client library (`hardware_control.remote.HardwareControlClient`) for custom integrations
  - `App` now accepts optional `app_name` parameter for custom naming
  - New dependencies: `platformdirs >= 4.0.0`, `psutil >= 5.9.0`
  - Optional dependency: `mcp >= 0.9.0` for MCP server support
- New instrument support
  - Tenma 72-2710 power supply driver
- AGENT.md file for AI agent integration guidelines

### Changed
- GUI controls now use centralized app auto-update system instead of individual timers
  - FunctionGenerator: removed custom QTimer, uses `add_auto_update_instrument_parameter()`
  - IOModule: removed custom QTimer, uses `add_auto_update_instrument_parameter()`
  - MultiPowerSupply: removed custom QTimer, uses widget hooks for power calculation
- Switched from docopt to docopt-ng
- `hc-mcp` now runs MCP server asynchronously over stdio
- TempMonitor_Adam: columns parameter no longer hardcoded
- updated pyproject.toml for optional dev-dependencies

### Fixed
- IPC log handling on non-Windows platforms
- Windows IPC address handling
- Picoscope: extended close and cleanup connection functions

## [4.0.0] 2026-01-07

### Added
- use setproctitle for better names of the subprocesses
- Virtual instruments: support for non-hardware data sources (web APIs, calculations, user input)
  - `App.add_virtual_instrument()` to create virtual instruments
  - `App.update_virtual_instrument_parameter()` to update values
  - Full integration with widgets, datasets, alarms, and hooks
  - New example: `examples/virtual_instrument.py`
- ONLINE parameter hooks: track instrument connection events
  - Every instrument has a special `ONLINE` parameter
  - Attach `post_read_hooks` to trigger actions when instruments connect/disconnect
  - New example: `examples/online_hook.py` demonstrating connection event tracking
- Type hints added throughout base directory for better IDE support
- Python 3.14 support in tests and pyproject.toml
- Plotting data sets: separate autoscaling for X and Y
- Plotting data sets: Ability to select data to be plotted within a dataset
- New Vortran Laser driver
- New Spellman High Voltage Power Supply driver
- Adam6024: added readout of digital channels
- Cean RSeries: added ability to set ramp up/down speed
- Ability to change the logfile location using a environement variable
- New AlarmManager class to trigger alarms (currently only audio alarms)

### Fixed
- Dataset: header column order now matches data order
- Dataset: auto update of instrument parameters when parameter=None
- App: message parsing now continues processing all instruments after errors
- HCMainWindow: use sys.exit() instead of exit() for proper cleanup
- ZMQRemoteAdapter: removed debug print statement
- Alarms: fixed typo in variable name (duration_s → duration)
- Various typos in comments and docstrings
- Replaced pkg_resources with importlib
- CAEN power supply: Setting max current and reading out max voltage
- pytest warning

### Changed
- **Breaking**: Instrument connection API refactored to prevent resource leaks
  - `try_connect()` now uses template method pattern (do not override)
  - Override `establish_connection()` for custom device creation
  - Override `cleanup_connection()` for custom cleanup logic
  - Override `on_connect()` for post-connection initialization
  - Deprecation warnings added for old API (backward compatible for now)
  - Migrated 6 built-in drivers: Stradus, AdamBase, Ni_9000, Picoscope, SRS_DG535, TPI
- Instrument: `add_parameter()` now validates at least one command is provided
- ZMQAdapter: magic numbers moved to class constants (CONNECTION_CHECK_INTERVAL, POLL_TIMEOUT_MS)
- require python3.11 (minimum supported numpy version)
- switch to ruff (from black and pyupgrade)
- updated how the license is specified in pyproject.toml (PEP 639)
- updated docs

## [3.1.0] 2024-04-13

### Fixed
- automatic update in App.py of instrument parameters was not working correctly
- Keysight 3600 power supply UI: remove on/off buttons for E3631A mode (only global on/off available)
- Adam6015: detect offline mode in case command times out
- plotbase: define variables in init
- Picoscope: setting larger voltage ranges
- MWController: added display of actual power level
- TPI: by default show -9 to +9 dBm, option to override this
- TPI: fix use in dummy mode

### Added
- Keysight 3600 power supply: add readout of persona
- Picoscope: readout of scope parameters
- Add ZMQ channel to allow other programs to request instrument parameters

### Changed
- changed to src/ layout
- move setup.{cfg,py} into pyproject.toml
- require python >= 3.9 (minimum version for numpy)
- updated pre-commit versions and run on all files
- updated pipelines and readthedocs python versions
- MWController: changed order of widgets
- MultiPowerSupply: better on/off buttons, better status icons

## [3.0.1] 2023-02-18

### Changed
- updated docs
- Removed auto_update from HCPushButton since it connects to a command not a parameter

### Fixed
- HCLabel: force convertion to string, so that call to .rjust works all the time
- TPI: several fixes
- Fix quering for a serial device

## [3.0.0] 2023-02-18

The main new feature is updating to pyqt6.

### Changed
- Update from PyQt5 to PyQt6
- Update to pymodbus > 3.0.0
- Update to nidaqmx >= 0.6.4
- Update qtconsole >= 5.3.2
- any parameter used in a HC-widget or dataset will now by default be updated in app

### Fixed
- fixed button click in MultiPowerSupply
- fixed removing continuous command from Oscilloscope
- fixed setting value in HCSpinBox
- fixed try_reconnect for DG5353
- fixed autoscale in plot widget

### Added
- TPI: new microwave controller
- Lakeshore 372: new instrument driver
- Keithley 2400: add voltage measurements
- Keithley 2001: new driver
- SRS CIS200: add clear offset command
- SRS DG645: new driver
- CAEN: new function to read out v_max

### Removed
- GPy dependencies

## [2.2.0] 2022-07-26

### Added
- New very basic driver for HP 3478A and HP 33401A

### Changed
- Ability to pick pyvisa backend when creating an instrument

## [2.1.1] 2022-04-14

### Fixed
- Author list in setup.cfg cannot be multiline

## [2.1.0] 2022-04-13

### Added
- We already have an option to automatically update a list of
  parameteres, add the same for commands that should be called
  periodically
- Created the TracePlotter widget for plotting traces or any data not
  saved as a dataset. TracePlotter 'intercepts' data as it is coming
  from the instrument (via a hook) rather than reading it from the App
  data dictionary
- Hook for splitting a string
- Siglent Function Generator enable button
- Better support of Ctrl-C to stop the app

### Changed
- Hooks can now return non-string values
- Ability to skip certain datasets in PlotTool
- Examples now take a connection address on the command line, to make
  it easier to run them with real hardware
- Keysight 36300: convert current and voltage to floats
- VQM835: add option to read and set calibration constant
- Picoscope: update driver, add support fro 2000-series

### Fixed
- Fix Siglent Function Generator impedance and waveform inputs
- Fix return value for hook used with oscilloscopes

## [2.0.0] 2021-11-24

### Changed
- Complete rewrite on how the instruments threads communicate with the main app. This used to rely on internal Qt slots and signals and is now being replaced by ZMQ-based communication.
- Complete rewrite on where and how instrument data is stored. Instead of storing it at the instrument level, we now store it in app._data. This enables us to completely separate the UI from the instruments.
- Complete rewrite on how instrument parameters are handled. Instead of a large if statement where different parameters/commands are checked for, we now use an add_command/add_parameter function that defines either a python function to be called or ascii strings that are sent to the instrument.
- Updated the documentation
- scan widget: use python function directly instead of macros
- MacroRunnerTool now uses python function directly, renamed to FunctionRunnerTool

### Added
- Added Gaussian Process functionality during scanning to figure out where to scan next (instead of
using linear scans)

### Removed
- Removed old functionality that is not used anymore, e.g., MeasurementDirector, MeasurementRequests, macros

## [1.0.0] 2020-09-09

Started to use the program at our test stands. Lots of cleanup and improvements

### Changed
- Changed directory structure to separate backend and gui classes and make import easier
- Renamed LoggerTool to DataWidget
- pylint/pyflake cleanup
- Changed all settings and values keys to upper case

### Added
- Gui/base/logging: some function to easily setup different logging styles
- Documentation on [RTD](https://hardware-control.readthedocs.io/en/latest/index.html)
- General hooks when setting variables and getting values from backends
- Simplify import by importing items in __init__.py of the subpackages
  and moving some variables into classes
- This changelog file

### Removed
- Removed app.variables
- Removed old, unused code
- Clean up examples

## [0.0.2] 2020-07-08

### Added
- first release on pypi
