import argparse
import csv
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

from bbq.decoder import encode

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("scan_tool", ROOT / "scan" / "scan.py")
scan_tool = importlib.util.module_from_spec(spec)
sys.modules["scan_tool"] = scan_tool
spec.loader.exec_module(scan_tool)


def make_fake_scanner(adverts):
    class FakeScanner:
        def __init__(self, detection_callback, **kwargs):
            self.cb = detection_callback
            self.kwargs = kwargs

        async def start(self):
            if adverts is None:
                raise RuntimeError("[org.freedesktop.DBus.Error.TimedOut] Failed to activate service 'org.bluez'")
            for address, name, rssi, mfr in adverts:
                self.cb(SimpleNamespace(address=address, name=name),
                        SimpleNamespace(local_name=name, rssi=rssi, manufacturer_data=mfr))

        async def stop(self):
            pass

    return FakeScanner


def run_scan(monkeypatch, tmp_path, adverts, expect=0, **overrides):
    monkeypatch.setattr(scan_tool, "BleakScanner", make_fake_scanner(adverts))
    args = argparse.Namespace(duration=0, csv=str(tmp_path / "out.csv"), adapter=None,
                              all=False, verbose=False)
    for k, v in overrides.items():
        setattr(args, k, v)
    import asyncio
    assert asyncio.run(scan_tool.run(args)) == expect
    return args


def test_verdict_uses_thermometer_not_strongest_device(monkeypatch, tmp_path, capsys):
    therm = encode((60.0, None, 110.0, None), mac="AA:BB:CC:DD:EE:FF")
    adverts = [
        # A phone right next to the Pi: strong, long Apple manufacturer data.
        ("11:11:11:11:11:11", "", -40, {76: bytes(20)}),
        ("AA:BB:CC:DD:EE:FF", "iBBQ", -86, therm),
        ("AA:BB:CC:DD:EE:FF", "", -84, therm),
    ]
    run_scan(monkeypatch, tmp_path, adverts)
    out = capsys.readouterr().out
    assert "Thermometer: AA:BB:CC:DD:EE:FF" in out
    assert "-80..-88" in out
    assert "11:11:11:11:11:11" not in out  # not logged without --all
    assert '[[thermometers]]\nname = "Thermometer 1"\naddress = "AA:BB:CC:DD:EE:FF"' in out

    rows = list(csv.DictReader((tmp_path / "out.csv").open()))
    assert len(rows) == 2
    assert rows[0]["probe1_c"] == "60.0" and rows[0]["probe2_c"] == ""
    assert rows[0]["manufacturer"].startswith("0000:")


def test_no_thermometer_gives_no_verdict(monkeypatch, tmp_path, capsys):
    run_scan(monkeypatch, tmp_path, [("11:11:11:11:11:11", "Phone", -40, {76: bytes(20)})], all=True)
    out = capsys.readouterr().out
    assert "No IBT-4XS advertisement seen" in out
    assert "Verdict" not in out


def test_duplicate_data_filter_only_on_linux(monkeypatch):
    monkeypatch.setattr(scan_tool.sys, "platform", "linux")
    assert scan_tool.scanner_kwargs("hci1") == {"bluez": {"filters": {"DuplicateData": True}, "adapter": "hci1"}}
    monkeypatch.setattr(scan_tool.sys, "platform", "darwin")
    assert scan_tool.scanner_kwargs("hci1") == {}


def test_several_thermometers_each_get_a_verdict(monkeypatch, tmp_path, capsys):
    a = encode((60.0, None, None, None), mac="AA:BB:CC:DD:EE:FF")
    b = encode((20.0, None, None, None), mac="11:22:33:44:55:66")
    run_scan(monkeypatch, tmp_path, [
        ("AA:BB:CC:DD:EE:FF", "iBBQ", -92, a),
        ("11:22:33:44:55:66", "iBBQ", -70, b),
    ])
    out = capsys.readouterr().out
    assert out.count("verdict      :") == 2
    assert out.index("Thermometer: 11:22:33:44:55:66") < out.index("Thermometer: AA:BB:CC:DD:EE:FF")
    assert "excellent" in out and "marginal" in out
    assert 'name = "Thermometer 2"\naddress = "AA:BB:CC:DD:EE:FF"' in out


def test_bluetooth_unavailable_gives_help_not_a_traceback(monkeypatch, tmp_path, capsys):
    run_scan(monkeypatch, tmp_path, None, expect=1)
    out = capsys.readouterr()
    assert "Bluetooth is not available: RuntimeError" in out.err
    assert "sudo rfkill unblock bluetooth" in out.err and "Traceback" not in out.err
    assert "Verdict" not in out.out and "No IBT-4XS advertisement seen" not in out.out
