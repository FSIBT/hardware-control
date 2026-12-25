# Which One Do I Need?

## To show or set a value

| You want to | Use |
| --- | --- |
| show a value | `HCLabel` |
| set a number | `HCDoubleSpinBox`, or `HCSpinBox` for whole numbers |
| set a number in different units, e.g. Hz, kHz | `HCDoubleSpinComboBox` |
| enter a text | `HCLineEdit` |
| choose from a list | `HCComboBox` |
| switch something on and off | `HCOnOffButton`, or `HCOnOffIndicator` to only show it |
| call a command | `HCPushButton` |
| have everything of an instrument at once | a control, see [](supported_instruments.rst) |

The [widget gallery](widget_gallery.md) has pictures and code of each one.

## To show data

| You want to see | Use |
| --- | --- |
| values over time | a `Dataset` and `PlotTool` |
| the numbers in a table | a `Dataset` and `DataWidget` |
| a trace of an oscilloscope | `TracePlotter` |
| a camera | `ImageWidget` |
| data from last week | [`hc-data-browser`](data_browser.rst) |

## To run your own code

| It should run | Use |
| --- | --- |
| when an instrument comes online, e.g. to set it up | `app.on_online` |
| when a value changes | `app.on_change` |
| for each picture or long trace | `app.on_data` |
| when a value is out of range | an `Alarm` with an `action` |
| for each value, to change or reject it | a hook, see `app.add_hook` |
| at each step of a scan | `ScanWidget` |
| after a click | `FunctionRunnerTool` |
| while the program runs, just once | the [Python tab](gui/widgets/qtconsole) |

## To save data

`start_autosave()` without any options is a good choice: it writes an SQLite file, which has all
digits, names, and units, and is safe if the program crashes. Use CSV if you want to open the
file in a spreadsheet, and HDF5 or Parquet if your other programs need it. See
[](saving_data.md).

## To add an instrument

| The instrument | Use |
| --- | --- |
| is connected to this computer or the network | `app.add_instrument` |
| is connected to another computer | [`app.add_remote_instrument`](remote_instruments.rst) |
| is not an instrument: a calculation or a web page | [`app.add_virtual_instrument`](virtual_instruments.md) |
| has no driver yet | [write one](adding_instruments.md), often with less than 50 lines |

## To use the program from somewhere else

| You want to | Use |
| --- | --- |
| look at your experiments in a browser | the [web monitor](web_monitor.rst) |
| read or set a value from a script or the command line | [`hc-query`](remote_access.rst) |
| let an AI assistant read or set values | [`hc-mcp`](remote_access.rst) |
| let an AI assistant write your program | [the skill](ai_assistants.md) |
