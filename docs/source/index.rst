:html_theme.sidebar_secondary.remove:

Hardware Control
================

.. rst-class:: hc-lead

   Build a program for your experiment in Python: controls, live plots, alarms, scans, and
   saved data for all your instruments, in one window.

.. container:: hc-buttons

   .. button-ref:: get_started
      :color: primary

      Get started

   .. button-ref:: examples
      :color: primary
      :outline:

      Examples

   .. button-ref:: supported_instruments
      :color: primary
      :outline:

      Instruments

   .. button-link:: https://github.com/FSIBT/hardware-control
      :color: primary
      :outline:

      GitHub

.. figure:: /images/landing/small_lab.webp
   :figclass: hc-shot
   :alt: A program with controls for a heater, a camera picture, and two plots over time.
         The sample is too hot, so its value, the plot, and the status bar show an alarm.

   A complete program, here with an alarm since the sample is too hot. Its instruments are
   simulated: run ``examples/small_lab.py`` to try it without any hardware.


A small program
---------------

This is all of it. It sets a voltage, shows and plots a temperature, and saves the data:

.. grid:: 1 1 2 2
   :gutter: 3

   .. grid-item::
      :columns: 12 12 7 7

      .. literalinclude:: ../../examples/first_program.py
         :language: python

   .. grid-item::
      :columns: 12 12 5 5

      .. image:: /images/landing/first_program.webp
         :class: hc-shot
         :alt: The window of this program

      Save it as a file and run it with `uv <https://docs.astral.sh/uv/>`_, which
      installs everything it needs:

      .. code-block:: console

         $ uv run --with hardware-control first_program.py

      For a real project, or with pip, see :doc:`installation`.

      It starts with simulated instruments. If an instrument is offline, the program runs
      without it, and connects as soon as it is back.


Develop without the hardware
----------------------------

.. grid:: 1 1 2 2
   :gutter: 3

   .. grid-item::
      :columns: 12 12 5 5

      Every instrument can be simulated. Write and test the whole program at your desk,
      long before the hardware arrives: controls, plots, alarms, scans, and saved data work
      as with the real instruments.

      - **Faults**: an instrument goes offline, a reading drifts, a power supply trips.
        Trigger them and see how your program reacts.
      - **A world**: the simulated instruments depend on each other as in your lab. A
        heater lowers the pressure, the voltage raises a count rate and causes breakdowns.
      - **Safe**: it is for the whole program, and never mixes simulated and real
        instruments.

      See :doc:`simulation`, and run ``examples/dummy_lab.py --dummy``.

   .. grid-item::
      :columns: 12 12 7 7

      .. figure:: /images/landing/simulation.webp
         :figclass: hc-shot
         :alt: A plot of a heater current, a vacuum gauge, and a detector over time, and an
               oscilloscope trace with a breakdown. The status bar shows one fault.

         A simulated lab: after a vacuum leak, the gauge goes up and the detector down.
         Breakdowns show up in the oscilloscope trace.


What you get
------------

.. grid:: 1 2 2 4
   :gutter: 3

   .. grid-item-card:: Instruments and controls
      :img-top: /images/landing/instruments.webp
      :link: supported_instruments
      :link-type: doc

      Drivers for almost 30 instruments, and widgets that know the units and limits.

   .. grid-item-card:: Plots and data
      :img-top: /images/landing/data.webp
      :link: saving_data
      :link-type: doc

      Everything is saved from the start: SQLite, HDF5, Parquet, or CSV. A small program
      shows it later.

   .. grid-item-card:: Alarms
      :img-top: /images/landing/alarms.webp
      :link: plots_and_alarms
      :link-type: doc

      See, hear, and plot when a value leaves its range, or when an instrument is silent.

   .. grid-item-card:: Scans
      :img-top: /images/landing/scans.webp
      :link: gui/widgets/scan_widget
      :link-type: doc

      Step through the values of any setting and measure at each one.

   .. grid-item-card:: Several computers
      :img-top: /images/landing/remote.svg
      :link: remote_instruments
      :link-type: doc

      Use an instrument that is connected to a Raspberry Pi or another computer.

   .. grid-item-card:: Web monitor
      :img-top: /images/landing/web.webp
      :link: web_monitor
      :link-type: doc

      Look at your experiments from anywhere, and get a message when an alarm goes off.

   .. grid-item-card:: Command line and AI
      :img-top: /images/landing/query.svg
      :link: remote_access
      :link-type: doc

      Read and set values from scripts, or let an AI assistant do it. It is off until you
      allow it.

   .. grid-item-card:: Python inside
      :img-top: /images/landing/python.webp
      :link: gui/widgets/qtconsole
      :link-type: doc

      A Python tab in the running program: read and set your instruments, or step through
      values in a loop, without writing a button for it.


Is it for me?
-------------

.. grid:: 1 1 2 2
   :gutter: 3

   .. grid-item-card:: A good fit

      - An experiment with a few up to some dozens of instruments
      - Values that are read about every second, together with pictures and long traces
        that arrive much faster
      - You know some Python, and want your own window and not a fixed one
      - You would like to replace LabVIEW

   .. grid-item-card:: Better use something else

      - Control loops that must react within milliseconds: these belong into the hardware
      - Protection of people or equipment: use interlocks that work without a computer
      - Facilities with thousands of channels: have a look at
        `EPICS <https://epics-controls.org>`_ or `Tango <https://www.tango-controls.org>`_
      - Microscopes and other scanned measurements: `ScopeFoundry <https://scopefoundry.org>`_
        has more for them
      - Only a script without a window: the drivers work without the rest, but
        `PyMeasure <https://pymeasure.readthedocs.io>`_ and
        `QCoDeS <https://microsoft.github.io/Qcodes>`_ have more of them

      See also :doc:`similar_projects`.


Instruments
-----------

.. list-table::
   :widths: 30 70

   * - Power supplies
     - Keysight E36300, Rigol DP832, TDK-Lambda GenH, Tenma 72-2710, CAEN R14xxET and
       R803x, Spellman SL
   * - Oscilloscopes and digitizers
     - Keysight 4000X, Rigol DS1000Z, Pico Technology PicoScope
   * - Generators and timing
     - Keysight 33500B, Siglent SDG, Trinity Power TPI, Stanford Research DG535 and DG645
   * - Temperature
     - Lake Shore 224 and 372, Advantech ADAM-6015
   * - Vacuum and gas
     - Granville-Phillips 356 and 835, Stanford Research CIS, Alicat M-Series
   * - Meters, inputs, and outputs
     - Keithley 2001 and 2400, HP 34401A and 3478A, NI 9000, Advantech ADAM-6024
   * - Cameras and lasers
     - Webcams and network cameras, Vortran Stradus

Not all functions of all instruments are included. If yours is missing, a driver is a small
class with a list of its commands, see :doc:`adding_instruments`.


Who uses it
-----------

It is developed and used every day in the `Fusion Science and Ion Beam Technology program <https://atap.lbl.gov>`_
of `Lawrence Berkeley National Laboratory <https://www.lbl.gov>`_. It is free and open
source, under a BSD license.

If it helps with your research, please cite the
`paper in the Journal of Open Source Software <https://doi.org/10.21105/joss.02688>`_:

   G. Giesbrecht et al., *Hardware-Control: Instrument control and automation package*,
   Journal of Open Source Software 7 (72), 2688 (2022).

.. toctree::
   :hidden:

   get_started
   howtos
   explanations
   Reference <hardware_control>
   how_to_contribute
