"""The Pi's web page inside Home Assistant: its JSON API, its live updates, its files.

The page (page/, a byte-for-byte copy of bbq/static/) is shown in a sidebar
panel (panel.py). It asks for the same API as on the Pi (bbq/web.py), here
under /api/bbq_thermometer and behind Home Assistant's login; live state
comes over Home Assistant's websocket instead of server-sent events. Each
handler mirrors the Pi's, with the same JSON in and out and the same error
texts; what only makes sense on a Pi (adding thermometers by address, ntfy,
self-update) answers with where to do it in Home Assistant instead.

The cook history is read from the archive (archive.py) on its own thread;
everything else is the live objects, in the event loop.
"""

from __future__ import annotations

import csv
import io
import json
import math
from datetime import datetime, timezone
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import logging

import voluptuous as vol
from aiohttp import web

from homeassistant.components import bluetooth, websocket_api
from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval

from .const import DOMAIN
from .core import PROBE_COUNT
from .core.alerts import validate, validate_drop
from .core.device import device_id as make_device_id
from .phone import CONF_NOTIFY
from .probes import ProbeSettingError

if TYPE_CHECKING:
    from .archive import ArchiveStore
    from .runtime import BBQThermometer, DomainData

_LOGGER = logging.getLogger(__name__)

API = "/api/bbq_thermometer"
STATE_INTERVAL = 1.0  # seconds, as the Pi's server-sent events
NAME_MAX = 24
RENAMED_KEY = "device_names"  # the Pi's setting key for the same thing
DEVICES_HELP = ("Thermometers are added in Home Assistant: Settings › Devices & services › Add integration › "
                "BBQ Thermometer, or from the Discovered card when one is heard.")
NOTIFY_HELP = ("Phones are chosen in Home Assistant: Settings › Devices & services › BBQ Thermometer › "
               "Configure › Phone notifications.")


class PageError(Exception):
    def __init__(self, message: str, status: int = HTTPStatus.BAD_REQUEST) -> None:
        super().__init__(message)
        self.status = status


def _domain(hass: HomeAssistant) -> DomainData:
    from . import DATA  # noqa: PLC0415 - avoids an import cycle

    domain = hass.data.get(DATA)
    if domain is None:
        raise PageError("no thermometer is set up", HTTPStatus.SERVICE_UNAVAILABLE)
    return domain


# The page's gateway ----------------------------------------------------------------------------

class PageGateway:
    """What bbq/web.py asks of the Pi's Gateway, for Home Assistant's thermometers."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.version = "0"

    @property
    def domain(self) -> DomainData:
        return _domain(self.hass)

    def thermometers(self) -> list[BBQThermometer]:
        return sorted(self.domain.thermometers.values(), key=lambda t: t.device.name.casefold())

    def thermometer(self, device_id: str) -> BBQThermometer:
        for thermometer in self.domain.thermometers.values():
            if thermometer.device.id == device_id:
                return thermometer
        raise PageError("no such thermometer", HTTPStatus.NOT_FOUND)

    def _radio(self) -> dict[str, Any]:
        count = bluetooth.async_scanner_count(self.hass, connectable=False)
        if count:
            return {"ok": True, "error": None}
        return {"ok": False, "error": "Home Assistant has no Bluetooth adapter or proxy working"}

    def _notify(self) -> dict[str, Any]:
        phones: list[str] = []
        for thermometer in self.thermometers():
            for service in thermometer.entry.options.get(CONF_NOTIFY, []):
                name = service.removeprefix("mobile_app_").replace("_", " ")
                label = f"{name} ({thermometer.device.name})" if len(self.domain.thermometers) > 1 else name
                if label not in phones:
                    phones.append(label)
        return {"enabled": bool(phones), "phones": phones, "help": NOTIFY_HELP}

    def state(self) -> dict[str, Any]:
        domain = self.domain
        cfg = domain.cfg
        return {
            "now": datetime.now(timezone.utc).timestamp(),
            "version": self.version,
            "units": cfg.alerts.units,
            "source": "home_assistant",
            "public_url": "",
            "radio": self._radio(),
            "auto_lock": False,
            "devices": [{**t.device.state(), "source": "home_assistant", "removable": False}
                        for t in self.thermometers()],
            "devices_help": DEVICES_HELP,
            "unknown_devices": [],
            "presets": domain.presets.list(),
            "rules": {
                **domain.settings.values(),
                "new_cook_gap_minutes": cfg.cook.new_cook_gap_minutes,
                "trend_min_minutes": cfg.alerts.trend_min_minutes,
            },
            "notify": self._notify(),
            "healthchecks": {},
            "update": {},
        }

    def device_map(self) -> dict[str, dict[str, Any]]:
        """address -> id, name and probe names, for labelling history on the archive's thread."""
        return {t.address: {"id": t.device.id, "name": t.device.name, "names": list(t.device.names)}
                for t in self.domain.thermometers.values()}

    def default_names(self) -> list[str]:
        return list(self.domain.cfg.probe_names)

    def refresh_all(self) -> None:
        for thermometer in self.domain.thermometers.values():
            thermometer.async_refresh()


def cook_summary(store: ArchiveStore, cook: dict[str, Any], devices: dict[str, dict[str, Any]],
                 renamed: dict[str, str], default_names: list[str], now: float) -> dict[str, Any]:
    """As bbq/gateway.py cook_summary; runs on the archive's thread."""
    address = cook.get("device")
    device = devices.get((address or "").upper())
    names = cook.get("probe_names") or (device["names"] if device else default_names)
    fallback = renamed.get((address or "").upper()) or address or "Thermometer"
    return {
        "id": cook["id"], "started_at": cook["started_at"], "ended_at": cook["ended_at"],
        "end_reason": cook["end_reason"], "name": cook.get("name"), "notes": cook.get("notes"),
        "device_id": device["id"] if device else (make_device_id(address) if address else None),
        "device_name": device["name"] if device else fallback,
        "probe_names": names, "sample_count": cook.get("sample_count"),
        "stats": store.cook_stats(cook["id"], now),
    }


def _renamed(hass: HomeAssistant) -> dict[str, str]:
    """address -> name of thermometers since removed, so their past cooks stay labelled (as on the Pi)."""
    return dict(_domain(hass).store.get_setting(RENAMED_KEY) or {})


# Request helpers (as bbq/web.py) ----------------------------------------------------------------

async def _body(request: web.Request) -> dict[str, Any]:
    if not request.can_read_body:
        return {}
    try:
        data = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise PageError("body must be JSON") from exc
    if not isinstance(data, dict):
        raise PageError("body must be a JSON object")
    return data


def _number(data: dict, key: str) -> float | None:
    value = data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{key} must be a number or null")
    return float(value)


def _probe(value: str) -> int:
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError("probe must be 1..4") from exc


def _cook_id(value: str) -> int:
    """A cook id from the URL: digits only, and within what the archive (SQLite) can hold."""
    if not value.isascii() or not value.isdigit() or not 0 < int(value) < 2**63:
        raise PageError("not found", HTTPStatus.NOT_FOUND)
    return int(value)


def _ok(**extra: Any) -> web.Response:
    return web.json_response({"ok": True, **extra})


ADMIN_ONLY = "Only a Home Assistant administrator can change this"


def _admin(handler):
    """Changes to the setup (names, alert settings, presets, history): administrators only,
    as Home Assistant's own options and device settings. Running a cook is for everyone.
    403 with the page's JSON error, not Home Assistant's 401, which would count as a failed login."""
    import functools  # noqa: PLC0415

    @functools.wraps(handler)
    async def check(self, request: web.Request, *args, **kwargs):
        user = request.get("hass_user")
        if user is None or not user.is_admin:
            return web.json_response({"error": ADMIN_ONLY}, status=HTTPStatus.FORBIDDEN)
        return await handler(self, request, *args, **kwargs)

    return check


class _View(HomeAssistantView):
    """A page API view: PageError and ValueError become the Pi's {"error": ...} answers."""

    requires_auth = True

    def __init__(self, gateway: PageGateway) -> None:
        self.gw = gateway

    @property
    def hass(self) -> HomeAssistant:
        return self.gw.hass

    async def _run(self, coro) -> web.Response:
        try:
            return await coro
        except PageError as exc:
            return web.json_response({"error": str(exc)}, status=exc.status)
        except ProbeSettingError as exc:
            return web.json_response({"error": _setting_message(exc)}, status=HTTPStatus.BAD_REQUEST)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    async def _archive(self, fn):
        from .archive import HistoryUnavailable  # noqa: PLC0415

        try:
            return await self.gw.domain.archive.async_run(fn)
        except HistoryUnavailable as exc:
            raise PageError("the cook history is not available", HTTPStatus.SERVICE_UNAVAILABLE) from exc

    async def _existing_cook(self, raw: str) -> dict[str, Any]:
        cook_id = _cook_id(raw)
        cook = await self._archive(lambda s: s.get_cook(cook_id))
        if cook is None:
            raise PageError("not found", HTTPStatus.NOT_FOUND)
        return cook


_SETTING_MESSAGES = {
    "invalid_mode": "mode must be off, target or range",
    "target_missing": "set a target first",
    "range_missing": "set a low and/or high first",
    "range_order": "low must be below high",
    "temperature_out_of_bounds": "temperatures must be between {min} and {max} °C",
}


def _setting_message(exc: ProbeSettingError) -> str:
    if exc.translation_key == "invalid_setting":
        return exc.placeholders.get("error", "invalid setting")
    return _SETTING_MESSAGES.get(exc.translation_key, exc.translation_key).format(**exc.placeholders)


# Read ----------------------------------------------------------------------------------------

class StateView(_View):
    url = f"{API}/state"
    name = "api:bbq_thermometer:state"

    async def get(self, request: web.Request) -> web.Response:
        async def run():
            return web.json_response(self.gw.state())
        return await self._run(run())


class CooksView(_View):
    url = f"{API}/cooks"
    name = "api:bbq_thermometer:cooks"

    async def get(self, request: web.Request) -> web.Response:
        async def run():
            devices, renamed = self.gw.device_map(), _renamed(self.hass)
            names, now = self.gw.default_names(), datetime.now(timezone.utc).timestamp()
            cooks = await self._archive(lambda s: [cook_summary(s, c, devices, renamed, names, now)
                                                   for c in s.list_cooks()])
            return web.json_response({"cooks": cooks})
        return await self._run(run())


class CookView(_View):
    url = API + "/cooks/{cook}"
    name = "api:bbq_thermometer:cook"

    async def get(self, request: web.Request, cook: str) -> web.Response:
        async def run():
            found = await self._existing_cook(cook)
            devices, renamed = self.gw.device_map(), _renamed(self.hass)
            names, now = self.gw.default_names(), datetime.now(timezone.utc).timestamp()
            detail = await self._archive(lambda s: {**cook_summary(s, found, devices, renamed, names, now),
                                                    "events": s.events(found["id"])})
            return web.json_response(detail)
        return await self._run(run())

    async def post(self, request: web.Request, cook: str) -> web.Response:
        async def run():
            found = await self._existing_cook(cook)
            data = await _body(request)
            fields: dict[str, Any] = {}
            for key, limit in (("name", 60), ("notes", 2000)):
                if key in data:
                    value = data[key]
                    if value is not None and not isinstance(value, str):
                        raise PageError(f"{key} must be text or null")
                    value = " ".join((value or "").split()) if key == "name" else (value or "").strip()
                    if len(value) > limit:
                        raise PageError(f"{key} must be at most {limit} characters")
                    fields[key] = value or None
            if not fields:
                raise PageError("send name and/or notes")
            store = self.gw.domain.store
            if store.get_cook(found["id"]) is not None:
                store.update_cook(found["id"], **fields)  # also written to the archive, in order
            else:
                await self._archive(lambda s: s.update_cook(found["id"], **fields))
            devices, renamed = self.gw.device_map(), _renamed(self.hass)
            names, now = self.gw.default_names(), datetime.now(timezone.utc).timestamp()
            summary = await self._archive(lambda s: cook_summary(s, s.get_cook(found["id"]), devices, renamed,
                                                                 names, now))
            return _ok(cook=summary)
        return await self._run(run())

    @_admin
    async def delete(self, request: web.Request, cook: str) -> web.Response:
        async def run():
            found = await self._existing_cook(cook)
            store = self.gw.domain.store
            try:
                if store.get_cook(found["id"]) is not None:
                    store.delete_cook(found["id"])
                await self._archive(lambda s: s.delete_cook(found["id"]))
            except ValueError as exc:
                raise PageError(str(exc), HTTPStatus.CONFLICT) from exc
            # Save now: after a crash, the archive would otherwise take the cook back from the last save.
            self.gw.domain.saver.flush()
            return _ok()
        return await self._run(run())


class SamplesView(_View):
    url = API + "/cooks/{cook}/samples"
    name = "api:bbq_thermometer:samples"

    async def get(self, request: web.Request, cook: str) -> web.Response:
        async def run():
            found = await self._existing_cook(cook)
            since = request.query.get("since")
            try:
                since_ts = float(since) if since else None
            except ValueError as exc:
                raise PageError("since must be a unix timestamp") from exc
            rows = await self._archive(lambda s: s.samples(found["id"], since_ts))
            return web.json_response({"cook_id": found["id"],
                                      "samples": [[ts, *probes] for ts, probes, _ in rows]})
        return await self._run(run())


class CsvView(_View):
    url = API + "/cooks/{cook}/csv"
    name = "api:bbq_thermometer:csv"

    async def get(self, request: web.Request, cook: str) -> web.Response:
        async def run():
            found = await self._existing_cook(cook)
            device = self.gw.device_map().get((found.get("device") or "").upper())
            names = found.get("probe_names") or (device["names"] if device else self.gw.default_names())
            text = await self._archive(lambda s: _csv(s.samples(found["id"]), names))
            local = datetime.fromtimestamp(found["started_at"], timezone.utc).astimezone(
                _tz(self.hass)).strftime("%Y-%m-%d_%H%M")
            label = ("".join(ch if ch.isalnum() else "-" for ch in device["name"]).strip("-") + "-"
                     if device else "")
            filename = f"{label}cook-{found['id']}-{local}.csv"
            plain = filename.encode("ascii", "ignore").decode().lstrip("-")
            return web.Response(
                text=text, content_type="text/csv",
                headers={"Content-Disposition":
                         f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(filename)}"})
        return await self._run(run())


def _csv(rows, names: list[str]) -> str:
    """As the Pi's CSV; built on the archive's thread, as a long cook has tens of thousands of rows."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["time_utc", *(f"{name} (C)" for name in names), "rssi_dbm"])
    for ts, probes, rssi in rows:
        stamp = datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")
        writer.writerow([stamp, *("" if p is None else p for p in probes), "" if rssi is None else rssi])
    return buf.getvalue()


def _tz(hass: HomeAssistant):
    from homeassistant.util import dt as dt_util  # noqa: PLC0415

    return dt_util.get_time_zone(hass.config.time_zone) or timezone.utc


class SettingsView(_View):
    url = f"{API}/settings"
    name = "api:bbq_thermometer:settings"

    async def get(self, request: web.Request) -> web.Response:
        async def run():
            return web.json_response(self.gw.domain.settings.describe())
        return await self._run(run())

    @_admin
    async def post(self, request: web.Request) -> web.Response:
        async def run():
            data = await _body(request)
            if "units" in data:
                # Home Assistant's unit system decides; the page follows it.
                raise PageError("units follow Home Assistant: Settings › System › General › Unit system")
            settings = self.gw.domain.settings
            settings.update(data)
            return _ok(**settings.describe())
        return await self._run(run())


# Thermometers ----------------------------------------------------------------------------------

class DevicesView(_View):
    url = f"{API}/devices"
    name = "api:bbq_thermometer:devices"

    async def post(self, request: web.Request) -> web.Response:
        return web.json_response({"error": DEVICES_HELP}, status=HTTPStatus.CONFLICT)


class DeviceView(_View):
    url = API + "/devices/{device}"
    name = "api:bbq_thermometer:device"

    @_admin
    async def post(self, request: web.Request, device: str) -> web.Response:
        async def run():
            thermometer = self.gw.thermometer(device)
            data = await _body(request)
            name = data.get("name")
            if not isinstance(name, str):
                raise ValueError("name must be text")
            name = " ".join(name.split())
            if not 1 <= len(name) <= NAME_MAX:
                raise ValueError(f"name must be 1 to {NAME_MAX} characters")
            for other in self.gw.thermometers():
                if other is not thermometer and other.device.name.casefold() == name.casefold():
                    raise ValueError(f'a thermometer called "{other.device.name}" already exists')
            thermometer.rename(name)
            return _ok()
        return await self._run(run())

    async def delete(self, request: web.Request, device: str) -> web.Response:
        return web.json_response(
            {"error": "Remove thermometers in Home Assistant: Settings › Devices & services › BBQ Thermometer"},
            status=HTTPStatus.CONFLICT)


class ProbeView(_View):
    url = API + "/devices/{device}/probes/{probe}"
    name = "api:bbq_thermometer:probe"

    async def post(self, request: web.Request, device: str, probe: str) -> web.Response:
        """As bbq/web.py set_probe; the alert goes through the probe settings HA's entities show."""
        async def run():
            data = await _body(request)
            thermometer = self.gw.thermometer(device)
            dev = thermometer.device
            number = _probe(probe)
            if not 1 <= number <= PROBE_COUNT:
                raise ValueError(f"probe must be 1..{PROBE_COUNT}")
            if "name" in data and not isinstance(data["name"], str):
                raise ValueError("name must be text")
            drop = None
            if "drop" in data:
                raw = data["drop"]
                if not isinstance(raw, dict) or set(raw) - {"enabled", "c", "minutes"}:
                    raise ValueError("drop must be an object with enabled, c and/or minutes")
                if raw.get("enabled") is not None and not isinstance(raw.get("enabled"), bool):
                    raise ValueError("drop enabled must be true, false or null")
                current = dev.alerts.probes[number - 1]
                drop = (raw["enabled"] if "enabled" in raw else current.drop_enabled,
                        _number(raw, "c") if "c" in raw else current.drop_c,
                        _number(raw, "minutes") if "minutes" in raw else current.drop_minutes)
                validate_drop(*drop)
            alert = None
            if "mode" in data:
                if not isinstance(data["mode"], str):
                    raise ValueError("mode must be off, target or range")
                alert = (data["mode"], _number(data, "target"), _number(data, "low"), _number(data, "high"))
                validate(*alert)  # check everything before changing anything (the Pi's messages)
            if "name" in data:
                dev.set_name(number, data["name"])
            if alert:
                mode, target, low, high = alert
                # Only the selected mode's values: the others stay remembered for HA's number entities.
                fields = {"target": target} if mode == "target" else {"low": low, "high": high} \
                    if mode == "range" else {}
                thermometer.probe_settings.set_probe(number, mode, **fields)
            if drop is not None:
                dev.set_drop(number, *drop)
            thermometer.async_refresh()
            return _ok()
        return await self._run(run())


class ProbePresetView(_View):
    url = API + "/devices/{device}/probes/{probe}/preset"
    name = "api:bbq_thermometer:probe_preset"

    async def post(self, request: web.Request, device: str, probe: str) -> web.Response:
        async def run():
            data = await _body(request)
            thermometer = self.gw.thermometer(device)
            rename = data.get("rename", True)
            if not isinstance(rename, bool):
                raise ValueError("rename must be true or false")
            if not isinstance(data.get("preset_id"), str):
                raise ValueError("preset_id is required")
            try:
                thermometer.apply_preset(_probe(probe), data["preset_id"], rename)
            except KeyError as exc:
                raise PageError("no such preset", HTTPStatus.NOT_FOUND) from exc
            return _ok()
        return await self._run(run())


class _ProbeAction(_View):
    action = ""

    async def post(self, request: web.Request, device: str, probe: str) -> web.Response:
        async def run():
            thermometer = self.gw.thermometer(device)
            done = getattr(thermometer, self.action)(_probe(probe))
            return _ok(changed=done)
        return await self._run(run())


class AckView(_ProbeAction):
    url = API + "/devices/{device}/probes/{probe}/ack"
    name = "api:bbq_thermometer:ack"
    action = "acknowledge"


class SnoozeView(_ProbeAction):
    url = API + "/devices/{device}/probes/{probe}/snooze"
    name = "api:bbq_thermometer:snooze"
    action = "snooze"


class CookActionView(_View):
    url = API + "/devices/{device}/cook/{action}"
    name = "api:bbq_thermometer:cook_action"

    async def post(self, request: web.Request, device: str, action: str) -> web.Response:
        async def run():
            thermometer = self.gw.thermometer(device)
            dev = thermometer.device
            if action == "start":
                changed = dev.start_cook()
            elif action == "end":
                changed = dev.end_cook("manual")
            elif action == "keep-new":
                changed = dev.keep_new_cook()
            elif action == "resume":
                body = await _body(request)
                cook_id = body.get("cook_id")
                if not isinstance(cook_id, int) or isinstance(cook_id, bool):
                    raise PageError("cook_id must be a number")
                try:
                    dev.resume_cook(cook_id)
                except ValueError as exc:
                    raise PageError(str(exc), HTTPStatus.CONFLICT) from exc
                changed = True
            else:
                raise PageError("not found", HTTPStatus.NOT_FOUND)
            thermometer.async_refresh()
            return _ok(changed=changed)
        return await self._run(run())


# Presets ----------------------------------------------------------------------------------------

def _preset_values(data: dict) -> tuple:
    return (data.get("mode"), _number(data, "target"), _number(data, "low"), _number(data, "high"))


class PresetsView(_View):
    url = f"{API}/presets"
    name = "api:bbq_thermometer:presets"

    async def get(self, request: web.Request) -> web.Response:
        async def run():
            return web.json_response({"presets": self.gw.domain.presets.list()})
        return await self._run(run())

    @_admin
    async def post(self, request: web.Request) -> web.Response:
        async def run():
            data = await _body(request)
            preset = self.gw.domain.presets.create(data.get("name"), *_preset_values(data))
            self.gw.refresh_all()
            return _ok(preset=preset)
        return await self._run(run())


class PresetView(_View):
    url = API + "/presets/{preset}"
    name = "api:bbq_thermometer:preset"

    @_admin
    async def post(self, request: web.Request, preset: str) -> web.Response:
        async def run():
            data = await _body(request)
            try:
                updated = self.gw.domain.presets.update(
                    preset, name=data.get("name"), values=_preset_values(data) if "mode" in data else None)
            except KeyError as exc:
                raise PageError("no such preset", HTTPStatus.NOT_FOUND) from exc
            self.gw.refresh_all()
            return _ok(preset=updated)
        return await self._run(run())

    @_admin
    async def delete(self, request: web.Request, preset: str) -> web.Response:
        async def run():
            try:
                self.gw.domain.presets.delete(preset)
            except KeyError as exc:
                raise PageError("no such preset", HTTPStatus.NOT_FOUND) from exc
            self.gw.refresh_all()
            return _ok()
        return await self._run(run())


class PresetDuplicateView(_View):
    url = API + "/presets/{preset}/duplicate"
    name = "api:bbq_thermometer:preset_duplicate"

    @_admin
    async def post(self, request: web.Request, preset: str) -> web.Response:
        async def run():
            try:
                copy = self.gw.domain.presets.duplicate(preset)
            except KeyError as exc:
                raise PageError("no such preset", HTTPStatus.NOT_FOUND) from exc
            self.gw.refresh_all()
            return _ok(preset=copy)
        return await self._run(run())


# Pi only ----------------------------------------------------------------------------------------

class PiOnlyView(_View):
    """Test notification and software update: done by Home Assistant here."""

    url = API + "/{what:(test-notification|update/check|update/install|update/cancel)}"
    name = "api:bbq_thermometer:pi_only"

    async def post(self, request: web.Request, what: str) -> web.Response:
        message = (NOTIFY_HELP if what == "test-notification"
                   else "Updates come through HACS in Home Assistant")
        return web.json_response({"error": message}, status=HTTPStatus.CONFLICT)


VIEWS = (StateView, CooksView, CookView, SamplesView, CsvView, SettingsView, DevicesView, DeviceView, ProbeView,
         ProbePresetView, AckView, SnoozeView, CookActionView, PresetsView, PresetView, PresetDuplicateView,
         PiOnlyView)


# Live state over the websocket (the Pi's /api/events) ---------------------------------------------

@callback
def _register_ws(hass: HomeAssistant, gateway: PageGateway) -> None:
    @websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/subscribe"})
    @callback
    def subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
        failed: list[bool] = []  # log a failure once, not every second

        @callback
        def send(_now: Any = None) -> None:
            try:
                state = gateway.state()
            except PageError:
                return  # no thermometer loaded right now; the page shows it as offline
            except Exception:
                if not failed:
                    _LOGGER.exception("The BBQ page's live state failed")
                    failed.append(True)
                return
            failed.clear()
            connection.send_message(websocket_api.event_message(msg["id"], state))

        connection.subscriptions[msg["id"]] = async_track_time_interval(
            hass, send, _interval(), name="bbq_thermometer page state")
        connection.send_result(msg["id"])
        send()

    websocket_api.async_register_command(hass, subscribe)


def _interval():
    from datetime import timedelta  # noqa: PLC0415

    return timedelta(seconds=STATE_INTERVAL)


async def async_setup_page(hass: HomeAssistant) -> PageGateway:
    """Register the API views and the websocket command (once, at integration setup)."""
    from homeassistant.loader import async_get_integration  # noqa: PLC0415

    gateway = PageGateway(hass)
    gateway.version = str((await async_get_integration(hass, DOMAIN)).version or "0")
    for view in VIEWS:
        hass.http.register_view(view(gateway))
    _register_ws(hass, gateway)
    return gateway
