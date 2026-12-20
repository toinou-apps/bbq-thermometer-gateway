"""HTTP API and static UI."""

from __future__ import annotations

import asyncio
import csv
import io
import ipaddress
import json
import logging
import math
import socket
from urllib.parse import quote, urlsplit
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiohttp import web

from . import PROBE_COUNT
from .alerts import validate, validate_drop
from .gateway import Conflict, Gateway, RateLimited
from .updater import CheckTooSoon, UpdateError

log = logging.getLogger(__name__)

STATIC = Path(__file__).parent / "static"
GATEWAY = web.AppKey("gateway", Gateway)
ALLOWED_HOSTS = web.AppKey("allowed_hosts", frozenset)
SSE_STOP = web.AppKey("sse_stop", asyncio.Event)
SSE_INTERVAL = 1.0


def allowed_hosts(public_url: str, extra: list[str], hostname: str | None = None) -> frozenset[str]:
    hostname = (hostname or socket.gethostname()).lower().split(".")[0]
    names = {"localhost", hostname, f"{hostname}.local", *(h.lower() for h in extra)}
    public = urlsplit(public_url).hostname
    if public:
        names.add(public.lower())
    return frozenset(names)


def host_ok(host_header: str, allowed: frozenset[str]) -> bool:
    """Defence against DNS rebinding: only answer to names we know.

    A rebinding page uses its own domain name, so IP literals are safe to
    accept, and so are Tailscale MagicDNS names for one of our host names.
    """
    host = host_header.strip()
    if host.startswith("["):
        host = host[1:host.find("]")] if "]" in host else ""
    elif host.count(":") == 1:
        host = host.split(":")[0]
    host = host.lower().rstrip(".")
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if host in allowed:
        return True
    return host.endswith(".ts.net") and host.split(".")[0] in allowed


@web.middleware
async def host_guard(request: web.Request, handler):
    if not host_ok(request.headers.get("Host", ""), request.app[ALLOWED_HOSTS]):
        return web.json_response(
            {"error": "unknown host name; add it to [web] allowed_hosts in config.toml"}, status=421)
    return await handler(request)


@web.middleware
async def csrf_guard(request: web.Request, handler):
    # A custom header forces a CORS preflight for cross-site requests, which
    # this server never approves, so other websites cannot drive these POSTs.
    if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get("X-BBQ") != "1":
        return web.json_response({"error": "missing X-BBQ header"}, status=403)
    return await handler(request)


def _error(message: str, status: int = 400) -> web.Response:
    return web.json_response({"error": message}, status=status)


async def _body(request: web.Request) -> dict[str, Any]:
    if not request.can_read_body:
        return {}
    try:
        data = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise web.HTTPBadRequest(text=json.dumps({"error": "body must be JSON"}), content_type="application/json")
    if not isinstance(data, dict):
        raise web.HTTPBadRequest(text=json.dumps({"error": "body must be a JSON object"}),
                                 content_type="application/json")
    return data


def _number(data: dict, key: str) -> float | None:
    value = data.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{key} must be a number or null")
    return float(value)


def _probe(request: web.Request) -> int:
    try:
        return int(request.match_info["probe"])
    except ValueError:
        raise ValueError("probe must be 1..4")


def _device(request: web.Request):
    try:
        return request.app[GATEWAY].device(request.match_info["device"])
    except KeyError:
        raise web.HTTPNotFound(text=json.dumps({"error": "no such thermometer"}), content_type="application/json")


def _cook_id(request: web.Request) -> int:
    gw = request.app[GATEWAY]
    try:
        cook_id = int(request.match_info["cook"])
    except ValueError:
        raise web.HTTPNotFound()
    if gw.store.get_cook(cook_id) is None:
        raise web.HTTPNotFound()
    return cook_id


# read ------------------------------------------------------------------------

async def index(request: web.Request) -> web.StreamResponse:
    page = STATIC / "index.html"
    if not page.exists():
        return web.Response(text="UI files missing; the API is at /api/state")
    return web.FileResponse(page, headers={"Cache-Control": "no-cache"})


async def healthz(request: web.Request) -> web.Response:
    return web.json_response({"ok": True})


async def state(request: web.Request) -> web.Response:
    return web.json_response(request.app[GATEWAY].state())


async def events(request: web.Request) -> web.StreamResponse:
    gw = request.app[GATEWAY]
    resp = web.StreamResponse(headers={
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
    })
    await resp.prepare(request)
    stop = request.app[SSE_STOP]
    try:
        while not stop.is_set():
            await resp.write(f"event: state\ndata: {json.dumps(gw.state())}\n\n".encode())
            try:
                await asyncio.wait_for(stop.wait(), timeout=SSE_INTERVAL)
            except asyncio.TimeoutError:
                pass
    except ConnectionResetError:
        pass
    return resp


async def cooks(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    return web.json_response({"cooks": [gw.cook_summary(c) for c in gw.store.list_cooks()]})


async def cook_detail(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    cook_id = _cook_id(request)
    return web.json_response({**gw.cook_summary(gw.store.get_cook(cook_id)),
                              "events": gw.store.events(cook_id)})


async def cook_update(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    cook_id = _cook_id(request)
    data = await _body(request)
    fields: dict[str, Any] = {}
    for key, limit in (("name", 60), ("notes", 2000)):
        if key in data:
            value = data[key]
            if value is not None and not isinstance(value, str):
                return _error(f"{key} must be text or null")
            value = " ".join((value or "").split()) if key == "name" else (value or "").strip()
            if len(value) > limit:
                return _error(f"{key} must be at most {limit} characters")
            fields[key] = value or None
    if not fields:
        return _error("send name and/or notes")
    gw.store.update_cook(cook_id, **fields)
    return web.json_response({"ok": True, "cook": gw.cook_summary(gw.store.get_cook(cook_id))})


async def cook_delete(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    cook_id = _cook_id(request)
    try:
        gw.store.delete_cook(cook_id)
    except ValueError as exc:
        return _error(str(exc), status=409)
    return web.json_response({"ok": True})


async def add_device(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    data = await _body(request)
    try:
        device = gw.register(data.get("address"), data.get("name"))
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True, "device": {"id": device.id, "name": device.name,
                                                     "address": device.address}})


async def update_device(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    device = _device(request)
    data = await _body(request)
    try:
        gw.rename_device(device.id, data.get("name"))
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True})


async def remove_device(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    device = _device(request)
    try:
        gw.unregister(device.id)
    except Conflict as exc:
        return _error(str(exc), status=409)
    return web.json_response({"ok": True})


async def get_settings(request: web.Request) -> web.Response:
    return web.json_response(request.app[GATEWAY].settings.describe())


async def set_settings(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    data = await _body(request)
    try:
        gw.settings.update(data)
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True, **gw.settings.describe()})


async def samples(request: web.Request) -> web.Response:
    cook_id = _cook_id(request)
    since = request.query.get("since")
    try:
        since_ts = float(since) if since else None
    except ValueError:
        return _error("since must be a unix timestamp")
    rows = request.app[GATEWAY].store.samples(cook_id, since_ts)
    return web.json_response({"cook_id": cook_id, "samples": [[ts, *probes] for ts, probes, _ in rows]})


async def cook_csv(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    cook_id = _cook_id(request)
    buf = io.StringIO()
    writer = csv.writer(buf)
    cook = gw.store.get_cook(cook_id)
    device = gw.device_by_address(cook["device"])
    probe_names = cook.get("probe_names") or (device.names if device else gw.cfg.probe_names)
    writer.writerow(["time_utc", *(f"{name} (C)" for name in probe_names), "rssi_dbm"])
    for ts, probes, rssi in gw.store.samples(cook_id):
        stamp = datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")
        writer.writerow([stamp, *("" if p is None else p for p in probes), "" if rssi is None else rssi])
    started = datetime.fromtimestamp(cook["started_at"]).strftime("%Y-%m-%d_%H%M")
    label = "".join(ch if ch.isalnum() else "-" for ch in device.name).strip("-") + "-" if device else ""
    filename = f"{label}cook-{cook_id}-{started}.csv"
    # Header bytes are read as Latin-1 by browsers, so the plain filename must
    # be ASCII; filename* (RFC 6266) carries accented thermometer names.
    plain = filename.encode("ascii", "ignore").decode().lstrip("-")
    return web.Response(
        text=buf.getvalue(), content_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(filename)}"},
    )


# write -----------------------------------------------------------------------

async def set_probe(request: web.Request) -> web.Response:
    """Configure one probe: {"name"?, "mode"?: off|target|range, "target", "low", "high"}."""
    data = await _body(request)
    gw = _device(request)
    try:
        probe = _probe(request)
        if not 1 <= probe <= PROBE_COUNT:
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
            # Only the fields sent change; null resets a field to the default.
            current = gw.alerts.probes[probe - 1]
            drop = (raw["enabled"] if "enabled" in raw else current.drop_enabled,
                    _number(raw, "c") if "c" in raw else current.drop_c,
                    _number(raw, "minutes") if "minutes" in raw else current.drop_minutes)
            validate_drop(*drop)
        alert = None
        if "mode" in data:
            if not isinstance(data["mode"], str):
                raise ValueError("mode must be off, target or range")
            alert = (data["mode"], _number(data, "target"), _number(data, "low"), _number(data, "high"))
            validate(*alert)  # check everything before changing anything
        if "name" in data:
            gw.set_name(probe, data["name"])
        if alert:
            gw.set_probe_alert(probe, *alert)
        if drop is not None:
            gw.set_drop(probe, *drop)
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True})


def _preset_values(data: dict) -> tuple:
    return (data.get("mode"), _number(data, "target"), _number(data, "low"), _number(data, "high"))


async def list_presets(request: web.Request) -> web.Response:
    return web.json_response({"presets": request.app[GATEWAY].presets.list()})


async def create_preset(request: web.Request) -> web.Response:
    data = await _body(request)
    try:
        preset = request.app[GATEWAY].presets.create(data.get("name"), *_preset_values(data))
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True, "preset": preset})


async def update_preset(request: web.Request) -> web.Response:
    data = await _body(request)
    try:
        preset = request.app[GATEWAY].presets.update(
            request.match_info["preset"], name=data.get("name"),
            values=_preset_values(data) if "mode" in data else None)
    except KeyError:
        return _error("no such preset", status=404)
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True, "preset": preset})


async def duplicate_preset(request: web.Request) -> web.Response:
    try:
        preset = request.app[GATEWAY].presets.duplicate(request.match_info["preset"])
    except KeyError:
        return _error("no such preset", status=404)
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True, "preset": preset})


async def delete_preset(request: web.Request) -> web.Response:
    try:
        request.app[GATEWAY].presets.delete(request.match_info["preset"])
    except KeyError:
        return _error("no such preset", status=404)
    return web.json_response({"ok": True})


async def apply_preset(request: web.Request) -> web.Response:
    data = await _body(request)
    device = _device(request)
    rename = data.get("rename", True)
    try:
        if not isinstance(rename, bool):
            raise ValueError("rename must be true or false")
        if not isinstance(data.get("preset_id"), str):
            raise ValueError("preset_id is required")
        request.app[GATEWAY].apply_preset(device.id, _probe(request), data["preset_id"], rename)
    except KeyError:
        return _error("no such preset", status=404)
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True})


async def ack(request: web.Request) -> web.Response:
    try:
        done = _device(request).ack(_probe(request))
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True, "changed": done})


async def snooze(request: web.Request) -> web.Response:
    try:
        done = _device(request).snooze(_probe(request))
    except ValueError as exc:
        return _error(str(exc))
    return web.json_response({"ok": True, "changed": done})


async def cook_start(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "changed": _device(request).start_cook()})


async def cook_end(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "changed": _device(request).end_cook("manual")})


async def cook_resume(request: web.Request) -> web.Response:
    body = await _body(request)
    cook_id = body.get("cook_id")
    if not isinstance(cook_id, int) or isinstance(cook_id, bool):
        return _error("cook_id must be a number")
    try:
        _device(request).resume_cook(cook_id)
    except ValueError as exc:
        return _error(str(exc), status=409)
    return web.json_response({"ok": True, "changed": True})


async def cook_keep_new(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "changed": _device(request).keep_new_cook()})


async def test_notification(request: web.Request) -> web.Response:
    gw = request.app[GATEWAY]
    if not gw.notifier.cfg.enabled:
        return _error("ntfy topic is not configured in config.toml", status=409)
    try:
        gw.test_notification()
    except RateLimited as exc:
        return _error(str(exc), status=429)
    return web.json_response({"ok": True})


async def update_check(request: web.Request) -> web.Response:
    try:
        await request.app[GATEWAY].check_update()
    except CheckTooSoon as exc:
        return _error(str(exc), status=429)
    except UpdateError as exc:
        return _error(str(exc), status=409)
    return web.json_response({"ok": True, "update": request.app[GATEWAY].updater.status()})


async def update_install(request: web.Request) -> web.Response:
    try:
        when = request.app[GATEWAY].install_update()
    except UpdateError as exc:
        return _error(str(exc), status=409)
    return web.json_response({"ok": True, "when": when})


async def update_cancel(request: web.Request) -> web.Response:
    return web.json_response({"ok": True, "changed": request.app[GATEWAY].updater.cancel_after_cook()})


async def _revalidate_static(request: web.Request, response: web.StreamResponse) -> None:
    # After an update the phone must not keep running old page scripts: make
    # the browser check (cheap 304 if unchanged) instead of trusting its cache.
    if request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"


async def _stop_streams(app: web.Application) -> None:
    app[SSE_STOP].set()


def make_app(gateway: Gateway, hostname: str | None = None) -> web.Application:
    app = web.Application(middlewares=[host_guard, csrf_guard])
    app[GATEWAY] = gateway
    app[ALLOWED_HOSTS] = allowed_hosts(gateway.cfg.web.public_url, gateway.cfg.web.allowed_hosts, hostname)
    app[SSE_STOP] = asyncio.Event()
    app.on_shutdown.append(_stop_streams)
    app.on_response_prepare.append(_revalidate_static)
    r = app.router
    r.add_get("/", index)
    r.add_get("/healthz", healthz)
    r.add_get("/api/state", state)
    r.add_get("/api/events", events)
    r.add_get("/api/cooks", cooks)
    r.add_get("/api/cooks/{cook}", cook_detail)
    r.add_post("/api/cooks/{cook}", cook_update)
    r.add_delete("/api/cooks/{cook}", cook_delete)
    r.add_get("/api/settings", get_settings)
    r.add_post("/api/settings", set_settings)
    r.add_get("/api/cooks/{cook}/samples", samples)
    r.add_get("/api/cooks/{cook}/csv", cook_csv)
    r.add_post("/api/devices", add_device)
    r.add_post("/api/devices/{device}", update_device)
    r.add_delete("/api/devices/{device}", remove_device)
    r.add_post("/api/devices/{device}/probes/{probe}", set_probe)
    r.add_post("/api/devices/{device}/probes/{probe}/preset", apply_preset)
    r.add_get("/api/presets", list_presets)
    r.add_post("/api/presets", create_preset)
    r.add_post("/api/presets/{preset}", update_preset)
    r.add_post("/api/presets/{preset}/duplicate", duplicate_preset)
    r.add_delete("/api/presets/{preset}", delete_preset)
    r.add_post("/api/devices/{device}/probes/{probe}/ack", ack)
    r.add_post("/api/devices/{device}/probes/{probe}/snooze", snooze)
    r.add_post("/api/devices/{device}/cook/start", cook_start)
    r.add_post("/api/devices/{device}/cook/end", cook_end)
    r.add_post("/api/devices/{device}/cook/resume", cook_resume)
    r.add_post("/api/devices/{device}/cook/keep-new", cook_keep_new)
    r.add_post("/api/test-notification", test_notification)
    r.add_post("/api/update/check", update_check)
    r.add_post("/api/update/install", update_install)
    r.add_post("/api/update/cancel", update_cancel)
    if STATIC.exists():
        r.add_static("/static", STATIC)
    return app
