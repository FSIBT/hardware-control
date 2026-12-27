Instruments on Another Computer
===============================

An instrument can be connected to another computer than the one with your App, for example
a Raspberry Pi next to the experiment. Run a small program there:

.. code-block:: python

   import hardware_control as hc

   flow = hc.instruments.Alicat_M_Series("alicat", "192.168.0.15")
   hc.ZMQSingleInstrument(flow, "0.0.0.0:4444")

``0.0.0.0`` accepts connections on all network interfaces. In the App, use the address
of that computer. The name of the instrument must be the same:

.. code-block:: python

   app.add_remote_instrument("alicat", "192.168.0.20:4444")

From then on the instrument works like all others. The directory
``examples/remote_instrument`` has a complete example. Both computers need the same main
version of hardware-control.

Restarts and Crashes
--------------------

The two programs can be started in any order and restarted at any time:

* The instrument is offline until the remote program runs. If the program ends or
  crashes, it is offline within a moment, or after about 10 s if the network was
  disconnected. The App connects again by itself.
* If the App crashes, the remote program keeps the instrument as it is and waits. Start
  the App again and it connects.
* When the App is closed normally, the remote program finishes the last requests and
  ends too. With ``keep_running=True`` it waits for the next App instead:

  .. code-block:: python

     hc.ZMQSingleInstrument(flow, "0.0.0.0:4444", keep_running=True)

Only one App can use the instrument. If a second one connects, the first one shows the
instrument as offline and logs the reason. It gets the instrument back when the second
one is closed or crashed, if the remote program uses ``keep_running=True``.

Use a Token
-----------

Without a token, anyone who can reach the address can control the instrument. This is
fine on a private network that only you use. Otherwise, set the same token in both
programs. Then only an App with this token can connect, and everything that is sent is
encrypted. The token itself is never sent.

Create a random one, once:

.. code-block:: bash

   python -c "import secrets; print(secrets.token_urlsafe())"

and use it on both sides:

.. code-block:: python

   # on the remote computer
   hc.ZMQSingleInstrument(flow, "0.0.0.0:4444", token=token)

   # in the App
   app.add_remote_instrument("alicat", "192.168.0.20:4444", token=token)

You can write the token into the programs, but not if other people can read them, for
example in a public repository. In that case read it from a file or an environment variable:

.. code-block:: python

   token = os.environ["ALICAT_TOKEN"]

If the tokens are different, or only one side has one, the instrument stays offline and
the log of the App tells you why.

Dummy Mode
----------

With ``dummy=True`` the remote program runs the instrument in dummy mode, with its
simulator, as an App in dummy mode does:

.. code-block:: python

   import sys

   hc.ZMQSingleInstrument(flow, "0.0.0.0:4444", dummy="--dummy" in sys.argv)

An App only uses a remote instrument that runs in the same mode as itself. So an App in
dummy mode never controls real hardware in another program, and a real App never relies
on a simulated instrument. Otherwise the instrument stays offline, the log of the App
tells you why, and the Health tab shows "dummy mode differs". Restart the remote program
in the right mode, and the App connects within a few seconds. A remote program of version
5.0 does not know dummy mode, and counts as not in dummy mode.

``app.simulation`` works for a remote instrument in dummy mode as for the other
instruments: its faults, settings and state are sent to the remote program. The App
waits up to 2 s for the answer. If the remote program is busy for longer, for example in
a slow command, the request fails, and requests to it fail at once for the next 10 s.
Lists of faults, e.g. in the fault tab, leave such a program out meanwhile.
Only ``app.simulation.use()``, which needs a class of your program, does not work for a
remote instrument. The faults belong to the App: when another App connects, the remote
program clears them.

A world (see :doc:`simulation`) sends its values to a remote instrument as well, in one
message for each step. The remote program forgets them, too, when another App connects.
