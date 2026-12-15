#!/usr/bin/env python3
"""Measure whether the Inkbird IBT-4XS can be heard from where the Pi sits.

Run this on the Raspberry Pi in the spot you intend to leave it. It logs every
advertisement to CSV and prints an RSSI verdict for the thermometer only.

    ~/bbq/.venv/bin/python scan/scan.py --duration 120 --csv window.csv

Close the BBQ Go app first: while it is connected, the thermometer stops
advertising and nothing can hear it.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import statistics
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bbq.decoder import decode  # noqa: E402

try:
    from bleak import BleakScanner
except ImportError:  # pragma: no cover
    sys.exit("bleak is not installed: run deploy/install.sh or pip install bleak")

NAME_HINTS = ("bbq", "ibbq", "xbbq", "inkbird")
START_TIMEOUT = 40.0
BLUETOOTH_HELP = """\
Bluetooth is not available: {reason}

Things to check on the Pi:
  rfkill list                      is Bluetooth blocked?  fix: sudo rfkill unblock bluetooth
  systemctl status bluetooth       is the Bluetooth service running?  fix: sudo systemctl restart bluetooth
  bluetoothctl show                is there an adapter, and is it powered?
  sudo systemctl stop bbq          the gateway and this tool should not scan at the same time
On a Mac, allow Bluetooth for your terminal in System Settings > Privacy & Security."""


@dataclass
class Hit:
    address: str
    name: str = ""
    is_thermometer: bool = False
    count: int = 0
    rssi: list[int] = field(default_factory=list)
    last_payload: str = ""
    last_probes: tuple[float | None, ...] = ()
    first_seen: datetime | None = None
    last_seen: datetime | None = None


def payload_hex(manufacturer_data: dict[int, bytes]) -> str:
    if not manufacturer_data:
        return ""
    company_id = list(manufacturer_data)[-1]
    return f"{int(company_id):04x}:{manufacturer_data[company_id].hex()}"


def fmt_probe(value: float | None) -> str:
    return "" if value is None else f"{value:.1f}"


def scanner_kwargs(adapter: str | None) -> dict:
    if not sys.platform.startswith("linux"):
        return {}
    # Without DuplicateData BlueZ suppresses repeated identical adverts, which
    # makes the packet rate meaningless when temperatures are steady.
    bluez: dict = {"filters": {"DuplicateData": True}}
    if adapter:
        bluez["adapter"] = adapter
    return {"bluez": bluez}


async def run(args: argparse.Namespace) -> int:
    hits: dict[str, Hit] = {}
    writer = None
    handle = None

    if args.csv:
        path = Path(args.csv).expanduser()
        handle = path.open("w", newline="")
        writer = csv.writer(handle)
        writer.writerow(
            ["utc_time", "address", "name", "rssi_dbm", "manufacturer", "payload_len",
             "probe1_c", "probe2_c", "probe3_c", "probe4_c"]
        )
        print(f"Logging to {path}")

    def on_detection(device, adv) -> None:
        name = device.name or adv.local_name or ""
        manufacturer = dict(adv.manufacturer_data or {})
        frame = decode(manufacturer)
        named = any(hint in name.lower() for hint in NAME_HINTS)
        if frame is None and not named and not args.all:
            return

        now = datetime.now(timezone.utc)
        hit = hits.setdefault(device.address, Hit(address=device.address))
        hit.name = hit.name or name
        hit.is_thermometer = hit.is_thermometer or frame is not None
        hit.count += 1
        hit.rssi.append(adv.rssi)
        hit.last_payload = payload_hex(manufacturer) or hit.last_payload
        if frame is not None:
            hit.last_probes = frame.probes
        hit.first_seen = hit.first_seen or now
        hit.last_seen = now

        if writer:
            probes = frame.probes if frame else (None,) * 4
            writer.writerow(
                [now.isoformat(timespec="milliseconds"), device.address, name, adv.rssi,
                 payload_hex(manufacturer), sum(len(v) for v in manufacturer.values()),
                 *(fmt_probe(p) for p in probes)]
            )
            handle.flush()

        if args.verbose:
            probes = " ".join(fmt_probe(p) or "--" for p in hit.last_probes) if frame else ""
            print(f"{adv.rssi:>4} dBm  {device.address}  {name!r}  {probes}")

    print(f"Scanning for {args.duration}s. Close BBQ Go. Ctrl-C to stop early.", flush=True)
    scanner = BleakScanner(detection_callback=on_detection, **scanner_kwargs(args.adapter))
    try:
        await asyncio.wait_for(scanner.start(), START_TIMEOUT)
    except Exception as exc:
        if handle:
            handle.close()
        reason = (f"it did not respond within {START_TIMEOUT:.0f} s" if isinstance(exc, asyncio.TimeoutError)
                  else f"{type(exc).__name__}: {exc}")
        print(BLUETOOTH_HELP.format(reason=reason), file=sys.stderr)
        return 1
    try:
        await asyncio.sleep(args.duration)
    except asyncio.CancelledError:
        pass
    finally:
        try:
            await asyncio.wait_for(scanner.stop(), 10)
        except Exception:
            pass
        if handle:
            handle.close()
        summarise(hits, args.csv)
    return 0


def summarise(hits: dict[str, Hit], csv_path: str | None) -> None:
    if hits:
        print("\nDevices seen")
        print(f"{'address':<38}{'rssi avg':>9}{'min':>6}{'max':>6}{'pkts':>7}  name")
        for hit in sorted(hits.values(), key=lambda h: statistics.fmean(h.rssi), reverse=True):
            tag = "  <- IBT-4XS frame" if hit.is_thermometer else ""
            print(f"{hit.address:<38}{statistics.fmean(hit.rssi):>8.1f}{min(hit.rssi):>6}"
                  f"{max(hit.rssi):>6}{hit.count:>7}  {hit.name}{tag}")

    thermometers = [h for h in hits.values() if h.is_thermometer]
    if not thermometers:
        print(
            "\nNo IBT-4XS advertisement seen. The verdict is only given for the thermometer.\n"
            "  - Is the thermometer powered on and its display lit?\n"
            "  - Is BBQ Go open and connected? Close it: connected devices stop advertising.\n"
            "  - Bluetooth blocked? try: rfkill list  /  bluetoothctl show\n"
            "  - Re-run with --all --verbose to see every device in range."
        )
        return

    ranked = sorted(thermometers, key=lambda h: statistics.fmean(h.rssi), reverse=True)
    for best in ranked:
        avg = statistics.fmean(best.rssi)
        duration = (best.last_seen - best.first_seen).total_seconds()
        print(f"\nThermometer: {best.address} {best.name!r}")
        print(f"  average RSSI : {avg:.1f} dBm  (range {min(best.rssi)} .. {max(best.rssi)})")
        print(f"  packets      : {best.count}")
        if duration >= 5:
            rate = best.count / duration
            print(f"  rate         : {rate:.1f}/s over {duration:.0f}s")
            if rate < 0.3:
                print("  note         : low packet rate, expect gaps in history")
        if best.last_probes:
            print("  probes (C)   : " + "  ".join(fmt_probe(p) or "--" for p in best.last_probes))
        print(f"  last payload : {best.last_payload}")
        print(f"  verdict      : {verdict(avg)}")

    print("\nAdd to /etc/bbq/config.toml (rename as you like), then: sudo systemctl restart bbq")
    for number, hit in enumerate(ranked, start=1):
        print(f'\n[[thermometers]]\nname = "Thermometer {number}"\naddress = "{hit.address}"')

    if csv_path:
        print(f"\nCSV written to {csv_path} - compare a second run from another spot,\n"
              f"or replay it into the gateway: python -m bbq --replay {csv_path}")


def verdict(avg: float) -> str:
    if avg >= -80:
        return "excellent (>= -80 dBm). Leave the Pi here."
    if avg >= -88:
        return "good (-80..-88 dBm). Expect the odd missed packet; fine for cooking."
    if avg >= -93:
        return ("marginal (-88..-93 dBm). Move the Pi closer, or add a USB Bluetooth dongle "
                "with an external antenna and set adapter = \"hci1\".")
    return "poor (< -93 dBm). Move the Pi or use a USB dongle with an antenna near the window."


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--duration", type=int, default=120, help="seconds to scan (default 120)")
    parser.add_argument("--csv", help="write every advertisement to this CSV file")
    parser.add_argument("--adapter", help="Bluetooth adapter on Linux, e.g. hci1 (default: system default)")
    parser.add_argument("--all", action="store_true", help="log every BLE device, not just the thermometer")
    parser.add_argument("--verbose", action="store_true", help="print each advertisement as it arrives")
    args = parser.parse_args()

    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
