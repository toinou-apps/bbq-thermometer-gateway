"""Where frames come from: the Bluetooth radio, a scan.py CSV, or a simulator."""

from __future__ import annotations

import asyncio
import contextlib
import csv
import logging
import math
import random
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from .decoder import Frame, decode, decode_bytes

log = logging.getLogger(__name__)

FrameCallback = Callable[[str, Frame, "int | None"], None]
# Called with (True, None) once the radio is scanning and (False, reason) when it fails.
StatusCallback = Callable[[bool, "str | None"], None]

# If the radio reports nothing at all (from any device) for this long, the
# scanner is assumed wedged and restarted.
SCANNER_SILENCE_RESTART = 120.0
SCANNER_START_TIMEOUT = 60.0
BACKOFF_MAX = 60.0


class ReplayError(Exception):
    pass


def bleak_kwargs(adapter: str, platform: str = sys.platform) -> dict:
    if not platform.startswith("linux"):
        return {}
    # Bleak asks BlueZ to drop repeated identical adverts by default. With
    # steady temperatures that would look exactly like a lost link.
    bluez: dict = {"filters": {"DuplicateData": True}}
    if adapter:
        bluez["adapter"] = adapter
    return {"bluez": bluez}


async def run_ble(adapter: str, on_frame: FrameCallback, on_status: StatusCallback | None = None, *,
                  clock: Callable[[], float] = time.monotonic, scanner_factory=None,
                  sleep=asyncio.sleep) -> None:
    if scanner_factory is None:
        from bleak import BleakScanner as scanner_factory

    def report(ok: bool, error: str | None = None) -> None:
        if on_status is not None:
            on_status(ok, error)

    backoff = 5.0
    while True:
        last_any = clock()

        def callback(device, adv) -> None:
            nonlocal last_any
            last_any = clock()
            frame = decode(adv.manufacturer_data)
            if frame is not None:
                on_frame(device.address, frame, adv.rssi)

        try:
            scanner = scanner_factory(detection_callback=callback, **bleak_kwargs(adapter))
            try:
                # A Bluetooth stack that never answers must not leave the page
                # saying "waiting for your thermometer" forever.
                await asyncio.wait_for(scanner.start(), SCANNER_START_TIMEOUT)
            except asyncio.TimeoutError:
                raise RuntimeError(f"Bluetooth did not start within {SCANNER_START_TIMEOUT:.0f} s") from None
            try:
                log.info("BLE scanner running%s", f" on {adapter}" if adapter else "")
                report(True)
                backoff = 5.0
                while clock() - last_any < SCANNER_SILENCE_RESTART:
                    await sleep(5)
                log.warning("no BLE adverts from any device for %.0fs, restarting scanner",
                            SCANNER_SILENCE_RESTART)
            finally:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(scanner.stop(), 10)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.error("BLE scanner failed: %s: %s (retrying in %.0fs). If this persists: "
                      "rfkill list; bluetoothctl show; sudo systemctl restart bluetooth",
                      type(exc).__name__, exc, backoff)
            report(False, f"{type(exc).__name__}: {exc}"[:300])
            await sleep(backoff)
            backoff = min(backoff * 2, BACKOFF_MAX)


def read_replay(path: str | Path) -> list[tuple[float, str, Frame, int | None]]:
    """Parse a scan.py CSV into (seconds since first row, address, frame, rssi)."""
    rows: list[tuple[float, str, Frame, int | None]] = []
    start: datetime | None = None
    with open(path, newline="") as fh:
        for row in csv.DictReader(fh):
            cid_hex, _, payload_hex = (row.get("manufacturer") or "").partition(":")
            if not payload_hex:
                continue
            try:
                data = int(cid_hex, 16).to_bytes(2, "little") + bytes.fromhex(payload_hex)
                ts = datetime.fromisoformat(row["utc_time"])
            except (ValueError, KeyError):
                continue
            frame = decode_bytes(data)
            if frame is None:
                continue
            start = start or ts
            rssi = int(row["rssi_dbm"]) if row.get("rssi_dbm") else None
            rows.append(((ts - start).total_seconds(), row["address"], frame, rssi))
    return rows


async def run_replay(path: str, on_frame: FrameCallback, speed: float = 1.0) -> None:
    rows = read_replay(path)
    if not rows:
        raise ReplayError(f"{path}: no IBT-4XS frames found")
    log.info("replaying %d frames from %s at %gx", len(rows), path, speed)
    started = time.monotonic()
    for offset, address, frame, rssi in rows:
        delay = offset / speed - (time.monotonic() - started)
        if delay > 0:
            await asyncio.sleep(delay)
        on_frame(address, frame, rssi)
    log.info("replay finished; the thermometer now looks switched off")
    await asyncio.Event().wait()


SIM_NAMES = ("Smoker", "Kettle", "Spare")
SIM_UNKNOWN = "DE:AD:BE:EF:00:99"  # a neighbour's thermometer, not configured


def sim_address(index: int) -> str:
    return f"AA:BB:CC:DD:EE:{index + 1:02X}"


def simulated_probes(elapsed: float, rng: random.Random, index: int = 0) -> tuple[float | None, ...]:
    """A plausible cook per simulated thermometer.

    0: pit settles at ~120 C, a joint climbs to ~95 C, probe 3 unplugged.
    1: hot kettle grill ~180 C and a chicken climbing quickly.
    2: only probe 1 plugged in, ambient.
    """
    if index == 1:
        grill = 20 + 160 * (1 - math.exp(-elapsed / 400)) + rng.uniform(-3, 3)
        chicken = 6 + 74 * (1 - math.exp(-elapsed / 2400)) + rng.uniform(-0.2, 0.2)
        return (round(grill, 1), round(chicken, 1), None, None)
    if index == 2:
        return (round(15 + rng.uniform(-0.3, 0.3), 1), None, None, None)
    pit = 20 + 100 * (1 - math.exp(-elapsed / 600)) + rng.uniform(-1.5, 1.5)
    meat = 5 + 90 * (1 - math.exp(-elapsed / 5400)) + rng.uniform(-0.2, 0.2)
    ambient = 14 + rng.uniform(-0.3, 0.3)
    return (round(pit, 1), round(meat, 1), None, round(ambient, 1))


async def run_simulator(on_frame: FrameCallback, speed: float = 60.0, seed: int = 1, devices: int = 1) -> None:
    from .decoder import encode

    rng = random.Random(seed)
    started = time.monotonic()
    log.info("simulating %d thermometer(s) at %gx speed", devices, speed)
    while True:
        elapsed = (time.monotonic() - started) * speed
        for index in range(devices):
            address = sim_address(index)
            frame = decode(encode(simulated_probes(elapsed, rng, index), mac=address))
            on_frame(address, frame, -70 + rng.randint(-5, 5) - 6 * index)
        if devices > 1:
            frame = decode(encode((21.0, None, None, None), mac=SIM_UNKNOWN))
            on_frame(SIM_UNKNOWN, frame, -90)
        await asyncio.sleep(1)
