"""Stanford Research Systems drivers: commands as in the manuals."""

from hardware_control.base import Instrument
from hardware_control.base.result import Status
from hardware_control.base.zmq_helper import run_request
from hardware_control.instruments import SRS_CIS200, SRS_DG535, SRS_DG645

from fake_device import FakeVisa, online


def dg645(replies=None):
    return online(SRS_DG645("dg", "None"), FakeVisa(replies))


def test_dg645_connects_without_a_trigger(monkeypatch):
    device = FakeVisa({"*IDN?": "Stanford Research Systems,DG645"})
    instrument = SRS_DG645("dg", "None")
    instrument.startup_delay = instrument.delay = 0
    instrument.connection_type = Instrument.VISA

    def connect():
        instrument.device = device
        return True

    monkeypatch.setattr(
        type(instrument), "establish_connection", lambda self: connect()
    )
    assert instrument.try_connect() is True
    assert device.sent == ["*IDN?", "*CLS"]
    # the regular check of the connection
    assert instrument.try_connect() is True
    assert device.sent == ["*IDN?", "*CLS", "*IDN?"]


def test_dg645_outputs_have_their_own_number():
    instrument = dg645()
    for output in ("AB", "CD", "EF", "GH"):
        instrument[f"CH{output}_OUTPUT_AMPLITUDE"] = "3"
    assert instrument.device.sent == [f"LAMP {i},3" for i in (1, 2, 3, 4)]


def test_dg645_trigger_source_uses_names():
    instrument = dg645({"TSRC?": "1", "TRAT?": "+1000.000000", "DLAY? 3": "2,+0.001"})
    instrument.delay = 0
    instrument["TRIGGER_SOURCE"] = "SINGLE"
    assert instrument.device.sent == ["TSRC 5"]
    assert instrument["TRIGGER_SOURCE"] == "EXTERNAL_RISING"
    assert instrument["INTERNAL_TRIGGER_RATE"] == 1000
    assert instrument["CHB_RELATIVE"] == "A"


def test_dg535_delay_and_its_reference_are_set_separately():
    instrument = online(SRS_DG535("dg", "None"), FakeVisa({"DT 3": "2,+0.001"}))
    instrument.delay = 0
    assert instrument["CHB_DELAY"] == 0.001
    assert instrument["CHB_RELATIVE_TO"] == "A"
    instrument.device.sent.clear()
    instrument["CHB_DELAY"] = 2e-06
    assert instrument.device.sent[-1] == "DT 3,2,2e-06"
    instrument["CHB_RELATIVE_TO"] = "T0"
    assert instrument.device.sent[-1] == "DT 3,1,+0.001"


def test_cis200_only_reads_what_has_a_query():
    instrument = SRS_CIS200("rga", "None")
    assert "" not in instrument.read_commands.values()
    assert instrument.read_commands["INITIAL_MASS"] == "MI?"
    assert "ANALOG_SCANS" not in instrument.read_commands
    assert "ANALOG_SCANS" in instrument.set_commands
    # these start the scans
    for name in ("ANALOG_SCANS", "HISTOGRAM_SCANS"):
        assert not instrument.descriptions[name].restore


def test_cis200_configures_the_serial_port_at_each_connection(monkeypatch):
    """Without this, an instrument that is switched on later stays offline."""
    instrument = SRS_CIS200("rga", "None")
    instrument.startup_delay = instrument.delay = 0
    instrument.connection_type = Instrument.VISA
    devices = []

    def connect(self):
        self.device = FakeVisa({})
        devices.append(self.device)
        return len(devices) > 1  # switched off at the first attempt

    monkeypatch.setattr(SRS_CIS200, "establish_connection", connect)
    assert instrument.try_connect() is False
    assert instrument.try_connect() is True
    assert devices[1].baud_rate == 28800
    instrument._online = False
    assert instrument.try_connect() is True
    assert devices[2].baud_rate == 28800


def test_simulated_cis200_does_not_open_a_port(monkeypatch):
    opened = []
    monkeypatch.setattr(
        SRS_CIS200, "establish_connection", lambda self: opened.append(self)
    )
    SRS_CIS200("rga", "ASRL1::INSTR")
    assert not opened


def test_dg535_without_the_present_delay():
    instrument = online(SRS_DG535("dg", "None"), FakeVisa())
    instrument.query = lambda command: None
    status, text = run_request(instrument, instrument.set_value, "CHB_DELAY", 1e-6)
    assert status is Status.FAILED and "not known" in text
