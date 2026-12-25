# Pictures and Traces

A picture from a camera or a long trace from an oscilloscope is too large to be read every
second and stored like a voltage. For this, a driver can have *streams*: each array goes
directly to your functions, and these decide what happens with it. It is not stored in the
App, in datasets, or in the history.

## Show and Save Pictures

`Camera` is a driver for webcams and network cameras, and `ImageWidget` shows the pictures
of any instrument with a stream:

```python
app.add_instrument(hc.instruments.Camera("camera", 0))  # pip install hardware-control[camera]
view = hc.gui.ImageWidget(app, "camera")
```

![ImageWidget](images/widgets/image.png)

It only reads pictures while it is visible. `save_every` saves one now and then, or with 0 s
every array:

```python
app.on_data("camera", "IMAGE", hc.save_every("pictures", 60), in_thread=True)
```

Pictures are saved as PNG files, and everything else, such as traces, as `.npy` files for
`numpy.load`. Both are without a loss. Old files are never deleted, so watch the space on
your disk.

## Use a Stream

```python
app.on_data("camera", "IMAGE", show_image)
app.on_data("scope", "TRACE", save_trace, mode="every", in_thread=True)
```

`app.list_streams("camera")` gives the names of the streams. There are two modes for a
function that is slower than the instrument:

- `mode="latest"` (the default): the function gets the newest array, the ones before are
  dropped. Use this for a live picture. The number of dropped arrays is shown in the
  `HealthWidget`.
- `mode="every"`: nothing is dropped, and the instrument waits for the function. During
  this time its other values are not updated. At most two arrays wait at any time, change
  this with `max_waiting`.

The function runs in the GUI thread, so it can use widgets but must be fast. With
`in_thread=True` it runs in its own thread, for example to save a file. It must then not
use any widgets. If the program is closed, everything that still waits is saved first.

Several functions can use the same stream, for example one for a live picture and one that
saves. They share the same memory, so the array cannot be changed; use `data.copy()` if you
need to. `app.on_data` returns an object, its `stop()` ends the calls.

## Reduce the Data Where It Is Measured

An instrument on another computer is used in the same way. But a trace of 1 GB takes about
10 s in a normal network. A function in the program of the instrument can save the full
data there, and send only a part of it:

```python
import time

import numpy as np
import hardware_control as hc

scope = MyScope("scope", "192.168.0.10")


def save_and_reduce(trace):
    np.save(f"/data/trace_{time.time():.0f}.npy", trace)
    return trace[::1000]


scope.on_data("TRACE", save_and_reduce)
hc.ZMQSingleInstrument(scope, "192.168.0.20:5000")
```

What the function returns is sent on: a smaller array, or something else, such as the name of
the file. With `None` nothing is sent.

## Add a Stream to a Driver

If the instrument is asked for each array, give `add_stream` a function that returns the
next one, or `None` if there is none yet:

```python
class Camera(hc.Instrument):
    def __init__(self, name, address):
        super().__init__(name, address)
        self.add_stream("IMAGE", self.read_image, dummy_return=test_picture)
```

It is only called while the camera is online and something uses the stream. Values are read
and set between two pictures, so the function must not wait for long. `interval` is the
shortest time between two calls, by default 0.01 s.

If a command starts a measurement, send the result with `send_stream`:

```python
        self.add_stream("TRACE")
        self.add_command("ACQUIRE", self.acquire)

    def acquire(self):
        self.send_stream("TRACE", self.read_trace())
```

`send_stream` can also be called from another thread, for example in a callback of the
library of a camera. The array is not copied. Create a new one each time, or send a copy.
`self.is_stream_used("TRACE")` is `False` if nothing needs the data.
