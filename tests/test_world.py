"""A world couples the simulated instruments of an App in dummy mode."""

import logging
from types import SimpleNamespace

import pytest

import hardware_control as hc
from hardware_control.simulation import Fault, Lag, ManualClock, Ramp, World
from hardware_control.simulation.app_simulation import AppSimulation, SimulationError


class Supply(hc.Instrument):
    def __init__(self, name="hv"):
        super().__init__(name)
        self.add_parameter("V_SET", "V?", "V {}", dummy_return="0", type=float)
        self.add_parameter(
            "V_READ",
            "VR?",
            dummy_return="VR=0",
            dummy_reply="VR={}",
            post_hooks=[lambda reply: reply.removeprefix("VR=")],
            type=float,
        )


class Gauge(hc.Instrument):
    def __init__(self, name="gauge"):
        super().__init__(name)
        self.add_parameter("PRESSURE", "P?", dummy_return="1e-6", type=float)


def app_values(app, instrument, **values):
    """What the App has read, as it would after reading the instruments."""
    for parameter, value in values.items():
        app._data.setdefault(instrument, {})[parameter] = {
            "read_value": value,
            "set_value": None,
        }


@pytest.fixture
def lab():
    app = SimpleNamespace(dummy=True, _remote_instruments={}, _data={})
    sim = AppSimulation(app)
    sim.clock = ManualClock()
    app.simulation = sim
    hv, gauge = Supply(), Gauge()
    for instrument in (hv, gauge):
        instrument._dummy = True
        sim.add(instrument)
    return SimpleNamespace(app=app, sim=sim, clock=sim.clock, hv=hv, gauge=gauge)


def step(lab, seconds=0.1):
    lab.clock.advance(seconds)
    lab.sim.step()


def test_value_is_what_the_app_has(lab):
    world = World(lab.app)
    assert world.value("hv", "V_SET") is None
    lab.app._data["hv"] = {"V_SET": {"read_value": None, "set_value": 100.0}}
    assert world.value("hv", "V_SET") == 100.0
    app_values(lab.app, "hv", V_SET=90.0)
    assert world.value("hv", "V_SET") == 90.0
    assert world.value("nope", "X") is None


def test_follow_with_a_ramp_through_the_reply_and_post_hooks(lab):
    world = World(lab.app)
    world.follow(("hv", "V_SET"), ("hv", "V_READ"), Ramp(1000))
    lab.sim.world = world
    app_values(lab.app, "hv", V_SET=500.0)
    step(lab)
    assert lab.hv["V_READ"] == 0.0
    step(lab)
    assert lab.hv["V_READ"] == pytest.approx(100.0)
    step(lab, 1.0)
    assert lab.hv["V_READ"] == 500.0


def test_follow_with_a_scale_after_the_block(lab):
    world = World(lab.app)
    world.follow(("hv", "V_SET"), ("gauge", "PRESSURE"), Lag(1), scale=lambda v: v * 2)
    lab.sim.world = world
    app_values(lab.app, "hv", V_SET=10.0)
    step(lab)
    step(lab, 100.0)
    assert lab.gauge["PRESSURE"] == pytest.approx(20.0)


def test_follow_without_a_block_copies(lab):
    world = World(lab.app)
    world.follow(("hv", "V_SET"), ("gauge", "PRESSURE"))
    lab.sim.world = world
    app_values(lab.app, "hv", V_SET=3.0)
    step(lab)
    assert lab.gauge["PRESSURE"] == 3.0


def test_compute_from_several_inputs(lab):
    world = World(lab.app)
    world.compute(
        ("gauge", "PRESSURE"),
        lambda v, p: v * p,
        inputs=[("hv", "V_SET"), ("hv", "V_READ")],
    )
    lab.sim.world = world
    app_values(lab.app, "hv", V_SET=2.0, V_READ=3.0)
    step(lab)
    assert lab.gauge["PRESSURE"] == 6.0


def test_an_input_without_a_value_leaves_the_target_its_own_value(lab):
    world = World(lab.app)
    world.compute(("gauge", "PRESSURE"), lambda v: v, inputs=[("hv", "V_SET")])
    lab.sim.world = world
    step(lab)
    assert lab.gauge["PRESSURE"] == 1e-6
    app_values(lab.app, "hv", V_SET=2.0)
    step(lab)
    assert lab.gauge["PRESSURE"] == 2.0
    app_values(lab.app, "hv", V_SET=None)
    step(lab)
    assert lab.gauge["PRESSURE"] == 1e-6


def test_a_function_that_fails_is_logged_once(lab, caplog):
    world = World(lab.app)
    world.compute(("gauge", "PRESSURE"), lambda v: 1 / v, inputs=[("hv", "V_SET")])
    world.compute(("hv", "V_READ"), lambda v: v + 1, inputs=[("hv", "V_SET")])
    lab.sim.world = world
    app_values(lab.app, "hv", V_SET=0.0)
    with caplog.at_level(logging.ERROR):
        step(lab)
        step(lab)
    assert caplog.text.count("ZeroDivisionError") == 1
    assert "gauge" in caplog.text and "PRESSURE" in caplog.text
    # the target keeps its own value, and the others go on
    assert lab.gauge["PRESSURE"] == 1e-6
    assert lab.hv["V_READ"] == 1.0


def test_a_function_that_returns_none_leaves_the_own_value(lab):
    world = World(lab.app)
    world.compute(("gauge", "PRESSURE"), lambda v: None, inputs=[("hv", "V_SET")])
    lab.sim.world = world
    app_values(lab.app, "hv", V_SET=1.0)
    step(lab)
    assert lab.gauge["PRESSURE"] == 1e-6


class Breaker(Gauge):
    def __init__(self, name="gauge"):
        super().__init__(name)
        self.breakdowns = []

    def trigger_fault(self, fault_id, name, params, now):
        if name == "breakdown":
            self.breakdowns.append(now)
            return
        super().trigger_fault(fault_id, name, params, now)


def test_events_trigger_a_fault_at_their_rate(lab):
    breaker = Breaker("scope")
    breaker._dummy = True
    lab.sim.add(breaker)
    world = World(lab.app, seed=1)
    world.events(("scope", "breakdown"), rate=lambda v: v, inputs=[("hv", "V_SET")])
    lab.sim.world = world
    app_values(lab.app, "hv", V_SET=0.0)
    for _ in range(100):
        step(lab)
    assert breaker.breakdowns == []
    app_values(lab.app, "hv", V_SET=10.0)  # 10 per second
    for _ in range(100):
        step(lab)
    assert 70 < len(breaker.breakdowns) < 130


def test_events_with_a_fixed_rate_and_a_wrong_fault(lab, caplog):
    world = World(lab.app, seed=1)
    world.events(("gauge", "nope"), rate=100.0)
    lab.sim.world = world
    with caplog.at_level(logging.ERROR):
        step(lab)
        step(lab)
    assert len(caplog.records) == 1 and "nope" in caplog.text


class LeakyWorld(World):
    faults = {"leak": Fault("air leaks into the vacuum", rate=float)}

    def __init__(self, app):
        super().__init__(app)
        self.rate = 0.0
        self.compute(("gauge", "PRESSURE"), lambda: 1e-6 + self.rate, inputs=[])

    def start_leak(self, fault_id, now, rate):
        self.rate = rate

    def stop_leak(self, fault_id, now, rate):
        self.rate = 0.0

    def state(self):
        return {"rate": self.rate}


def test_faults_of_the_world_are_those_of_the_instrument_world(lab):
    lab.sim.world = LeakyWorld(lab.app)
    rows = [row for row in lab.sim.faults() if row["instrument"] == "world"]
    assert rows == [
        {
            "instrument": "world",
            "fault": "leak",
            "parameters": {"rate": "float"},
            "description": "air leaks into the vacuum",
        }
    ]
    fault = lab.sim.trigger("world", "leak", rate=1.0)
    step(lab)
    assert lab.gauge["PRESSURE"] == pytest.approx(1.000001)
    assert lab.sim.state("world") == {"rate": 1.0}
    assert lab.sim.active() == [
        {
            "id": fault,
            "instrument": "world",
            "fault": "leak",
            "parameters": {"rate": 1.0},
        }
    ]
    lab.sim.clear(fault)
    assert lab.sim.active() == [] and lab.sim.state("world") == {"rate": 0.0}
    lab.sim["world"].leak(rate=2.0)
    lab.sim.clear()
    assert lab.sim.active() == []
    with pytest.raises(SimulationError, match="world: unknown parameter"):
        lab.sim.trigger("world", "leak", speed=1)


def test_faults_of_an_instrument_apply_to_a_world_value(lab):
    world = World(lab.app)
    world.compute(("gauge", "PRESSURE"), lambda: 1.0, inputs=[])
    lab.sim.world = world
    step(lab)
    lab.sim.trigger("gauge", "offset", parameter="PRESSURE", value=2.0)
    assert lab.gauge["PRESSURE"] == 3.0


def test_replacing_the_world_gives_back_the_own_values(lab):
    world = World(lab.app)
    world.compute(("gauge", "PRESSURE"), lambda: 1.0, inputs=[])
    lab.sim.world = world
    step(lab)
    assert lab.gauge["PRESSURE"] == 1.0
    lab.sim.world = World(lab.app)
    assert lab.gauge["PRESSURE"] == 1e-6
    lab.sim.world = world
    step(lab)
    lab.sim.world = None
    assert lab.gauge["PRESSURE"] == 1e-6 and lab.sim.world is None


def test_the_world_of_the_last_world_ends_its_faults(lab):
    lab.sim.world = LeakyWorld(lab.app)
    lab.sim.trigger("world", "leak", rate=1.0)
    lab.sim.world = None
    assert lab.sim.active() == []


def test_only_in_dummy_mode(lab):
    lab.app.dummy = False
    with pytest.raises(SimulationError, match="only in dummy mode"):
        lab.sim.world = World(lab.app)
    lab.sim.step()  # does nothing


def test_a_subclass_can_compute_any_values(lab):
    class Mine(World):
        def values(self, now):
            return {**super().values(now), ("gauge", "PRESSURE"): now}

    lab.sim.world = Mine(lab.app)
    step(lab, 5.0)
    assert lab.gauge["PRESSURE"] == 5.0


def test_a_world_that_fails_does_not_stop_the_timer(lab, caplog):
    class Broken(World):
        def values(self, now):
            raise RuntimeError("broken")

    lab.sim.world = Broken(lab.app)
    with caplog.at_level(logging.ERROR):
        step(lab)
        step(lab)
    assert caplog.text.count("broken") == 1


class RemoteRecorder:
    """A connection to an instrument in another program, as the world uses it."""

    connected = True

    def __init__(self):
        self.pushed = []

    def push_world(self, values, clear=False):
        self.pushed.append((values, clear))


def test_a_remote_instrument_gets_its_values_in_one_message(lab):
    far = RemoteRecorder()
    lab.app._remote_instruments["far"] = far
    world = World(lab.app)
    world.compute(("far", "A"), lambda: 1.0, inputs=[])
    world.compute(("far", "B"), lambda: None, inputs=[])
    lab.sim.world = world
    step(lab)
    assert far.pushed == [({"A": 1.0}, True)]
    lab.sim.world = None
    assert far.pushed[-1] == ({}, True)


def test_events_trigger_a_fault_with_its_parameters(lab):
    breaker = Breaker("scope")
    breaker._dummy = True
    lab.sim.add(breaker)
    seen = []
    breaker.trigger_fault = lambda fault_id, name, params, now: seen.append(params)
    world = World(lab.app, seed=1)
    world.events(("scope", "breakdown"), rate=100.0, parameters={"channel": 0})
    lab.sim.world = world
    step(lab)
    step(lab)
    assert seen and seen[0] == {"channel": 0}


@pytest.mark.parametrize("kind", ["instrument", "remote", "virtual"])
def test_an_instrument_must_not_be_called_world(kind, caplog):
    from fake_app import FakeApp

    app = FakeApp(dummy=True)
    with caplog.at_level(logging.ERROR):
        if kind == "instrument":
            app.add_instrument(Gauge("world"))
        elif kind == "remote":
            app.add_remote_instrument("world", "127.0.0.1:5555")
        else:
            app.add_virtual_instrument("world", ["X"])
    assert "world" not in app._data
    assert "'world' is the name of the world of the simulation" in caplog.text


@pytest.mark.parametrize("kind", ["instrument", "remote", "virtual"])
@pytest.mark.parametrize(
    "name, reason",
    [
        ("", "an instrument needs a name"),
        ("a:b", "':' joins the instrument and the parameter"),
        ("time", "'time' is the name of the column of the times in a dataset"),
    ],
)
def test_names_that_datasets_cannot_use(kind, name, reason, caplog):
    from fake_app import FakeApp

    app = FakeApp(dummy=True)
    with caplog.at_level(logging.ERROR):
        if kind == "instrument":
            app.add_instrument(Gauge(name))
        elif kind == "remote":
            app.add_remote_instrument(name, "127.0.0.1:5555")
        else:
            app.add_virtual_instrument(name, ["X"])
    assert name not in app._data
    assert reason in caplog.text


def test_an_unknown_target_is_logged_once(lab, caplog):
    world = World(lab.app)
    world.compute(("HV", "V_READ"), lambda: 1.0, inputs=[])
    world.compute(("hv", "V_REDA"), lambda: 1.0, inputs=[])
    world.compute(("hv", "V_READ"), lambda: 2.0, inputs=[])
    lab.sim.world = world
    with caplog.at_level(logging.WARNING):
        step(lab)
        step(lab)
    assert caplog.text.count("no instrument 'HV'") == 1
    assert caplog.text.count("hv has no parameter 'V_REDA'") == 1
    assert lab.hv["V_READ"] == 2.0


def test_a_world_that_fails_gives_back_the_own_values(lab):
    class Flaky(World):
        broken = False

        def values(self, now):
            if self.broken:
                raise RuntimeError("broken")
            return {("gauge", "PRESSURE"): 1.0}

    world = Flaky(lab.app)
    lab.sim.world = world
    step(lab)
    assert lab.gauge["PRESSURE"] == 1.0
    world.broken = True
    step(lab)
    assert lab.gauge["PRESSURE"] == 1e-6
