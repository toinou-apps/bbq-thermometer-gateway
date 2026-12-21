"""One thermometer inside Home Assistant: Bluetooth in, the copied Device logic, entities out."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, UnitOfTemperature
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.storage import Store as HAStore

from .const import DOMAIN, EVENT_ALERT, SOURCE_SWITCH_SECONDS, STORAGE_KEY, STORAGE_VERSION, TICK_SECONDS, signal_update
from .core.config import Config
from .core.cook import read_boot_id
from .core.decoder import decode
from .core.device import Device
from .core.models import Notice
from .archive import FILE_NAME as ARCHIVE_FILE
from .archive import FLUSH_SECONDS as ARCHIVE_FLUSH_SECONDS
from .archive import PURGE_SECONDS, RETENTION_DAYS, HistoryArchive
from .core.presets import Presets
from .core.settings import Settings
from .memstore import Store
from .phone import PhoneNotifier
from .probes import ProbeSettings, event_type

_LOGGER = logging.getLogger(__name__)

def _monotonic() -> float:
    return time.monotonic()  # looked up on each call, so tests can freeze time


def _wall() -> float:
    return time.time()


@dataclass(frozen=True)
class AlertEvent:
    """One alert, as Home Assistant sees it (event entities, the bus event, notifications)."""

    type: str
    probe: int | None
    title: str
    message: str
    value: float | None = None
    notice: Notice | None = None


EventListener = Callable[[AlertEvent], None]


class SaveScheduler:
    """Saves the shared document at most `delay` seconds after a change.

    HA's async_delay_save pushes a pending write back on every new call, and
    a reading arrives every few seconds during a cook: the file would only be
    written once the thermometer went quiet. Here an earlier deadline always
    wins and a later one never postpones a pending save.
    """

    def __init__(self, hass: HomeAssistant, ha_store: HAStore, store_ref: Callable[[], Store]) -> None:
        self.hass = hass
        self.ha_store = ha_store
        self._store_ref = store_ref
        self._cancel: CALLBACK_TYPE | None = None
        self._due: float | None = None

    @callback
    def schedule(self, delay: float) -> None:
        due = self.hass.loop.time() + delay
        if self._cancel is not None and self._due is not None and self._due <= due:
            return
        if self._cancel is not None:
            self._cancel()
        self._due = due
        self._cancel = async_call_later(self.hass, delay, self._fire)

    @callback
    def _fire(self, _now: Any = None) -> None:
        self._cancel = None
        self._due = None
        # Serialised straight away in the event loop, so no copy is needed.
        self.ha_store.async_delay_save(self._store_ref().document, 0)

    @callback
    def flush(self) -> None:
        """Write now (or at Home Assistant's final write, when it is stopping)."""
        if self._cancel is not None:
            self._cancel()
        self._fire()


@dataclass
class DomainData:
    """Shared by every thermometer: the storage document and its save."""

    ha_store: HAStore
    store: Store
    saver: SaveScheduler
    archive: HistoryArchive
    boot_id: str | None
    # One config and one set of alert timings for every thermometer, as on the Pi.
    cfg: Config
    settings: Settings
    presets: Presets
    thermometers: dict[str, BBQThermometer] = field(default_factory=dict)

    @callback
    def relabel(self) -> None:
        """Alert titles name the thermometer only when there are several (as on the Pi)."""
        multi = len(self.thermometers) > 1
        for thermometer in self.thermometers.values():
            thermometer.device.alerts.label = thermometer.device.name if multi else ""


_LOAD_LOCK = f"{STORAGE_KEY}_load_lock"


async def async_get_domain_data(hass: HomeAssistant, key: Any) -> DomainData:
    """Load the shared storage once, however many entries set up at the same time."""
    data = hass.data.get(key)
    if isinstance(data, DomainData):
        return data
    lock: asyncio.Lock = hass.data.setdefault(_LOAD_LOCK, asyncio.Lock())
    async with lock:
        data = hass.data.get(key)
        if isinstance(data, DomainData):
            return data
        ha_store: HAStore = HAStore(hass, STORAGE_VERSION, STORAGE_KEY)
        saved = await ha_store.async_load()
        boot_id = await hass.async_add_executor_job(read_boot_id)

        archive = HistoryArchive(hass.config.path(ARCHIVE_FILE))
        highest = await archive.async_open()
        saver = SaveScheduler(hass, ha_store, lambda: store)
        store = Store(saved, saver.schedule, archive.record, min_next_id=highest + 1)
        unsubs = [
            async_track_time_interval(hass, lambda _now: archive.flush(),
                                      timedelta(seconds=ARCHIVE_FLUSH_SECONDS), name="bbq_thermometer archive flush"),
            async_track_time_interval(hass, lambda _now: archive.purge(time.time() - RETENTION_DAYS * 86400),
                                      timedelta(seconds=PURGE_SECONDS), name="bbq_thermometer archive purge"),
        ]
        archive.reconcile(store.data())
        archive.purge(time.time() - RETENTION_DAYS * 86400)

        async def on_stop(_event: Any) -> None:
            while unsubs:
                unsubs.pop()()
            saver.flush()
            await archive.async_close()

        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, on_stop)
        cfg = build_config(hass)
        data = DomainData(ha_store=ha_store, store=store, saver=saver, archive=archive, boot_id=boot_id,
                          cfg=cfg, settings=Settings(cfg, store), presets=Presets(store))
        hass.data[key] = data
        return data


def build_config(hass: HomeAssistant) -> Config:
    """The Pi's Config with Home Assistant's choices filled in."""
    cfg = Config()
    # Buttons and links in the Pi's notifications point at its web page, which
    # does not exist here: notifications get their buttons from notify.py.
    cfg.web.public_url = ""
    # Only for notification text; entities are always in °C and HA converts them.
    cfg.alerts.units = _units(hass)
    return cfg


def _units(hass: HomeAssistant) -> str:
    return "F" if hass.config.units.temperature_unit == UnitOfTemperature.FAHRENHEIT else "C"


class BBQThermometer:
    """Feeds one thermometer's adverts to its Device and ticks it every second."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, domain: DomainData, address: str,
                 cfg: Config) -> None:
        self.hass = hass
        self.entry = entry
        self.address = address.upper()
        self.cfg = cfg
        self.domain = domain
        self._listeners: list[EventListener] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self.phone = PhoneNotifier(hass, self)
        # The Bluetooth receiver (adapter or proxy) readings are taken from; see _on_advert.
        self._source: str | None = None
        self._source_seen = float("-inf")
        self.device = Device(
            cfg, domain.store, name=entry.title, address=self.address, multi=False, legacy=False,
            clock=_monotonic, wall=_wall, notify=self._on_notices,
            cook_changed=self._on_cook_changed, boot_id=domain.boot_id,
        )
        self.probe_settings = ProbeSettings(self.device)
        self._cook_active = self.device.tracker.active

    @property
    def signal(self) -> str:
        return signal_update(self.entry.entry_id)

    @callback
    def async_start(self) -> None:
        # Not async_register_callback: that skips adverts identical to the last
        # one, and a steady temperature would then look like a lost thermometer.
        self._unsubs.append(bluetooth.async_register_advertisement_callback(
            self.hass, self._on_advert, self.address))
        self._unsubs.append(async_track_time_interval(
            self.hass, self._on_tick, timedelta(seconds=TICK_SECONDS), name=f"{self.entry.title} tick"))
        self.phone.async_start()
        self._unsubs.append(self.phone.async_stop)
        self._unsubs.append(self.entry.add_update_listener(self._on_entry_updated))

    async def _on_entry_updated(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Renamed in Home Assistant (the entry's title): the page and alerts use the new name at once."""
        if entry.title != self.device.name:
            self.device.name = entry.title
            self.domain.relabel()
            self.async_refresh()

    @callback
    def async_stop(self) -> None:
        while self._unsubs:
            self._unsubs.pop()()
        self.device.save_runtime()

    @callback
    def add_event_listener(self, listener: EventListener) -> CALLBACK_TYPE:
        self._listeners.append(listener)

        @callback
        def remove() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return remove

    @callback
    def _on_advert(self, info: BluetoothServiceInfoBleak) -> None:
        frame = decode(info.manufacturer_data)
        if frame is None:
            return
        # This callback fires once per receiver that hears a packet. Stay with
        # one receiver while it keeps hearing the thermometer, so the signal
        # strength doesn't flap and a late copy can't replace a newer reading.
        now = _monotonic()
        if info.source != self._source and now - self._source_seen < SOURCE_SWITCH_SECONDS:
            return
        self._source = info.source
        self._source_seen = now
        try:
            self.device.on_frame(frame, info.rssi)
        except Exception:
            _LOGGER.exception("%s: failed to handle a reading", self.entry.title)

    @callback
    def _on_tick(self, _now: Any = None) -> None:
        self.cfg.alerts.units = _units(self.hass)
        try:
            self.device.tick()
        except Exception:
            _LOGGER.exception("%s: tick failed", self.entry.title)
        async_dispatcher_send(self.hass, self.signal)

    @callback
    def async_refresh(self) -> None:
        """Refresh the entities now (after a change made from Home Assistant)."""
        async_dispatcher_send(self.hass, self.signal)

    @callback
    def acknowledge(self, probe: int) -> bool:
        done = self.device.ack(probe)
        if done:
            self.phone.clear(f"target:{probe}")
        self.async_refresh()
        return done

    @callback
    def rename(self, name: str) -> None:
        """A new name from the page: the config entry's title and the device's, as renaming in HA does."""
        from homeassistant.helpers import device_registry as dr  # noqa: PLC0415

        self.device.name = name
        self.hass.config_entries.async_update_entry(self.entry, title=name)
        registry = dr.async_get(self.hass)
        found = registry.async_get_device_by_identifier((DOMAIN, self.address), self.entry.entry_id)
        if found is not None:
            # name_by_user (a rename in Home Assistant) would hide the new name: replace it too.
            registry.async_update_device(found.id, name=name, name_by_user=name if found.name_by_user else None)
        self.domain.relabel()
        self.async_refresh()

    @callback
    def apply_preset(self, probe: int, preset_id: str, rename: bool = True) -> None:
        """As the Pi's Gateway.apply_preset: KeyError for an unknown preset,
        ProbeSettingError for one that no longer validates."""
        preset = self.domain.presets.get(preset_id)
        self.probe_settings.apply_preset(probe, preset)
        if rename:
            self.device.set_name(probe, preset["name"])
        self.async_refresh()

    @callback
    def snooze(self, probe: int) -> bool:
        done = self.device.snooze(probe)
        if done:
            self.phone.clear(f"target:{probe}")
        self.async_refresh()
        return done

    @callback
    def _on_notices(self, notices: list[Notice]) -> None:
        for notice in notices:
            kind, probe = event_type(notice)
            value = self.device.latest[probe - 1] if probe else None
            self._emit(AlertEvent(kind, probe, notice.title, notice.message, value, notice))
            self.phone.send(notice)

    @callback
    def _emit(self, event: AlertEvent) -> None:
        _LOGGER.debug("%s: %s %s", self.entry.title, event.type, event.title)
        self.hass.bus.async_fire(EVENT_ALERT, {
            "entry_id": self.entry.entry_id,
            "thermometer": self.entry.title,
            "address": self.address,
            "type": event.type,
            "probe": event.probe,
            "temperature": event.value,
            "title": event.title,
            "message": event.message,
        })
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                _LOGGER.exception("%s: alert listener failed", self.entry.title)

    @callback
    def _on_cook_changed(self) -> None:
        active = self.device.tracker.active
        if active != self._cook_active:
            self._cook_active = active
            name = self.entry.title
            self._emit(AlertEvent("cook_started", None, f"{name}: cook started", "", None)
                       if active else AlertEvent("cook_ended", None, f"{name}: cook ended", "", None))
            if not active:
                # The cook's alerts are over; "Lost contact" stays, it says why a cook ended by itself.
                self.phone.clear_all_but("lost_contact")
        async_dispatcher_send(self.hass, self.signal)
