# Similar Projects

There are many good programs for controlling a laboratory. If Hardware Control doesn't fit
your experiment, one of these might.

**Python, with a window**

- [ScopeFoundry](https://scopefoundry.org): for custom experiments, often microscopes and
  other scanned measurements. You write small plugins for hardware and measurements, and
  the program creates the controls for them
- [PyMoDAQ](https://pymodaq.cnrs.fr): modular data acquisition with ready-made programs
  for scans of motors and detectors
- [qudi](https://github.com/Ulm-IQO/qudi-iqo-modules): modules for quantum optics,
  especially confocal microscopy and color centers
- [labscript suite](https://labscriptsuite.org): experiments that are timed by hardware,
  common for cold atoms

**Python, mostly scripts**

- [PyMeasure](https://pymeasure.readthedocs.io): a large collection of instrument
  drivers, and a simple window for a measurement
- [QCoDeS](https://microsoft.github.io/Qcodes): drivers and data for quantum devices,
  often used from notebooks
- [Bluesky](https://blueskyproject.io): plans for scans and their data, used at
  synchrotrons

**Large facilities**

- [EPICS](https://epics-controls.org): the control system of many accelerators, with
  [PyDM](https://github.com/slaclab/pydm) for windows in Python
- [Tango](https://www.tango-controls.org): a control system of many synchrotrons, with
  [Taurus](https://taurus-scada.org) for windows in Python

**Protocols between programs**

- [SECoP](https://sampleenvironment.github.io/secop-site): describes sample environment
  equipment, with [Frappy](https://github.com/SampleEnvironment/frappy) for Python
- [LECO](https://github.com/pymeasure/leco-protocol): connects instruments and programs
  on different computers

A longer list is the
[Python lab automation landscape](https://github.com/pymeasure/python-lab-automation-landscape).
