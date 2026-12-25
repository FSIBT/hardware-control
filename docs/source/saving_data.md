# Saving Data

A dataset collects values over time, see [Virtual Instruments](virtual_instruments.md) and
the example `dataset_plotting.py`:

```python
dataset = hc.Dataset("Oven", app)
app.add_dataset(dataset)
dataset.track_instrument("supply", "CH1_V_OUT")
dataset.start_updates(interval=1)  # a new row every second
```

## Saving to a file

```python
dataset.start_autosave(filename="oven")                       # oven.sqlite
dataset.start_autosave(filename="oven", file_format="CSV")    # oven.csv
dataset.start_autosave(filename="oven", new_file="daily")     # oven-2026-12-25.sqlite, ...
```

New rows are added to the file every 10 s (SQLite) or 120 s (all others). Use `interval` to
change this. With `new_file="daily"` a new file is started every day at midnight. A dataset
can write to one file at a time.

- The first call also writes the rows that are already in memory.
- Autosave never replaces a file. After a restart it adds rows to the same file. If this is not
  possible, for example because the file belongs to another dataset or a column now has another
  unit, it uses a new file with `-2` in its name.
- If a file cannot be written, for example since the disk is full, the log has an error. The
  data stays in memory and is saved once this is possible again.

To save everything since the start of the program once, use `dataset.save("oven.csv")`, "Save
Data" in the File menu, or the button in the data tab.

## Formats

All formats keep the exact values and types.

| Format | Good for | Needs |
|---|---|---|
| `SQLITE` | the default, fast, also for large files | |
| `CSV` | all other programs | |
| `HDF5` | other programs, arrays | `uv add "hardware-control[hdf5]"` |
| `PARQUET` | large files that you analyse later | `uv add "hardware-control[parquet]"` |
| `JSON`, `PICKLE`, `NPY` | small files | |

- `PARQUET`, `JSON`, `PICKLE`, and `NPY` files are written completely each time, which takes
  longer the larger they are. For Parquet a new file every day is therefore the default.
- `HDF5` files are read into memory and written completely each time, so that a crash or a full
  disk cannot damage them. Use `new_file="daily"` if there is a lot of data.
- `CSV` files cannot get a new column. The program then starts a new file with `-2` in its name.
- In `CSV` files, an array, an empty text, or a text with a line break is written as
  `json:...`. `Dataset.load` converts it back, other programs show it like this.
- Do not use autosave with SQLite on a network drive. Some of them do not lock files correctly,
  which can damage the file. CSV is a better choice there.

The files also have the name and unit of each column, see `app.set_name`. All except CSV have
the settings of the instruments at the start of the program.

## Reading a file

To look at it, use `hc-data-browser oven.sqlite`, see "Looking at saved data" in the how-to
list. In Python:

```python
dataset = hc.Dataset.load("oven.sqlite")
frame = dataset.to_pandas()
```

This works without an App. `start` and `end` only read a part of the file:

```python
import datetime

dataset = hc.Dataset.load("oven.sqlite", start=datetime.datetime(2026, 12, 25, 8, 0))
```

Without hardware-control:

```python
import sqlite3
import pandas as pd

frame = pd.read_sql("SELECT * FROM data", sqlite3.connect("oven.sqlite"))
frame = pd.read_csv("oven.csv", comment="#")
frame = pd.read_parquet("oven-2026-12-25.parquet")
```

## Older data in your program

A dataset keeps the latest 100,000 rows in memory (`dataset.max_rows`), which is about a day with a
new row every second. The App writes the data of all datasets to a history every 10 s. You don't
have to do anything for this, and it also works without autosave. If the program crashes, at most
the last 10 s are lost.

```python
dataset.read().data["supply:CH1_V_OUT"]                    # since the start of the program
dataset.to_pandas(start=time.time() - 3 * 24 * 3600)       # the last three days
```

If you use autosave with SQLite, these files are the history, and there is no second copy.

Give your App a name, e.g. `hc.App(app_name="oven")`. Without one, the name of the script is
used, and two programs that are both called `main.py` share their history.

The history is in the data directory of the user, on Linux
`~/.local/share/hardware-control/history/<program name>`. Each program has its own directory, and
so has a program with simulated instruments (`--dummy`). The files have at most 1 GB in total, then
the oldest data is deleted. Your own files from autosave are never deleted. To change this, create
`<program name>.toml` in the configuration directory of the user, on Linux
`~/.config/hardware-control`:

```toml
[history]
max_total_mb = 5000
directory = "/data/history"
enabled = true
```
