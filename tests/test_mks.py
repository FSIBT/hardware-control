"""MKS drivers: the values are part of the commands."""

from hardware_control.instruments import GP_356, VQM835

from fake_device import FakeVisa, online


def test_gp356_uses_its_address():
    gauge = online(GP_356("gauge", "None"), FakeVisa({"#02RD": "*02 1.0E-06"}))
    assert gauge["READ_PRESSURE"] == "*02 1.0E-06"
    assert all(c.startswith("#02") for c in gauge.read_commands.values())
    assert gauge.set_commands == {}


def test_vqm835_sends_the_values():
    vqm = online(VQM835("vqm", "None"), FakeVisa())
    vqm["REPELLER"] = "-30"
    assert vqm.device.sent == ["INST REP\rSOUR:VOLT -30"]
    assert all(c.endswith(" {}") for c in vqm.set_commands.values())
