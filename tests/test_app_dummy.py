"""The App in dummy mode: set values and the simulation."""

import os
import subprocess
import sys
import time

import pytest

from hardware_control.base import zmq_helper
from hardware_control.base.App import App
from hardware_control.base.Instrument import Instrument
from hardware_control.base.result import Status

OWN_PROCESS = "HC_TEST_APP_PROCESS"


@pytest.mark.skipif(OWN_PROCESS in os.environ, reason="runs the tests below")
def test_in_own_process():
    """Only one App can exist in a process, and other tests create one."""
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", __file__],
        env={**os.environ, OWN_PROCESS: "1", "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr


own_process = pytest.mark.skipif(
    OWN_PROCESS not in os.environ, reason="needs its own process"
)


@pytest.fixture(scope="module")
def app():
    zmq_helper.CONNECTION_CHECK_INTERVAL = 0.2
    app = App(dummy=True, app_name="test_app_dummy")
    app.zmq_timer.stop()
    app.update_instrument_timer.stop()
    yield app
    if not app.stop_threads_event.is_set():
        app.close()


def handle(app, condition, timeout=5):
    """Handle the messages of the instruments until the condition holds."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.parse_message_from_instruments()
        if condition():
            return True
        time.sleep(0.01)
    return False


def supply(name: str) -> Instrument:
    instrument = Instrument(name)
    instrument.add_parameter("V", "V?", "V {}", dummy_return="0", type=float)
    return instrument


@own_process
def test_dummy_mode_sends_set_values_to_the_instrument(app):
    app.add_instrument(supply("supply"))
    results = []
    app.set_instrument_parameter("supply", "V", 3, on_result=results.append)
    assert handle(app, lambda: app.get_instrument_parameter("supply", "V") == 3)
    assert handle(app, lambda: results)
    assert results[0].status is Status.DONE


@own_process
def test_the_app_simulates_its_instruments(app):
    from hardware_control.simulation import Ramp

    instrument = supply("ramped")
    instrument.add_parameter(
        "V_OUT", "VMON?", dummy_return=Ramp(follow="V", rate=1e6), type=float
    )
    app.add_instrument(instrument)
    assert instrument._clock is app.simulation.clock
    fault = app.simulation.trigger("ramped", "offset", parameter="V_OUT", value=1)
    app.set_instrument_parameter("ramped", "V", 3)

    def read_back():
        app.update_instrument_parameter("ramped", "V_OUT")
        return app.get_instrument_parameter("ramped", "V_OUT") == 4

    assert handle(app, read_back)
    app.simulation.clear(fault)
    assert app.simulation.active() == []


@own_process
def test_the_world_steps_in_a_timer_of_the_app(app):
    from hardware_control.simulation import World

    assert app.simulation_timer.interval() == 100
    app.add_instrument(supply("source"))
    target = supply("target")
    app.add_instrument(target)
    world = World(app)
    world.follow(("source", "V"), ("target", "V"), scale=lambda v: 2 * v)
    app.simulation.world = world
    app.set_instrument_parameter("source", "V", 4)
    # the world uses the set value until a value is read
    assert world.value("source", "V") == 4
    app.simulation_timer.timeout.emit()
    assert target.get_value("V") == 8.0
    app.simulation.world = None
