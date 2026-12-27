# Simulation and dummy mode

A program can run without its instruments: in dummy mode every instrument is simulated.
The widgets, plots, alarms, scans, and saved data work as with the real instruments, so you
can write and test a whole program at your desk, show it to others, and try what it does
when something goes wrong, long before the hardware arrives.

Start a program in dummy mode with `--dummy`, if it reads the command line as the examples
do, or with `HCMainWindow(dummy=True)`:

```console
$ python examples/dummy_lab.py --dummy
```

![dummy_lab.py](images/examples/dummy_lab.webp){.hc-shot width=700px}

Here a world couples the simulated instruments: the getter heater lowers the pressure, the
detector counts more at high voltage and less in bad vacuum, and breakdowns show up in the
traces of the oscilloscope. Then a vacuum leak was triggered in the Simulation tab: the gauge
goes up, and the detector goes down.

## What a simulated instrument does

- A value that is set is read back as it was set, e.g. a setpoint or a switch.
- A reading returns what the driver gives as `dummy_return`, e.g. a value that ramps to its
  setpoint, with some noise.
- Some drivers have a simulator that behaves like the real instrument: the CAEN power
  supplies ramp, trip at their current limit and can be killed, the ADAM-6024 reads back its
  outputs through the connections you choose, and the PicoScope shows traces with
  breakdowns.

The reply goes through the same code as a real reply, so dummy mode also tests the parsing
of the driver. "Dummy" in the status bar shows that the program runs in dummy mode, and
how many faults are active.

## Safe by design

- Dummy mode is for the whole program. A program in dummy mode never controls real
  hardware, and a real program never relies on a simulated instrument.
- An instrument in another program (see [](remote_instruments.rst)) must run in the same
  mode, otherwise it stays offline and the Health tab says why. Start it in dummy mode with
  `hc.ZMQSingleInstrument(instrument, address, dummy=True)`.
- Faults, simulator settings, and worlds only work in dummy mode. A program that is not in
  dummy mode refuses them.
- AI assistants can trigger faults in dummy mode, but only with full remote access, which
  you allow yourself, see [](remote_access.rst).

## Faults

Every instrument has these faults in dummy mode:

| Fault            | What happens                                     |
|------------------|--------------------------------------------------|
| `offline`        | The instrument does not connect.                 |
| `not_responding` | The instrument is connected but answers nothing. |
| `frozen`         | A reading stays at its last value.               |
| `offset`         | A reading is off by a value.                     |
| `drift`          | A reading drifts away by a rate per second.      |
| `refuse_set`     | The instrument refuses a value.                  |

A simulator adds the faults of its instrument, e.g. `over_current`, `slow_ramp`, and `kill`
for a channel of a CAEN power supply, or `breakdown` for a channel of a PicoScope. A world
adds its own faults, as those of the instrument "world".

Trigger and clear them where it suits you:

- In the Simulation tab, or in its window, which a click on "Dummy" in the status bar
  opens in any program:

  ```python
  if self.app.dummy:
      tabs.addTab(hc.gui.SimulationWidget(self.app), "Simulation")
  ```

  ![SimulationWidget](images/widgets/simulation.png){.hc-shot width=700px}

- In the Python tab (see [](gui/widgets/qtconsole.rst)) as `sim`, or in your code as
  `app.simulation`:

  ```python
  fault = sim.trigger("sensor", "drift", parameter="CHA_READ_TEMP", rate=0.5)
  sim["caen"].kill(channel=0)  # the same, with completion of the faults
  sim.active()  # the active faults
  sim.clear(fault)  # or sim.clear() for all of them
  sim.state("caen")  # the inner state of a simulator
  sim.settings("caen", trip_time=2)  # change a setting of a simulator
  sim.use("caen", CaenSimulator, trip_time=5)  # a new simulator for an instrument
  ```

- From the command line with `hc-query faults`, `hc-query trigger ...`, and
  `hc-query clear`, or from an AI assistant, see [](remote_access.rst).

This is how you check that your alarms go off, that a scan stops when an instrument is
offline, and that your program shows a tripped channel.

## A world: instruments that depend on each other

In a real lab the instruments are coupled: a heater changes a pressure, a voltage changes a
count rate. A world describes this, so that the simulated instruments react to each other
as the real ones do. Every 0.1 s the program asks the world what its targets read, and sends
these values to the instruments, also to those in other programs.

```python
import math

from hardware_control.simulation import Fault, Lag, World


def pressure_from_current(current):
    """The pressure in mbar while the getter is heated with current A."""
    return 1e-8 * (1 + 50 * current**2)


def gauge_voltage(pressure):
    """The output of the gauge in V for a pressure in mbar, 1 V per decade."""
    return 10 + math.log10(max(pressure, 1e-10))


class LabWorld(World):
    faults = {"vacuum_leak": Fault("air leaks into the vacuum", mbar=float)}

    def __init__(self, app):
        super().__init__(app)
        self.leak = 0.0
        # the heater current is its setpoint while it is on
        self.compute(
            ("heater", "CH1_I_OUT"),
            lambda on, current: current if on else 0.0,
            inputs=[("heater", "CH1_ENABLE"), ("heater", "CH1_I_SET")],
        )
        # the gauge follows the heater current slowly, and a leak at once
        self.follow(
            ("heater", "CH1_I_OUT"),
            ("adam", "CH1_READ_VOLTAGE"),
            Lag(30),
            scale=lambda current: gauge_voltage(
                pressure_from_current(current) + self.leak
            ),
        )
        # breakdowns are more frequent at high voltage
        self.events(
            ("scope", "breakdown"),
            rate=lambda hv: 0.01 * (hv / 1000) ** 4,
            inputs=[("hv", "CH0_V_OUT")],
            parameters={"channel": 0},
        )

    def start_vacuum_leak(self, fault_id, now, mbar):
        self.leak += mbar

    def stop_vacuum_leak(self, fault_id, now, mbar):
        self.leak -= mbar


# in your window, after the instruments are added
if self.app.dummy:
    self.app.simulation.world = LabWorld(self.app)
```

- `follow(source, target, block, scale)`: the target reads the source, through a block,
  e.g. `Ramp(1000)` (1000 per second) or `Lag(30)` (30 s time constant), and then `scale`.
- `compute(target, function, inputs)`: the target reads the function of the inputs.
- `events(fault, rate, inputs, parameters)`: triggers a fault at random times, at a rate
  per second that can depend on the inputs. With a seed, e.g. `super().__init__(app, seed=1)`,
  and a `ManualClock` (see below) they are the same in each run.
- `faults` with `start_<name>` and `stop_<name>`: faults of the world, e.g. a leak.
- `state()`: the inner state, shown in the Simulation tab.
- Override `values(now)` for anything else, and add to `super().values(now)`.

Things to know:

- The inputs are the values the program has: the value read, or for a parameter that is
  only set, the value set. So the program must read the inputs, e.g. in a widget, a
  dataset, or with `on_change`. Until an input has a value, the target reads its own
  simulated value.
- The values are in the units of the instrument, as a reply of the instrument would be.
  They go through the reply, the post hooks, and the faults of the instrument, so a
  `frozen` or `offset` fault also works on a value of the world.
- A function that fails is logged once, and its target reads its own value again.
- The Simulation tab lists the faults of the world under "world", so no instrument can be
  called "world".

The complete example is `examples/dummy_lab.py`.

## A simulator for your driver

A driver gets its simulated values from `dummy_return`, from blocks such as
`Ramp(follow="V_SET", rate=13) + Noise(0.1)`, or from a `Simulator` class that behaves like
the real instrument, with its own faults and settings. See [](adding_instruments.md).

## Tests

A simulation runs on a clock. In a test, a `ManualClock` makes time pass only when you say
so, so a ramp of minutes takes no time:

```python
from hardware_control.simulation import ManualClock

app.simulation.clock = clock = ManualClock()  # before the instruments are added
...
clock.advance(60)
```

Blocks and simulators compute their values when they are read, so this is all they need. A
world moves in steps, which the program makes every 0.1 s of real time. In a test, make
them yourself: advance the clock by 0.1 s, call `app.simulation.step()`, and read the
inputs of the world, so that the program has their values.

The functions of a world are often plain functions, e.g. a pressure from a current, and
can be tested on their own. `tests/test_dummy_lab.py` tests the world of
`examples/dummy_lab.py` as a whole, in this way.

See the reference of [hardware_control.simulation](simulation_index.rst) for all
details.
