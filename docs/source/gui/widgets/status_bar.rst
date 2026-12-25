Status bar
==========

.. image:: /images/widgets/status_bar.png
   :width: 700

Small widgets that show in the status bar how the program and its instruments are
doing. A click on one shows more, for example a list of the alarms with a button to clear
each one. An alarm that is cleared goes off again if its condition is still met.

.. code-block:: python

   from hardware_control.gui.widgets import (
       AlarmButton,
       HealthButton,
       InstrumentsButton,
       SavingButton,
       ScanButton,
       StatusButton,
       StatusValue,
   )

   # in a class based on HCMainWindow
   self.add_to_status_bar(StatusValue(self.app, "gauge", "PRESSURE"))
   self.add_to_status_bar(AlarmButton(self.app))
   self.add_to_status_bar(InstrumentsButton(self.app))
   self.add_to_status_bar(SavingButton(self.app))
   self.add_to_status_bar(ScanButton(self.scan_widget))
   self.add_to_status_bar(HealthButton(self.app))

Any other Qt widget works too. For a button of your own, use ``StatusButton``: a dot in one
of four colors, a short text, and a tooltip that a click also shows.

.. code-block:: python

   pump = StatusButton("Pump")
   self.add_to_status_bar(pump)


   def show_pump(on):
       if on:
           pump.set_state("ok", "Pump on")
       else:
           pump.set_state("error", "Pump off", "Check the cooling water")


   self.app.on_change("pump", "ON", show_pump)

Try it with ``python examples/status_bar.py``.

hardware_control.gui.widgets.status_bar module
----------------------------------------------

.. automodule:: hardware_control.gui.widgets.status_bar
   :members:
   :show-inheritance:

hardware_control.base.status_button module
------------------------------------------

.. automodule:: hardware_control.base.status_button
   :members:
   :show-inheritance:
