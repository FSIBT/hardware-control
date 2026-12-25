[![read-the-docs](https://readthedocs.org/projects/hardware-control/badge/?style=flat)](https://readthedocs.org/projects/hardware-control/)
[![PyPI version](https://img.shields.io/pypi/v/hardware-control)](https://pypi.org/project/hardware-control/)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit&logoColor=white)](https://github.com/pre-commit/pre-commit)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![DOI](https://joss.theoj.org/papers/10.21105/joss.02688/status.svg)](https://doi.org/10.21105/joss.02688)

# Hardware Control

Build a program for your experiment in Python: controls, live plots, alarms, scans, and
saved data for all your instruments, in one window.

![A program with controls for a heater, a camera picture, and two plots](https://raw.githubusercontent.com/FSIBT/hardware-control/main/docs/source/images/landing/small_lab.webp)

- Drivers for almost 30 [instruments](https://hardware-control.readthedocs.io/en/latest/supported_instruments.html),
  and widgets that know the units and limits
- Everything is saved from the start: SQLite, HDF5, Parquet, or CSV
- The program runs without an instrument that is offline, and connects as soon as it is back
- Instruments on several computers, a web monitor, and access for scripts and AI assistants

Read the [documentation](https://hardware-control.readthedocs.io/en/latest/), or start with
the [tutorial](https://hardware-control.readthedocs.io/en/latest/using_hardware_control.html).

## Installation

We recommend [uv](https://docs.astral.sh/uv/):

    uv init my-experiment
    cd my-experiment
    uv add hardware-control
    uv run my_program.py

Or use pip:

    pip install hardware-control

## Write programs with an AI assistant

[`SKILL.md`](https://github.com/FSIBT/hardware-control/blob/main/skills/hardware-control/SKILL.md)
teaches coding agents how to use this package, see the
[documentation](https://hardware-control.readthedocs.io/en/latest/ai_assistants.html).

## Examples

All examples run without hardware, since `--dummy` simulates the instruments:

    git clone https://github.com/FSIBT/hardware-control.git
    cd hardware-control
    uv run --extra camera examples/small_lab.py --dummy

The [example gallery](https://hardware-control.readthedocs.io/en/latest/examples.html) shows
them all.

## Tests

We use `pytest` to provide some simple tests for some of the
functionality of the package. However, to check if an instrument is
really working, one needs to have the instrument connected, which
makes testing harder. When the instruments are not available some
functionality, such as the Qt layout, can still be tested using
"--dummy" mode. In this mode instrument parameters can return a
predefined value or the result of a function.

To run the tests use:

    uv sync --extra test
    uv run pytest


## Contribution guidelines

Feel free to contribute new drivers for hardware or other changes.

We use ruff to format the code, so please format your code
accordingly. The easiest way to achieve this is to install pre-commit
and use the config file we provide:

    # cd into repo
    uvx pre-commit install

## How to cite this package

Please use the following [citation](https://doi.org/10.21105/joss.02688).

```
@article{Giesbrecht2022,
  doi = {10.21105/joss.02688},
  url = {https://doi.org/10.21105/joss.02688},
  year = {2022},
  publisher = {The Open Journal},
  volume = {7},
  number = {72},
  pages = {2688},
  author = {Grant Giesbrecht and Ariel Amsellem and Timo Bauer and Brian Mak and Brian Wynne and Zhihao Qin and Arun Persaud},
  title = {Hardware-Control: Instrument control and automation package},
  journal = {Journal of Open Source Software}
}
```

## Who do I talk to?

If you have questions, please contact Arun at apersaud@lbl.gov.

## Copyright and License

See the files COPYRIGHT and LICENSE in the top level directory
