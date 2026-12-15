import asyncio
import random

import pytest

from bbq import sources
from bbq.decoder import encode


def test_bleak_kwargs():
    assert sources.bleak_kwargs("", platform="linux") == {"bluez": {"filters": {"DuplicateData": True}}}
    assert sources.bleak_kwargs("hci1", platform="linux")["bluez"]["adapter"] == "hci1"
    assert sources.bleak_kwargs("hci1", platform="darwin") == {}


def write_scan_csv(path, rows):
    header = "utc_time,address,name,rssi_dbm,manufacturer,payload_len,probe1_c,probe2_c,probe3_c,probe4_c\n"
    path.write_text(header + "".join(rows))


def test_read_replay(tmp_path):
    body = encode((60.0, None, 25.5, None))[0].hex()
    path = tmp_path / "s.csv"
    write_scan_csv(path, [
        f"2026-12-15T12:00:00.000+00:00,AA:BB:CC:DD:EE:FF,iBBQ,-80,0000:{body},16,60.0,,25.5,\n",
        "2026-12-15T12:00:01.000+00:00,11:11:11:11:11:11,,-40,004c:0102,2,,,,\n",
        "2026-12-15T12:00:02.500+00:00,AA:BB:CC:DD:EE:FF,,-81,,0,,,,\n",
        f"2026-12-15T12:00:03.000+00:00,AA:BB:CC:DD:EE:FF,,-82,0000:{body},16,60.0,,25.5,\n",
        "garbage,row,,,zz:zz,,,,,\n",
    ])
    rows = sources.read_replay(path)
    assert [(r[0], r[1], r[3]) for r in rows] == [(0.0, "AA:BB:CC:DD:EE:FF", -80), (3.0, "AA:BB:CC:DD:EE:FF", -82)]
    assert rows[0][2].probes == (60.0, None, 25.5, None)


def test_read_original_scan_csv_format(tmp_path):
    """CSVs from the previous scan.py (no probe columns) still replay."""
    body = encode((60.0, None, None, None))[0].hex()
    path = tmp_path / "old.csv"
    path.write_text("utc_time,address,name,rssi_dbm,manufacturer,payload_len\n"
                    f"2026-12-15T12:00:00+00:00,AA:BB:CC:DD:EE:FF,iBBQ,-80,0000:{body},16\n")
    assert len(sources.read_replay(path)) == 1


async def test_run_replay_delivers_frames(tmp_path):
    body = encode((60.0, None, None, None))[0].hex()
    path = tmp_path / "s.csv"
    write_scan_csv(path, [
        f"2026-12-15T12:00:00+00:00,AA:BB:CC:DD:EE:FF,,-80,0000:{body},16,,,,\n",
        f"2026-12-15T12:00:01+00:00,AA:BB:CC:DD:EE:FF,,-80,0000:{body},16,,,,\n",
    ])
    got = []
    task = asyncio.create_task(sources.run_replay(str(path), lambda a, f, r: got.append(f), speed=100))
    for _ in range(100):
        if len(got) == 2:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    assert len(got) == 2


async def test_run_replay_empty_file(tmp_path):
    path = tmp_path / "empty.csv"
    write_scan_csv(path, [])
    with pytest.raises(sources.ReplayError):
        await sources.run_replay(str(path), lambda *a: None)


def test_simulated_probes_plausible():
    rng = random.Random(1)
    start = sources.simulated_probes(0, rng)
    later = sources.simulated_probes(4 * 3600, rng)
    assert start[2] is None
    assert 15 < start[0] < 25 and later[0] > 115
    assert later[1] > 80


def test_simulated_profiles_per_thermometer():
    rng = random.Random(1)
    kettle = sources.simulated_probes(3 * 3600, rng, index=1)
    spare = sources.simulated_probes(3600, rng, index=2)
    assert kettle[0] > 170 and 70 < kettle[1] < 81
    assert spare[1:] == (None, None, None)
    assert sources.sim_address(0) != sources.sim_address(1)


async def test_run_simulator_multiple_devices():
    got = []
    task = asyncio.create_task(sources.run_simulator(lambda a, f, r: got.append(a), devices=3))
    for _ in range(50):
        if len(got) >= 4:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    assert got[:4] == [sources.sim_address(0), sources.sim_address(1), sources.sim_address(2), sources.SIM_UNKNOWN]


async def test_run_ble_reports_failure_then_recovery_and_delivers_frames():
    """Radio status reaches the page: failing adapter, retry with backoff, then frames flow."""
    statuses, frames, sleeps, attempts, stopped = [], [], [], [], []

    class FakeAdv:
        rssi = -70
        manufacturer_data = encode((55.0, None, None, None))

    class FakeDevice:
        address = "AA:BB:CC:DD:EE:FF"

    class FakeScanner:
        def __init__(self, detection_callback, **kwargs):
            self.cb = detection_callback
            attempts.append(kwargs)

        async def start(self):
            if len(attempts) <= 2:
                raise RuntimeError("No powered Bluetooth adapters found")
            self.cb(FakeDevice(), FakeAdv())

        async def stop(self):
            stopped.append(True)

    async def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 3:
            raise asyncio.CancelledError()  # how the service stops the radio task

    with pytest.raises(asyncio.CancelledError):
        await sources.run_ble("", lambda a, f, r: frames.append((a, f.probes[0], r)),
                              lambda ok, err: statuses.append((ok, err)),
                              scanner_factory=FakeScanner, sleep=fake_sleep)
    assert statuses == [(False, "RuntimeError: No powered Bluetooth adapters found")] * 2 + [(True, None)]
    assert sleeps[:2] == [5.0, 10.0]  # backoff between failed attempts
    assert frames == [("AA:BB:CC:DD:EE:FF", 55.0, -70)]
    assert stopped == [True]  # the scanner is released when the task is cancelled


async def test_run_ble_gives_up_on_a_bluetooth_stack_that_never_answers(monkeypatch):
    statuses = []
    monkeypatch.setattr(sources, "SCANNER_START_TIMEOUT", 0.05)

    class HangingScanner:
        def __init__(self, detection_callback, **kwargs):
            pass

        async def start(self):
            await asyncio.Event().wait()

        async def stop(self):
            pass

    async def stop_after_first_failure(seconds):
        raise asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await sources.run_ble("", lambda *a: None, lambda ok, err: statuses.append((ok, err)),
                              scanner_factory=HangingScanner, sleep=stop_after_first_failure)
    assert statuses == [(False, "RuntimeError: Bluetooth did not start within 0 s")]
