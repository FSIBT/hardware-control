"""app.simulation reaches the simulator of an instrument in another program."""

import sys
import threading
import time

import pytest
import zmq

import hardware_control as hc
from hardware_control.base import messages
from hardware_control.base.messages import FromInstrument, FromRemote, Set
from hardware_control.base.ZMQRemoteAdapter import ZMQRemoteAdapter, ZMQSingleInstrument
from hardware_control.simulation import Fault, ManualClock, Simulator, simulates
from hardware_control.simulation.app_simulation import AppSimulation, SimulationError

MODULE = sys.modules[ZMQRemoteAdapter.__module__]
SIMULATION = sys.modules[AppSimulation.__module__]


class GaugeSimulator(Simulator):
    settings = {"pressure": 1e-6}
    faults = {"leak": Fault("air leaks in", rate=float)}

    def __init__(self, instrument, **settings):
        super().__init__(instrument, **settings)
        self.rate = 0.0
        self.extra = {}

    @simulates("PRESSURE")
    def pressure(self, now):
        return self.settings["pressure"] + self.rate * now

    def start_leak(self, fault_id, now, rate):
        self.rate = rate

    def stop_leak(self, fault_id, now, rate):
        self.rate = 0.0

    def state(self):
        return {"rate": self.rate, **self.extra}


class Gauge(hc.Instrument):
    simulator = GaugeSimulator

    def __init__(self, name="far"):
        super().__init__(name, "127.0.0.1:1")
        self.release = threading.Event()
        self.waiting = threading.Event()
        self.add_parameter("PRESSURE", "P?", dummy_return="1e-6", type=float)
        self.add_parameter("SLOW", set_command=self.wait)

    def wait(self, value):
        self.waiting.set()
        self.release.wait(10)

    def establish_connection(self):
        return True


class MiniApp:
    """What app.simulation uses of an App."""

    dummy = True

    def __init__(self):
        self._remote_instruments = {}

    def _read_messages(self, name, socket):
        while True:
            try:
                _, parts = messages.receive(socket)
            except zmq.ZMQError:
                return
            message = messages.decode(parts, FromRemote)
            if not isinstance(message, FromInstrument):
                self._remote_instruments[name].handle(message)


def free_address():
    with zmq.Context() as context, context.socket(zmq.REP) as s:
        return f"127.0.0.1:{s.bind_to_random_port('tcp://127.0.0.1')}"


def wait_for(condition, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    monkeypatch.setattr(MODULE, "RETRY_INTERVAL", 0.05)
    monkeypatch.setattr(MODULE, "BUSY_INTERVAL", 0.05)


@pytest.fixture
def setup():
    """A gauge in this program, and one in a remote program, both in dummy mode."""
    context = zmq.Context()
    context.linger = 0
    gauge = Gauge()
    address = free_address()
    thread = threading.Thread(
        target=ZMQSingleInstrument,
        args=(gauge, address),
        kwargs={"dummy": True},
        daemon=True,
    )
    thread.start()
    app = MiniApp()
    remote = ZMQRemoteAdapter("far", address, context, dummy=True)
    assert wait_for(lambda: remote.check() and remote.connected)
    app._remote_instruments["far"] = remote
    sim = AppSimulation(app)
    sim.clock = ManualClock()
    near = Gauge("near")
    near._dummy = True
    sim.add(near)
    yield sim, gauge, remote
    gauge.release.set()
    remote.join()
    thread.join(timeout=5)
    context.destroy(linger=0)


def test_faults_of_a_remote_instrument(setup):
    sim, _gauge, _remote = setup
    rows = {(row["instrument"], row["fault"]): row for row in sim.faults()}
    assert rows["far", "leak"] == {
        "instrument": "far",
        "fault": "leak",
        "parameters": {"rate": "float"},
        "description": "air leaks in",
    }
    assert ("far", "offline") in rows and ("near", "leak") in rows


def test_trigger_and_clear_a_fault(setup):
    sim, gauge, _remote = setup
    local = sim.trigger("near", "leak", rate=1.0)
    fault = sim.trigger("far", "leak", rate=2.0)
    # the App chooses the ids, so they are never the same
    assert (local, fault) == (1, 2)
    assert gauge.active_faults() == {2: ("leak", {"rate": 2.0})}
    assert sim.active()[1] == {
        "id": 2,
        "instrument": "far",
        "fault": "leak",
        "parameters": {"rate": 2.0},
    }
    sim.clear(fault)
    assert gauge.active_faults() == {}
    sim.trigger("far", "offline")
    sim.clear()
    assert gauge.active_faults() == {} and sim.active() == []


def test_errors_of_the_remote_program(setup):
    sim, gauge, _remote = setup
    with pytest.raises(SimulationError, match="far: far has no fault 'nope'"):
        sim.trigger("far", "nope")
    with pytest.raises(SimulationError, match="rate"):
        sim.trigger("far", "leak", rate="fast")
    with pytest.raises(SimulationError, match="pressure"):
        sim.settings("far", pressure="high")
    assert gauge.active_faults() == {}
    # an id is used once, also if the fault did not start
    assert sim.trigger("far", "offline") == 3


def test_state_and_settings(setup):
    sim, gauge, _remote = setup
    assert sim.state("far") == {"rate": 0.0}
    assert sim.settings("far") == {"pressure": 1e-6}
    assert sim.settings("far", pressure=2e-6) == {"pressure": 2e-6}
    assert gauge._simulator.settings["pressure"] == 2e-6


def test_faults_as_functions(setup):
    sim, gauge, _remote = setup
    faults = sim["far"]
    assert "leak" in dir(faults)
    assert "leak(rate: float)" in repr(faults)
    assert faults.leak(rate=3.0) == 1
    assert gauge.active_faults() == {1: ("leak", {"rate": 3.0})}


def test_use_is_not_possible(setup):
    sim, _gauge, _remote = setup
    with pytest.raises(SimulationError, match="another program"):
        sim.use("far", GaugeSimulator)


def test_an_offline_remote_instrument(setup):
    sim, _gauge, remote = setup
    remote.connected = False
    with pytest.raises(SimulationError, match="far is offline"):
        sim.trigger("far", "offline")
    assert {row["instrument"] for row in sim.faults()} == {"near"}
    assert sim.active() == []
    sim.clear()


def test_a_busy_remote_program(setup, monkeypatch):
    sim, gauge, remote = setup
    monkeypatch.setattr(SIMULATION, "REMOTE_TIMEOUT", 0.2)
    monkeypatch.setattr(SIMULATION, "REMOTE_QUIET", 0.5)
    remote.send(Set("SLOW", 1))
    assert gauge.waiting.wait(5)
    with pytest.raises(SimulationError, match="did not answer"):
        sim.state("far")
    start = time.monotonic()
    with pytest.raises(SimulationError, match="did not answer"):
        sim.state("far")
    assert time.monotonic() - start < 0.1
    gauge.release.set()
    time.sleep(0.6)
    assert sim.state("far") == {"rate": 0.0}
    # the late answer was dropped
    assert remote.simulation_replies == {}


def test_an_answer_that_cannot_be_sent(setup):
    sim, gauge, _remote = setup
    gauge._simulator.extra = {"thing": object()}
    with pytest.raises(SimulationError, match="cannot be sent"):
        sim.state("far")
    gauge._simulator.extra = {}
    assert sim.state("far") == {"rate": 0.0}


def test_an_id_is_not_used_again_after_a_missing_answer(setup, monkeypatch):
    sim, gauge, remote = setup
    monkeypatch.setattr(SIMULATION, "REMOTE_TIMEOUT", 0.2)
    monkeypatch.setattr(SIMULATION, "REMOTE_QUIET", 0.0)
    remote.send(Set("SLOW", 1))
    assert gauge.waiting.wait(5)
    with pytest.raises(SimulationError, match="did not answer"):
        sim.trigger("far", "leak", rate=1.0)
    gauge.release.set()
    # the remote program starts it late
    assert wait_for(lambda: gauge.active_faults())
    assert sim.trigger("near", "leak", rate=2.0) == 2
    assert [(r["id"], r["instrument"]) for r in sim.active()] == [
        (1, "far"),
        (2, "near"),
    ]
    sim.clear(1)
    assert gauge.active_faults() == {}


def test_a_function_of_the_user_can_trigger_while_the_app_waits(setup):
    """The App runs hooks and the like while it waits for the answer."""
    sim, _gauge, _remote = setup
    app = sim._app
    read = app._read_messages
    inner = []

    def read_and_trigger(name, socket):
        if not inner:
            inner.append(sim.trigger("near", "offline"))
        read(name, socket)

    app._read_messages = read_and_trigger
    outer = []
    thread = threading.Thread(
        target=lambda: outer.append(sim.trigger("far", "offline")), daemon=True
    )
    thread.start()
    thread.join(5)
    assert outer and inner and sorted(outer + inner) == [1, 2]


def test_a_busy_remote_program_does_not_hide_the_others(setup, monkeypatch, caplog):
    sim, gauge, remote = setup
    monkeypatch.setattr(SIMULATION, "REMOTE_TIMEOUT", 0.2)
    monkeypatch.setattr(SIMULATION, "REMOTE_LIST_TIMEOUT", 0.2)
    near = sim.trigger("near", "offline")
    far = sim.trigger("far", "offline")
    remote.send(Set("SLOW", 1))
    assert gauge.waiting.wait(5)
    assert [row["id"] for row in sim.active()] == [near]
    assert {row["instrument"] for row in sim.faults()} == {"near"}
    with pytest.raises(SimulationError, match="far"):
        sim.clear()
    assert sim._instruments["near"].active_faults() == {}
    # it can still be cleared later
    assert sim._owners == {far: "far"}
    assert caplog.text.count("far did not answer") == 1


def test_dropped_world_values_are_a_warning_once(setup, monkeypatch, caplog):
    _sim, _gauge, remote = setup
    send = remote.send

    def full(message):
        raise zmq.Again()

    monkeypatch.setattr(remote, "send", full)
    for _ in range(3):
        remote.push_world({"PRESSURE": 5e-5})
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "values of the world were dropped" in warnings[0].getMessage()
    # once a message gets through, the next drop is a warning again
    monkeypatch.setattr(remote, "send", send)
    remote.push_world({"PRESSURE": 5e-5})
    monkeypatch.setattr(remote, "send", full)
    remote.push_world({"PRESSURE": 5e-5})
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 2
    monkeypatch.setattr(remote, "send", send)


def test_lists_wait_only_a_short_time(setup, monkeypatch):
    """The fault tab and the status bar ask every second."""
    sim, gauge, remote = setup
    monkeypatch.setattr(SIMULATION, "REMOTE_LIST_TIMEOUT", 0.2)
    monkeypatch.setattr(SIMULATION, "REMOTE_QUIET", 0.0)
    remote.send(Set("SLOW", 1))
    assert gauge.waiting.wait(5)
    start = time.monotonic()
    sim.active()
    assert time.monotonic() - start < 1


def test_a_world_pushes_values_without_an_answer(setup):
    _sim, gauge, remote = setup
    remote.push_world({"PRESSURE": 5e-5})
    assert wait_for(lambda: gauge.get_value("PRESSURE") == 5e-5)
    remote.push_world({}, clear=True)
    assert wait_for(lambda: gauge.get_value("PRESSURE") == 1e-6)
    # a request with number 0 gets no answer
    time.sleep(0.1)
    remote.check()
    assert remote.simulation_replies == {} and remote._expected == set()


def test_events_of_a_world_do_not_wait_for_a_busy_remote_program(setup):
    from hardware_control.simulation import World

    sim, gauge, remote = setup
    sim._app.simulation = sim
    sim._app._data = {}
    world = World(sim._app, seed=1)
    world.events(("far", "offline"), rate=1000.0)
    sim.world = world
    remote.send(Set("SLOW", 1))
    assert gauge.waiting.wait(5)
    start = time.monotonic()
    for _ in range(3):
        sim.clock.advance(0.1)
        sim.step()
    assert time.monotonic() - start < 0.5
    gauge.release.set()
    # the remote program starts them when it is free
    assert wait_for(lambda: len(gauge.active_faults()) == 20)
    assert len(sim.active()) == 20
    sim.clear()
    assert gauge.active_faults() == {}


def test_an_unknown_world_target_is_logged_once_by_the_remote_program(setup, caplog):
    _sim, gauge, remote = setup
    for _ in range(2):
        remote.push_world({"PRESURE": 1.0, "PRESSURE": 2e-5}, clear=True)
    assert wait_for(lambda: gauge.get_value("PRESSURE") == 2e-5)
    time.sleep(0.1)
    assert caplog.text.count("far has no parameter 'PRESURE'") == 1
