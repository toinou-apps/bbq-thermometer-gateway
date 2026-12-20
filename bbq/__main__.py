"""Run the gateway: python -m bbq --config /etc/bbq/config.toml"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys

from aiohttp import web

from . import config as config_mod
from .cook import read_boot_id
from .gateway import Gateway
from .notify import HealthPinger, Notifier
from .config import DeviceConfig
from .sources import SIM_NAMES, ReplayError, run_ble, run_replay, run_simulator, sim_address
from .store import Store
from .updater import Updater, github_latest
from .web import make_app

log = logging.getLogger("bbq")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="bbq", description=__doc__)
    p.add_argument("--config", help="path to config.toml (default: built-in defaults)")
    p.add_argument("--db", help="override [storage] path, e.g. ./dev.db for local testing")
    p.add_argument("--host", help="override [web] host")
    p.add_argument("--port", type=int, help="override [web] port")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--replay", metavar="CSV", help="replay a scan/scan.py CSV instead of using Bluetooth")
    src.add_argument("--simulate", action="store_true", help="generate a fake cook instead of using Bluetooth")
    p.add_argument("--devices", type=int, default=1, choices=range(1, 4), metavar="1-3",
                   help="number of thermometers to simulate (default 1)")
    p.add_argument("--speed", type=float, default=None,
                   help="replay/simulation speed factor (default 1 for replay, 60 for simulate)")
    p.add_argument("--log-level", default="INFO")
    p.add_argument("--pretend-update", metavar="VERSION", help=argparse.SUPPRESS)
    return p.parse_args(argv)


async def run(args: argparse.Namespace) -> None:
    cfg = config_mod.load(args.config)
    if args.db:
        cfg.storage.path = args.db
    if args.host:
        cfg.web.host = args.host
    if args.port:
        cfg.web.port = args.port

    source = "replay" if args.replay else "simulate" if args.simulate else "ble"
    if args.simulate and args.devices > 1 and not cfg.devices:
        cfg.devices = [DeviceConfig(SIM_NAMES[i], sim_address(i)) for i in range(args.devices)]
    store = Store(cfg.storage.path)
    state_dir = os.path.dirname(os.path.abspath(cfg.storage.path))
    if args.pretend_update:
        # Page testing: offer this version as if GitHub had it; "installing" only writes the request file.
        release = {"tag_name": args.pretend_update, "name": f"Version {args.pretend_update}",
                   "body": "Pretend release for testing the update card.", "html_url": "https://github.com"}

        async def fake_latest():
            return release

        updater = Updater(cfg.updates, state_dir, fetch=fake_latest, installer_present=lambda: True)
    else:
        updater = Updater(cfg.updates, state_dir, fetch=github_latest if source == "ble" else None)
    gateway = Gateway(cfg, store, Notifier(cfg.ntfy), HealthPinger(cfg.healthchecks), source=source,
                      boot_id=read_boot_id(),
                      updater=updater)
    if not cfg.ntfy.enabled:
        log.warning("ntfy topic not set: alerts will only show on the web page")

    # Short shutdown timeout: systemd must not SIGKILL us before the final
    # flush of buffered samples in gateway.stop().
    runner = web.AppRunner(make_app(gateway), shutdown_timeout=5)
    await runner.setup()
    site = web.TCPSite(runner, cfg.web.host, cfg.web.port)
    await site.start()
    log.info("web UI on http://%s:%d (public_url %s)", cfg.web.host, cfg.web.port, cfg.web.public_url)
    await gateway.start()

    if args.replay:
        gateway.set_radio(True)
        radio = run_replay(args.replay, gateway.on_frame, speed=args.speed or 1.0)
    elif args.simulate:
        gateway.set_radio(True)
        radio = run_simulator(gateway.on_frame, speed=args.speed or 60.0, devices=args.devices)
    else:
        radio = run_ble(cfg.thermometer.adapter, gateway.on_frame, gateway.set_radio)
    radio_task = asyncio.create_task(radio, name="radio")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)

    done, _ = await asyncio.wait({radio_task, asyncio.create_task(stop.wait())},
                                 return_when=asyncio.FIRST_COMPLETED)
    log.info("shutting down")
    radio_task.cancel()
    await asyncio.gather(radio_task, return_exceptions=True)
    await runner.cleanup()
    await gateway.stop()
    if radio_task in done and not radio_task.cancelled() and radio_task.exception():
        raise radio_task.exception()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=args.log_level.upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        asyncio.run(run(args))
    except config_mod.ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except (ReplayError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
