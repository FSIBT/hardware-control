Interactive Python
==================

.. image:: /images/widgets/qtconsole.png
   :width: 700

A tab with Python in the running program, to look at values, try something, or write a
short script for today's measurement.

.. code-block:: python

   # in a class based on HCMainWindow
   self.tabs.addTab(hc.gui.Qtconsole(self.app), "Python")

Each instrument has its own name there, and the Tab key completes parameters and commands:

.. code-block:: python

   psu  # a table with all values
   psu.CH1_V  # the last known value
   psu.CH1_V_SET = 5  # set a value
   psu.CLEAR()  # call a command
   hc["my psu"]  # for names that Python does not allow

   data["main"]  # a dataset as a pandas table
   plot("main")  # a dataset in a new window

   help_hc()  # the names that can be used
   help_hc(psu)  # units, limits, and commands

   sim.trigger("psu", "offline")  # a fault, in dummy mode

Hooks, limits, and types apply as everywhere else in the program. If the instrument does
not take a value, the reason is shown in red, and a misspelled parameter is an error.

In dummy mode, ``sim`` triggers and clears faults of the simulated instruments, see
:doc:`/simulation`.

.. code-block:: python

   for voltage in range(10):
       psu.CH1_V_SET = voltage
       wait(2)
       print(voltage, psu.CH1_V)

Use ``wait`` and not ``time.sleep`` here: the code runs in the same thread as the windows,
and ``time.sleep`` stops all of them. Ctrl+C stops a loop that waits.

A variable of your own is never replaced by an instrument with the same name; the
instrument is then still available with ``hc["name"]``.

Try it with ``python examples/interactive_python.py --dummy``.

qtconsole
---------

.. automodule:: hardware_control.gui.widgets.qtconsole
   :members:
   :show-inheritance:

interactive
-----------

The names in the tab. They do not need the console, so a program of your own can use them
as well.

.. automodule:: hardware_control.gui.widgets.interactive
   :members:
   :show-inheritance:
