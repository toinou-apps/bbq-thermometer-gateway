"""Routes radio frames to thermometers and owns what they share: history
storage, notifications, healthchecks, presets."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from typing import Any

from .config import Config
from .decoder import Frame
from .device import Device, device_id
from .models import Action, Notice
from .notify import HealthPinger, Notifier
from .presets import Presets
from .settings import Settings
from .store import Store

log = logging.getLogger(__name__)

PURGE_INTERVAL = 24 * 3600
TEST_NOTICE_INTERVAL = 30.0
UNKNOWN_FORGET_SECONDS = 600
MAX_UNKNOWN = 10


class RateLimited(Exception):
    pass


class Gateway:
    def __init__(
        self,
        cfg: Config,
        store: Store,
        notifier: Notifier,
        pinger: HealthPinger,
        *,
        source: str = "ble",
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
    ):
        self.cfg = cfg
        self.store = store
        self.notifier = notifier
        self.pinger = pinger
        self.source = source
        self.clock = clock
        self.wall = wall
        self.presets = Presets(store)
        # Page-editable alert timings, applied to cfg before anything reads it.
        self.settings = Settings(cfg, store)
        self.devices: dict[str, Device] = {}
        self._by_address: dict[str, Device] = {}
        # address -> (monotonic time last heard, rssi), for IBT-4XS units
        # that are not in the config: shown on the page so they can be added.
        self.unknown: dict[str, tuple[float, int | None]] = {}
        # Bluetooth radio health for the page: ok is None until the scanner
        # has either started or failed.
        self.radio: dict[str, Any] = {"ok": None, "error": None}

        locked = store.get_setting("locked_address")
        # With named thermometers only those are used; without, the first one
        # heard is adopted (and remembered), as in single-thermometer setups.
        self.auto_lock = not cfg.devices
        if cfg.devices:
            multi = len(cfg.devices) > 1
            for dc in cfg.devices:
                self._add(dc.name, dc.address, multi=multi, legacy=dc.address == locked)
        elif locked:
            self._add("Thermometer", locked, multi=False, legacy=True)

        self._last_flush = clock()
        self._last_purge = float("-inf")
        self._last_test_notice = float("-inf")
        self._tasks: set[asyncio.Task] = set()
        self._ticker: asyncio.Task | None = None

    def _add(self, name: str, address: str, *, multi: bool, legacy: bool) -> Device:
        if legacy:
            # Cooks recorded before multi-thermometer support belong to it.
            self.store.adopt_cooks(address.upper())
        device = Device(self.cfg, self.store, name=name, address=address, multi=multi, legacy=legacy,
                        clock=self.clock, wall=self.wall, notify=self._notify, cook_changed=self._cook_changed)
        self.devices[device.id] = device
        self._by_address[device.address] = device
        return device

    def device(self, device_id: str) -> Device:
        return self.devices[device_id]  # KeyError -> 404 in the web layer

    def device_by_address(self, address: str | None) -> Device | None:
        return self._by_address.get(address.upper()) if address else None

    # lifecycle -------------------------------------------------------------

    async def start(self) -> None:
        await self.notifier.start()
        await self.pinger.start()
        for device in self.devices.values():
            if device.tracker.active:
                log.info("%s: resuming cook %s", device.name, device.cook_id)
        if self._any_cook():
            await self.pinger.set_active(True)
        self._ticker = asyncio.create_task(self._tick_loop(), name="gateway-tick")

    async def stop(self) -> None:
        if self._ticker:
            self._ticker.cancel()
            await asyncio.gather(self._ticker, return_exceptions=True)
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.pinger.stop()
        await self.notifier.stop()
        self.store.close()

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _notify(self, notices: list[Notice]) -> None:
        for notice in notices:
            log.info("alert %s: %s", notice.key, notice.title)
            self.notifier.send(notice)

    def _any_cook(self) -> bool:
        return any(d.tracker.active for d in self.devices.values())

    def _cook_changed(self) -> None:
        # healthchecks: pinged while any thermometer is cooking.
        self._spawn(self.pinger.set_active(self._any_cook()))

    # radio input -----------------------------------------------------------

    def set_radio(self, ok: bool, error: str | None = None) -> None:
        self.radio = {"ok": ok, "error": None if ok else error}

    def on_frame(self, address: str, frame: Frame, rssi: int | None) -> None:
        # Called from the Bluetooth stack's callback: never let an error here
        # (e.g. SD card full) propagate into the radio loop.
        try:
            self._on_frame(address.upper(), frame, rssi)
        except Exception:
            log.exception("failed to handle a frame")

    def _on_frame(self, address: str, frame: Frame, rssi: int | None) -> None:
        device = self._by_address.get(address)
        if device is None:
            if self.auto_lock and not self.devices:
                self.store.set_setting("locked_address", address)
                log.info("locked onto thermometer %s", address)
                device = self._add("Thermometer", address, multi=False, legacy=True)
            else:
                if address in self.unknown or len(self.unknown) < MAX_UNKNOWN:
                    if address not in self.unknown:
                        log.info("ignoring IBT-4XS %s: not in [[thermometers]]", address)
                    self.unknown[address] = (self.clock(), rssi)
                return
        device.on_frame(frame, rssi)

    # periodic --------------------------------------------------------------

    async def _tick_loop(self) -> None:
        while True:
            try:
                self.tick()
            except Exception:
                log.exception("tick failed")
            await asyncio.sleep(1)

    def tick(self) -> None:
        now = self.clock()
        for device in list(self.devices.values()):
            try:
                device.tick()
            except Exception:
                log.exception("%s: tick failed", device.name)
        for address, (seen, _) in list(self.unknown.items()):
            if now - seen > UNKNOWN_FORGET_SECONDS:
                del self.unknown[address]
        if now - self._last_flush >= self.cfg.storage.flush_seconds:
            self._last_flush = now
            self.store.flush()
        if now - self._last_purge >= PURGE_INTERVAL:
            self._last_purge = now
            removed = self.store.purge(self.wall() - self.cfg.storage.retention_days * 86400)
            if removed:
                log.info("purged %d old cook(s)", removed)

    # actions ---------------------------------------------------------------

    def apply_preset(self, device_id: str, probe: int, preset_id: str, rename: bool = True) -> None:
        device = self.device(device_id)
        preset = self.presets.get(preset_id)  # KeyError if unknown
        if rename:
            device.set_name(probe, preset["name"])
        device.set_probe_alert(probe, preset["mode"], preset["target"], preset["low"], preset["high"],
                               preset_id=preset_id)

    def test_notification(self) -> None:
        now = self.clock()
        if now - self._last_test_notice < TEST_NOTICE_INTERVAL:
            raise RateLimited(f"wait {TEST_NOTICE_INTERVAL - (now - self._last_test_notice):.0f} s "
                              "before sending another test")
        self._last_test_notice = now
        url = self.cfg.web.public_url
        self.notifier.send(Notice(
            key="test", title="BBQ gateway test", priority=4, tags=("tada",), click=url + "/",
            message="If you can read this, notifications work. Tap the button to check the "
                    "Pi is reachable from this phone.",
            actions=(Action("view", "Open BBQ page", url + "/", clear=False),),
        ))

    def cook_summary(self, cook: dict[str, Any]) -> dict[str, Any]:
        """A cook for the History page: thermometer, names, stats."""
        address = cook.get("device")
        device = self.device_by_address(address)
        names = cook.get("probe_names") or (device.names if device else list(self.cfg.probe_names))
        return {
            "id": cook["id"], "started_at": cook["started_at"], "ended_at": cook["ended_at"],
            "end_reason": cook["end_reason"], "name": cook.get("name"), "notes": cook.get("notes"),
            "device_id": device.id if device else (device_id(address) if address else None),
            "device_name": device.name if device else (address or "Thermometer"),
            "probe_names": names, "sample_count": cook.get("sample_count"),
            "stats": self.store.cook_stats(cook["id"], self.wall()),
        }

    def device_names(self) -> dict[str, str]:
        """address -> thermometer name, for labelling history."""
        return {d.address: d.name for d in self.devices.values()}

    # read model ------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        now = self.clock()
        return {
            "now": self.wall(),
            "source": self.source,
            "public_url": self.cfg.web.public_url,
            "radio": dict(self.radio),
            # True when no thermometers are named in the config: the first
            # IBT-4XS heard is adopted.
            "auto_lock": self.auto_lock,
            "devices": [d.state() for d in self.devices.values()],
            "unknown_devices": [
                {"address": address, "rssi": rssi, "seen_ago": now - seen}
                for address, (seen, rssi) in sorted(self.unknown.items())
            ],
            "presets": self.presets.list(),
            "rules": {
                **self.settings.values(),
                "new_cook_gap_minutes": self.cfg.cook.new_cook_gap_minutes,
                "trend_min_minutes": self.cfg.alerts.trend_min_minutes,
            },
            "notify": self.notifier.status(),
            "healthchecks": self.pinger.status(),
        }
