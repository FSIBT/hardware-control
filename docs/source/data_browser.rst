Looking at saved data
=====================

.. image:: /images/data_browser.png
   :width: 700

``hc-data-browser`` shows the files that a dataset has saved. It does not need the program
that recorded them, and no instruments:

.. code-block:: bash

   hc-data-browser oven.sqlite
   hc-data-browser ~/data/2026        # all files in a directory

* Each dataset has its own tab. Files that ``new_file="daily"`` has written are put together
  in one tab.
* Select the lines on the left. If they have two different units, the second one gets its own
  axis on the right.
* Zoom and move with the toolbar, as in every plot. A plot of many rows shows the smallest
  and largest value of each short time, and every single value once you zoom in.
* ``Ctrl+E`` saves the visible lines and times as a CSV file.
* All :doc:`formats <saving_data>` can be opened. Files are only read, also while a program
  still writes to them; new rows show up by themselves. ``F5`` looks for new files, for
  example after midnight.
* If a file cannot be opened, for example because it is damaged, the button at the bottom
  right shows the reason.

The tab "Python" has the same names as the
:doc:`interactive tab of a program <gui/widgets/qtconsole>`:

.. code-block:: python

   data  # all open files
   table = data["oven"]  # as a pandas table
   table["heater:V"].max()
   plot("oven")  # in a new window

To see the data that a program keeps by itself, also without autosave, open its history. On
Linux this is ``~/.local/share/hardware-control/history/<program name>``.

hardware_control.gui.data_browser module
----------------------------------------

.. automodule:: hardware_control.gui.data_browser
   :members: DataBrowser, DataTab
   :show-inheritance:
