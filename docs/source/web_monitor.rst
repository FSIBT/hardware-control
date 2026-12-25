Web Monitor
===========

The web monitor shows the state of your experiments in a browser: which
experiments are online, their current values, plots of the last days, and
alarms. It consists of four parts:

* ``hc_web``, a small web **server** (Flask, SQLite, passkey login) with the
  ``hc-web`` command to administrate it.
* :class:`~hardware_control.web.publisher.WebPublisher`, which sends chosen parameters
  and alarms of a running hardware-control App to the server, buffers them
  while the server cannot be reached, and shows its state in the status bar.
* :class:`~hardware_control.instruments.hc_web.HCWebServer.HCWebServer`, an instrument
  driver that **pulls** channels of the server back into an App, so that one
  experiment can log the values of another one.
* ``client.py``, a single file without dependencies that other programs can
  copy to talk to the server (see `Using the API without hardware-control`_).

.. warning::

   The server is meant for a lab network or a VPN, behind a firewall that
   already keeps the internet out. It has passkey login and API tokens, but
   it has not been hardened for exposure to the whole internet.

Install
-------

On the machine that runs the server:

.. code-block:: bash

   uv pip install "hardware-control[server]"

The ``server`` extra adds Flask, ``webauthn``, gunicorn and ``plotly`` (only
for its bundled JavaScript). A plain ``pip install hardware-control`` does not
install them, and the lab computers that only publish or pull do not need
them. The server host also gets the normal dependencies of hardware-control
(Qt, ...), which it does not use.

Configuration
-------------

The server reads a TOML file, ``/etc/hc-web/config.toml`` or the file named by
the environment variable ``HC_WEB_CONFIG``. Every ``hc-web`` command also
accepts ``--config=<file>``.

.. literalinclude:: deploy/config.example.toml
   :language: toml

Only ``origin`` and ``database`` are required. A relative ``database`` is
relative to the directory of the config file.

The file is checked when it is read. ``origin`` must be ``http://`` or
``https://`` followed by a host name (and optionally a port), without a path,
query, fragment or user name; a trailing ``/`` is removed and the host is
lower-cased. ``proxy_hops`` must be a whole number, 0 or more. Unknown
settings and values of the wrong type are refused with a message naming the
file and the setting (``hc-web`` prints it and exits with status 1). A failed
passkey login or registration is logged as a warning that shows the origin
the server expected next to the origin the browser reported, which is the
usual way to find a wrong ``origin``.

``max_body_mb``, ``max_picture_mb``, ``max_push_points`` and ``max_data_points`` limit what a
single request may send or ask for. A larger request is refused with HTTP 413.
The defaults are generous; the publisher and the plots split what is too large
by themselves.

``login_rate_limit`` limits the login and registration requests of one client
address (for IPv6 a /64 network) per minute; more get HTTP 429. If all requests
seem to come from one address, e.g. because ``proxy_hops`` is wrong, everybody
shares this limit.

.. note::

   Passkeys are bound to the hostname in ``origin``. If you change the
   hostname, every registered passkey stops working, and everyone has to be
   invited again.

Tokens and invites
------------------

Create the first administrator by creating an invite, and open the printed link
in a browser (it works once, and expires after 3 days unless you pass
``--expires``, e.g. ``--expires=12h``):

.. code-block:: bash

   hc-web invite --admin
   hc-web invite --expires=12h        # a viewer invite

On the page, register a passkey (there are no passwords). Later users are
invited the same way, or from the administrator page at ``/admin``, which also
manages users, tokens and shows warnings such as clock skew.

A login lasts 30 days. If a computer is lost or somebody forgot to log out,
press *Log out everywhere* next to the user on the administrator page. It ends
all sessions of that user at once; the passkeys still work. To take away the
access for good, delete the user. A token is stopped with *Revoke*.

Programs use API tokens. A token belongs to one **experiment**, whose name is
chosen when the token is created (1 to 64 characters of ``A-Z a-z 0-9 _ . -``):

.. code-block:: bash

   hc-web token create B "beamline PC"            # may write channels of B
   hc-web token create B viewer --read-only       # may only read
   hc-web token list
   hc-web token revoke 3                          # stops working, row stays
   hc-web token delete 3                          # removes the row for good
   hc-web experiment delete B --yes               # B with all its data and tokens

The token is printed once and only a salted hash is stored. A token may write
only the channels of its own experiment, but **any token, also a read-only
one, can read the channels of all experiments**. The same is true for
everyone with a login. If two groups must not see the data of each other, run
one server for each.

Run the server
--------------

For a quick test, ``hc-web serve --port=5000`` starts the Flask development
server. For real use, run gunicorn behind a reverse proxy that provides TLS.
gunicorn only listens on the local machine:

.. code-block:: bash

   HC_WEB_CONFIG=/etc/hc-web/config.toml \
       gunicorn --worker-class gthread --workers 2 --threads 8 \
           --bind 127.0.0.1:8000 'hc_web.app:create_app()'

Keep the threads (``gthread``): with the default workers of gunicorn, a CSV
download that takes longer than 30 s is cut off, and two downloads at a time
block the server for everybody else.

As a service, use this systemd unit (adjust the paths):

.. literalinclude:: deploy/hc-web.service
   :language: ini

The database holds the key that signs the session cookies, so the server
creates it readable by its owner only (mode 0600), and the unit sets
``UMask=0077`` for the files it writes.

Apache terminates TLS and forwards requests to gunicorn. Apache needs
``ProxyPreserveHost On`` and has to say that the original request was
``https``:

.. literalinclude:: deploy/hc-web.apache.conf
   :language: apache

The server wraps Flask in ``ProxyFix``, so that it believes the
``X-Forwarded-For``, ``-Proto`` and ``-Host`` headers of that one proxy. The
option ``proxy_hops`` of the config file sets how many proxies are trusted
(default 1; 0 if clients reach gunicorn directly, never trust headers from
clients you do not control).

Certificates
~~~~~~~~~~~~

If the server is only reachable inside the lab, Let's Encrypt cannot reach it
with its usual HTTP check, but it can verify the domain with a DNS challenge,
for example:

.. code-block:: bash

   sudo certbot certonly --manual --preferred-challenges dns -d monitor.example.org

A DNS plugin of certbot for your DNS provider lets the renewal run without
you. The certificate files go into the two ``SSLCertificate`` lines of the
Apache configuration. Remember that the passkeys depend on the hostname.

Clocks and retention
~~~~~~~~~~~~~~~~~~~~

All machines (the server and every computer that publishes) need accurate
clocks, e.g. with NTP. Points keep the time of the publisher. The server only
warns on the administrator page if a publisher's clock differs by more than
5 s, and does not correct the data. A push that contains a time more than 60 s
(or one push interval, if that is longer) ahead of the server's clock is
rejected with HTTP 400, because it cannot be right. A
:class:`~hardware_control.web.publisher.WebPublisher` keeps such data and sends
it once the clock is right again. Rows whose time is in the future even then
were recorded with the wrong clock and are dropped with a warning in the log.

Data older than ``retention_days`` (7 by default) is deleted, at most once an
hour while data arrives. ``hc-web cleanup`` does it right away, and
``hc-web status`` shows how much is stored.

What the pages show
-------------------

.. image:: /images/web_overview.webp
   :class: hc-shot
   :alt: Cards of three experiments with their values. One has a red border and an active alarm.

.. image:: /images/web_experiment.webp
   :class: hc-shot
   :width: 75%
   :alt: The page of an experiment with a camera picture and plots of the last hours

* **Overview**: a card per experiment with online or offline state, when it
  was last heard from, its current values and latched alarms, and a banner for the
  latched alarms of the experiments that are online. The button *Enable notifications* asks the browser for
  permission to show desktop notifications for new alarms and for experiments
  that go offline. They are only shown while a page of the monitor is open.
* **Experiment**: plots of the last days with zoom and pan. Times when the
  experiment was offline are shaded. State channels show their values as text.

An experiment is online as long as it keeps sending: it is shown as offline
after three times the push interval of the publisher without a push **arriving
at the server**, or at once when the App says that it is shutting down. This
is judged on the clock of the server, so a publisher with a wrong clock is
still shown as online (and gets a warning), and a push can never keep an
experiment online by claiming a time in the future. The data of the time
when it was offline is shown as unknown, never as a line. The values on the
overview card of an offline experiment are shown as *unknown* too; the last
known value is only in the tooltip. Likewise the publisher sends *unknown*
for the parameters of an instrument that the App has marked as offline
(``ONLINE`` is ``False``), instead of the last value it read, unless the App
runs in dummy mode.

Publish from an App
-------------------

A :class:`~hardware_control.web.publisher.WebPublisher` sends the parameters you choose
to the server, every ``interval`` seconds (default 10), together with the
alarms of the App. Use a write token of the experiment:

.. code-block:: python

   from hardware_control.web import WebPublisher, WebPublisherIndicator

   publisher = WebPublisher(app, "https://monitor.example.org", token, interval=10)
   app.set_name("psu", "VOLTAGE", "High voltage")  # also for the web pages
   publisher.publish("psu", "VOLTAGE", channel="hv")
   publisher.publish("gauge", "PRESSURE")  # channel "gauge_PRESSURE"
   publisher.publish("mw", "ON", channel="mw_on", label="Microwave")
   publisher.start()
   # in a main window, show the state in the status bar
   self.add_to_status_bar(WebPublisherIndicator(publisher))

* The web pages show the name from ``App.set_name()`` and the unit that the App
  knows, also if you change them while the publisher runs. ``label=`` and
  ``unit=`` choose something else for the web pages only.
* A channel is ``sampled`` (a number) or ``state`` (a text such as ``on`` or
  ``<5V``). By default, parameters that the driver declares as text or as
  True/False are a state. Use ``kind="state"`` for others, for example a text in
  a virtual instrument, or if a hook of yours changes a number to a text.
  Both are sent at every interval; the server stores a state only
  when it changes, or when the experiment was offline in between, so that the
  state is known again right after a gap. Values that are not numbers in a
  sampled channel, ``nan`` and ``None`` are unknown.
* The server does not convert units. Convert in your own code (see below).
* The publisher stops when the App quits, after a last push that tells the
  server that the shutdown is clean. You can also call ``publisher.stop()``.
* While the server cannot be reached, the data is kept in a backlog file for up
  to 7 days and sent later, oldest first. The file is in the user data
  directory, under ``web_backlog``, and is named after the server URL and the
  id of the token (never the secret), not after the App, so a restarted App
  sends what was left. Pass ``backlog_file=`` to choose another file. Only one
  program at a time can use it. The indicator reads *Web ✓* (green), *Web:
  buffering N* (orange) or *Web: error* (red, hover for the reason, e.g. a
  refused token).
* Only one App can publish an experiment. If a second one starts while the
  first one is live, the server answers HTTP 409 and the second shows *Web:
  error*. Use a token of another experiment for it. If the first one stops, the
  second takes over; what it recorded before that is dropped.
* A channel that you no longer publish (or publish under another name) ends
  with an unknown value once the new version of your program runs. Its old data
  stays on the server.
* Network problems are logged as warnings. They never raise an exception into
  the program or open a dialog.

Pictures
~~~~~~~~

The pages can show the newest picture of a camera, or of any other
stream with pictures (see :meth:`~hardware_control.base.App.App.on_data`):

.. code-block:: python

   app.add_instrument(hc.instruments.Camera("camera", 0))
   publisher.publish_picture("camera", "IMAGE", label="Target chamber", interval=60)

The server keeps only the newest picture and shows how old it is; there is no
history. It is made smaller, to at most 1600 pixels, and sent as a JPEG. Values
that are not 8 bit are scaled from black for the smallest to white for the largest
one. Everybody who can log in, and every token, can see the pictures.

To keep pictures, save them on your computer with ``save_every()``.

Derived values
~~~~~~~~~~~~~~

A derived value, for example an indicator that is on when the microwave is on,
the high voltage is above 30 kV and the pressure is above 1 mTorr, is
calculated in your program and published through a virtual instrument:

.. code-block:: python

   import math
   from PyQt6.QtCore import QTimer

   self.app.add_virtual_instrument("derived", ["hv_kV", "plasma_on"])
   publisher.publish("derived", "hv_kV", unit="kV", label="HV")
   publisher.publish("derived", "plasma_on", kind="state", label="Plasma on")

   def update_derived():
       try:
           mw_on = self.app.get_instrument_parameter("mw", "ON")
           hv = float(self.app.get_instrument_parameter("psu", "VOLTAGE")) / 1000
           pressure = float(self.app.get_instrument_parameter("gauge", "PRESSURE")) * 1000
       except (TypeError, ValueError):
           hv = pressure = math.nan  # an input that is not available
       if math.isnan(hv) or math.isnan(pressure):
           on = "nan"  # unknown
       else:
           on = mw_on and hv > 30 and pressure > 1
       self.app.update_virtual_instrument_parameter("derived", "hv_kV", hv)
       self.app.update_virtual_instrument_parameter("derived", "plasma_on", on)

   self.derived_timer = QTimer(self)
   self.derived_timer.timeout.connect(update_derived)
   self.derived_timer.start(1000)

(The instrument and parameter names are examples; the virtual instrument has to
be added before it is published.)

Pull channels into an App
-------------------------

The driver :class:`~hardware_control.instruments.hc_web.HCWebServer.HCWebServer` reads
channels of any experiment from the server. A read token is enough:

.. code-block:: python

   import hardware_control as hc

   server = hc.instruments.HCWebServer(
       "server_B",
       "https://monitor.example.org",
       read_token,
       ["B/ng_on", "B/hv"],  # experiment/channel
       poll_interval=60,
   )
   app.add_instrument(server)

   dataset = hc.Dataset("from_B", app)
   dataset.track_instrument("server_B", "B_ng_on")
   dataset.track_instrument("server_B", "B_hv")
   dataset.start_updates(60)
   dataset.start_autosave(filename="from_B")
   app.add_dataset(dataset)

``"B/ng_on"`` becomes the parameter ``B_ng_on``. Pass a dict
``{"ng_on": "B/ng_on"}`` to choose the parameter names. The parameter
``B_online`` is ``True`` if the experiment is sending data, and ``False`` if not
or if the server cannot be reached.

A sampled channel gives numbers and a state gives text, so ``True`` of the other
experiment arrives as the text ``"True"``. Units are the ones of the server.
Unknown values (the experiment is offline, the channel has no value, the server
cannot be reached) are ``math.nan``, or the text ``"nan"`` for a state. Test for it
with ``math.isnan()``: a comparison such as ``value > 30`` is ``False`` for an
unknown value. The command ``refresh`` polls right away.

The driver also keeps everything it receives, including state changes and the
times when the experiment was offline, in a history file (by default in the
user data directory, under ``web_history``). Read it with
:class:`~hardware_control.web.history.ChannelHistory`:

.. code-block:: python

   import time

   history = server.history
   frame = history.to_pandas("B/hv", start=time.time() - 3600)  # time, value
   points = history.points("B/ng_on")  # [(t, "1"), ...]
   gaps = history.gaps("B")  # [(start, end or None), ...]

``to_pandas`` adds a row with an unknown value at the start of each gap, so a
plot of the frame breaks there.

.. warning::

   * Pulled values can be up to one ``poll_interval`` old. **Do not use them as
     interlocks** or for anything where a late value is dangerous.
   * The driver polls from the thread of its adapter. If the server hangs, the
     connection check of the driver can be delayed by up to the timeout of the
     client (10 s) and so can other work of that thread.
   * In dummy mode an App does not contact any hardware, and this driver then
     only returns unknown values.

Using the API without hardware-control
--------------------------------------

Everything is plain JSON over HTTPS, with a token in the ``Authorization``
header. A minimal push, with a write token:

.. code-block:: bash

   URL=https://monitor.example.org
   TOKEN=<token>
   curl -H "Authorization: Bearer $TOKEN" \
        -d '{"points": [{"channel": "temp", "t": 1762200000, "v": 21.5}]}' \
        $URL/api/v1/push

``t`` is unix time in seconds and an unknown value is ``null``. Only ``points``
is required: unknown channels are created as numeric (``sampled``) channels,
and every push is also a heartbeat. Without an ``interval`` the server expects
a push every 60 s and shows the experiment as offline after three times that.
Times more than 60 s ahead of the server's clock are rejected with 400, and
so is an ``interval`` above 86400 s or a body nested too deeply to parse.

The answer is ``{"ok": true, "now": <time of the server>}``, or an error with
a JSON body ``{"error": "<reason>"}``:

* 400 for a malformed body, with ``"permanent": true`` in the answer. Without
  it only a time was ahead of the server's clock, and the same push can be
  accepted later.
* 401 for a missing or unknown token, 403 for a read-only token.
* 409 if an App publishes the same experiment (use an experiment of its own
  for scripts). ``active`` in the answer is the time from which to which the
  server heard the App.
* 413 for a body larger than ``max_body_mb`` (16 MiB) or with more than
  ``max_push_points`` (100,000) points, ticks and events. Send it in parts.

The endpoints (``/api/v1/``), for tokens of any scope except where noted:

* ``POST /push``: write token. Besides ``points``, the body may contain
  ``channels`` (``name``, ``kind`` ``sampled`` or ``state``, ``unit``,
  ``label``, and ``"active": false`` for one that is no longer published),
  ``run``, ``sent_at``, ``interval``, ``ticks``, ``events``,
  ``latched`` and ``shutdown``, which the App publisher uses.
* ``POST /pictures/<name>[?label=<text>&age=<seconds>]``: write token. The body
  is a PNG or JPEG file, which replaces the picture with this name. Other files
  are refused with 400 and pictures above ``max_picture_mb`` (10 MiB) with 413. An
  experiment can have up to 20 pictures. ``age`` is how many seconds ago the
  picture was taken. With curl: ``curl -H "Authorization: Bearer $TOKEN"
  --data-binary @beam.jpg $URL/api/v1/pictures/beam``
* ``GET /pictures/<experiment>/<name>``: the newest picture.
* ``GET /data?channels=B/hv,B/ng_on&since=<t>[&until=<t>]``: points, periods
  when the experiment was offline (``gaps``) and the online state. An answer
  with more than ``max_data_points`` (500,000) points is refused with 413: ask
  for a shorter time or fewer channels.
* ``GET /data.csv?channels=...&since=<t>``: the same points as a CSV download,
  of any size. ``experiment=<name>`` instead of ``channels`` gives all channels
  of an experiment.
* ``GET /status``: online state, newest values, latched alarms and the names of
  the pictures of all experiments.
* ``GET /events?since=<t>[&after_id=<n>]``: alarm events, each with an ``id``.
  The ids grow in the order the events reach the server. To follow the events
  without missing late ones, remember ``last_id`` of the answer and ask for
  ``after_id=<last_id>`` next time (the overview page does this for its
  notifications).

A logged-in browser session may use the ``GET`` endpoints without a token.
Channel and experiment names use ``A-Z a-z 0-9 _ . -`` (up to 64 characters).

To use the same code as hardware-control from your own project, copy the one
file ``src/hc_web/client.py`` next to your script. It only uses the standard
library:

.. code-block:: python

   import time
   from client import WebClient, WebClientError

   web = WebClient("https://monitor.example.org", token)
   try:
       web.send([("temp", time.time(), 21.5), ("humidity", time.time(), None)])
   except WebClientError as e:
       print("push failed:", e, "status:", e.status)  # status None: no answer
   web.data(["B/temp"], since=time.time() - 3600)  # needs a read token or a write token
   web.status()
   web.send_picture("beam", open("beam.jpg", "rb").read(), label="Beam")

``examples/web_client_standalone.py`` is a complete script that only imports
that file. It runs from the repository as it is; in your own project, copy
``client.py`` next to it.

Demo
----

``examples/web_monitor_demo.py`` publishes two channels (a voltage and a
state) and pulls them back through an ``HCWebServer``. Use a config file with
``origin = "http://localhost:5000"`` and ``secure_cookies = false``, create an
experiment token, start a server, and run:

.. code-block:: bash

   export HC_WEB_CONFIG=config.toml
   hc-web token create demo "demo app" > token
   hc-web serve --port=5000 &
   python examples/web_monitor_demo.py --dummy --url=http://localhost:5000 \
       --token="$(cat token)" --alarm-after=60

After a minute the voltage goes over its limit, an alarm fires and the
overview page shows the banner. See ``--help`` for ``--interval`` and
``--seconds`` (quit after that long).

Reference
---------

.. autoclass:: hardware_control.web.WebPublisher
   :members: publish, start, stop, status_changed

.. autoclass:: hardware_control.web.WebPublisherIndicator
   :members:

.. autoclass:: hardware_control.web.WebClient
   :members:
