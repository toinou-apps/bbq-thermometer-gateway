"""Routes radio frames to thermometers and owns what they share: history
storage, notifications, healthchecks, presets."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from typing import Any

from . import __version__
from .config import Config
from .decoder import Frame
from .device import Device, device_id
from .models import Action, Notice
from .notify import HealthPinger, Notifier
from .presets import Presets
from .settings import Settings
from .store import Store
from .updater import UpdateError, Updater

log = logging.getLogger(__name__)

PURGE_INTERVAL = 24 * 3600
TEST_NOTICE_INTERVAL = 30.0
UNKNOWN_FORGET_SECONDS = 600
MAX_UNKNOWN = 10


class RateLimited(Exception):
    pass


class Conflict(Exception):
    """A request that cannot be done in the current state (HTTP 409)."""


MAX_DEVICES = 8
_ADDRESS = re.compile(r"[0-9A-F]{2}(:[0-9A-F]{2}){5}|[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}")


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
        updater: Updater | None = None,
        boot_id: str | None = None,
    ):
        self.cfg = cfg
        # No updater given (tests, tools): one that never goes online.
        self.updater = updater or Updater(cfg.updates, ".", fetch=None, installer_present=lambda: False,
                                                 remember_install=False)
        self.store = store
        self.notifier = notifier
        self.pinger = pinger
        self.source = source
        # Tells a restart of the service (same boot) from a reboot; None: treat every start as a reboot.
        self.boot_id = boot_id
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

        # Registered thermometers: those in config.toml plus those added on
        # the page. Only registered ones are used; others nearby are listed
        # in self.unknown. With nothing registered at all, the first one heard
        # is adopted (and registered).
        self._locked = store.get_setting("locked_address")
        page = store.get_setting("devices")
        if page is None:
            # Before page registration existed, an auto-locked thermometer was
            # remembered as locked_address: it becomes a registered one.
            page = [] if cfg.devices or not self._locked else [{"address": self._locked, "name": "Thermometer"}]
            store.set_setting("devices", page)
        self._page_devices: list[dict[str, str]] = [d for d in page if isinstance(d, dict) and d.get("address")]
        self._renamed: dict[str, str] = store.get_setting("device_names") or {}
        self._sources: dict[str, str] = {}
        for dc in cfg.devices:
            self._add(dc.name, dc.address, source="config")
        for item in self._page_devices:
            if item["address"].upper() not in self._by_address:
                self._add(item.get("name") or "Thermometer", item["address"], source="page")
        self._relabel()
        self._end_orphan_cooks()

        self._last_flush = clock()
        self._last_purge = float("-inf")
        self._last_test_notice = float("-inf")
        self._tasks: set[asyncio.Task] = set()
        self._ticker: asyncio.Task | None = None

    @property
    def auto_lock(self) -> bool:
        return not self.devices

    def _add(self, name: str, address: str, *, source: str) -> Device:
        address = address.upper()
        legacy = address == (self._locked or "").upper()
        if legacy:
            # Cooks recorded before multi-thermometer support belong to it.
            self.store.adopt_cooks(address)
        name = self._renamed.get(address, name)
        device = Device(self.cfg, self.store, name=name, address=address, multi=False, legacy=legacy,
                        clock=self.clock, wall=self.wall, notify=self._notify, cook_changed=self._cook_changed,
                        boot_id=self.boot_id)
        self.devices[device.id] = device
        self._by_address[device.address] = device
        self._sources[device.id] = source
        return device

    def _relabel(self) -> None:
        """Notification titles name the thermometer only when there are several."""
        multi = len(self.devices) > 1
        for device in self.devices.values():
            device.alerts.label = device.name if multi else ""

    def _end_orphan_cooks(self) -> None:
        """A cook left running by a thermometer that is no longer registered."""
        while True:
            cook = next((c for c in self.store.list_cooks(limit=1000)
                         if c["ended_at"] is None and self.device_by_address(c.get("device")) is None), None)
            if cook is None:
                return
            log.info("ending cook %s: its thermometer is no longer registered", cook["id"])
            self.store.end_cook(cook["id"], self.wall(), "removed")

    def _save_page_devices(self) -> None:
        self.store.set_setting("devices", self._page_devices)

    def _check_name(self, name: Any, ignore: str | None = None) -> str:
        if not isinstance(name, str):
            raise ValueError("name must be text")
        name = " ".join(name.split())
        if not 1 <= len(name) <= 24:
            raise ValueError("name must be 1 to 24 characters")
        for device in self.devices.values():
            if device.id != ignore and device.name.casefold() == name.casefold():
                raise ValueError(f'a thermometer called "{device.name}" already exists')
        return name

    # registration ----------------------------------------------------------

    def register(self, address: Any, name: Any) -> Device:
        if not isinstance(address, str) or not _ADDRESS.fullmatch(address.strip().upper()):
            raise ValueError("address must look like AA:BB:CC:DD:EE:FF")
        address = address.strip().upper()
        if address in self._by_address:
            raise ValueError(f"{address} is already registered as {self._by_address[address].name}")
        if len(self.devices) >= MAX_DEVICES:
            raise ValueError(f"at most {MAX_DEVICES} thermometers")
        name = self._check_name(name)
        self._page_devices.append({"address": address, "name": name})
        self._save_page_devices()
        self._renamed.pop(address, None)
        self.store.set_setting("device_names", self._renamed)
        self.unknown.pop(address, None)
        device = self._add(name, address, source="page")
        self._relabel()
        log.info("registered thermometer %s as %s", address, name)
        return device

    def rename_device(self, device_id: str, name: Any) -> None:
        device = self.device(device_id)
        device.name = self._check_name(name, ignore=device_id)
        self._renamed[device.address] = device.name
        self.store.set_setting("device_names", self._renamed)
        for item in self._page_devices:
            if item["address"].upper() == device.address:
                item["name"] = device.name
        self._save_page_devices()
        self._relabel()

    def unregister(self, device_id: str) -> None:
        device = self.device(device_id)
        if self._sources.get(device_id) == "config":
            raise Conflict(f"{device.name} is listed in config.toml: remove it there")
        if device.tracker.active:
            raise Conflict(f"End the cook on {device.name} first")
        self._page_devices = [d for d in self._page_devices if d["address"].upper() != device.address]
        self._save_page_devices()
        # Keep the name so its past cooks are still labelled.
        self._renamed[device.address] = device.name
        self.store.set_setting("device_names", self._renamed)
        del self.devices[device_id]
        del self._by_address[device.address]
        self._sources.pop(device_id, None)
        self._relabel()
        log.info("removed thermometer %s (%s)", device.address, device.name)

    def device(self, device_id: str) -> Device:
        return self.devices[device_id]  # KeyError -> 404 in the web layer

    def device_by_address(self, address: str | None) -> Device | None:
        return self._by_address.get(address.upper()) if address else None

    # lifecycle -------------------------------------------------------------

    async def start(self) -> None:
        await self.notifier.start()
        await self.pinger.start()
        await self.updater.start()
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
        await self.updater.stop()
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
            if self.auto_lock:
                log.info("nothing registered: adopting thermometer %s", address)
                self._page_devices.append({"address": address, "name": "Thermometer"})
                self._save_page_devices()
                device = self._add("Thermometer", address, source="page")
                self._relabel()
            else:
                if address in self.unknown or len(self.unknown) < MAX_UNKNOWN:
                    if address not in self.unknown:
                        log.info("ignoring IBT-4XS %s: not registered", address)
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
        try:
            self.updater.install_if_waiting(self._any_cook())
        except Exception:
            log.exception("planned update failed")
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

    async def check_update(self) -> None:
        await self.updater.check_now()

    def install_update(self) -> str:
        """Ask the root job to install the latest release, now or once no cook is running.

        Returns "now" or "after_cook"; UpdateError says why not."""
        return self.updater.request_install(cooking=self._any_cook())

    def cook_summary(self, cook: dict[str, Any]) -> dict[str, Any]:
        """A cook for the History page: thermometer, names, stats."""
        address = cook.get("device")
        device = self.device_by_address(address)
        names = cook.get("probe_names") or (device.names if device else list(self.cfg.probe_names))
        fallback = self._renamed.get((address or "").upper()) or address or "Thermometer"
        return {
            "id": cook["id"], "started_at": cook["started_at"], "ended_at": cook["ended_at"],
            "end_reason": cook["end_reason"], "name": cook.get("name"), "notes": cook.get("notes"),
            "device_id": device.id if device else (device_id(address) if address else None),
            "device_name": device.name if device else fallback,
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
            "version": __version__,
            "units": self.cfg.alerts.units,
            "source": self.source,
            "public_url": self.cfg.web.public_url,
            "radio": dict(self.radio),
            # True when no thermometers are named in the config: the first
            # IBT-4XS heard is adopted.
            "auto_lock": self.auto_lock,
            "devices": [{**d.state(), "source": self._sources.get(d.id, "page"),
                         "removable": self._sources.get(d.id) != "config"} for d in self.devices.values()],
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
            "update": self.updater.status(),
        }
