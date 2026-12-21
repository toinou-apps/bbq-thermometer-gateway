"""Load config.toml. Every key has a default so a minimal file works."""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from . import PROBE_COUNT


class ConfigError(ValueError):
    pass


@dataclass
class ThermometerConfig:
    address: str = ""  # legacy single-thermometer setting; prefer [[thermometers]]
    adapter: str = ""  # empty: system default (hci0)


@dataclass
class DeviceConfig:
    name: str
    address: str


MAX_DEVICES = 8


@dataclass
class WebConfig:
    host: str = "0.0.0.0"
    port: int = 8080
    # Base URL your phone uses to reach the Pi (e.g. the Tailscale MagicDNS
    # name). Used for notification links and action buttons.
    public_url: str = "http://bbq-pi:8080"
    # Extra host names the web server answers to (protection against DNS
    # rebinding). IP addresses, localhost, this Pi's hostname, hostname.local,
    # the public_url host and <hostname>.*.ts.net are always allowed.
    allowed_hosts: list[str] = field(default_factory=list)


@dataclass
class StorageConfig:
    path: str = "/var/lib/bbq/bbq.db"
    sample_seconds: int = 5
    flush_seconds: int = 30
    retention_days: int = 365


@dataclass
class CookConfig:
    stale_seconds: int = 30
    lost_contact_minutes: float = 5.0
    auto_end_minutes: float = 120.0
    new_cook_gap_minutes: float = 30.0


@dataclass
class AlertConfig:
    # How temperatures are shown on the page and in notifications: "C" or "F".
    # Everything is stored and configured in °C either way.
    units: str = "C"
    repeat_minutes: float = 2.0
    max_repeats: int = 15
    rearm_hysteresis_c: float = 2.0
    snooze_minutes: float = 5.0
    # The pit must stay outside its band this long before alerting, so
    # opening the lid does not page you.
    pit_grace_seconds: int = 120
    # Rise rate for the "ready at" estimate: best-fit line over this window,
    # shown once at least trend_min_minutes of readings are available.
    trend_window_minutes: float = 20.0
    trend_min_minutes: float = 5.0
    # One heads-up notification this long before the estimated target time (0 = off).
    heads_up_minutes: float = 15.0
    # Drop alert: a probe falls drop_c below its peak of the last drop_minutes
    # and stays there drop_grace_seconds (so a lid opening does not page you).
    drop_c: float = 5.0
    drop_minutes: float = 10.0
    drop_grace_seconds: int = 120


@dataclass
class NtfyConfig:
    server: str = "https://ntfy.sh"
    topic: str = ""
    token: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.topic)


@dataclass
class HealthchecksConfig:
    ping_url: str = ""
    api_key: str = ""
    api_url: str = "https://healthchecks.io"
    interval_seconds: int = 60

    @property
    def enabled(self) -> bool:
        return bool(self.ping_url)

    @property
    def check_uuid(self) -> str:
        match = _UUID.search(self.ping_url)
        return match.group(0) if match else ""


@dataclass
class UpdatesConfig:
    # Look for a newer release on GitHub and offer it in Settings.
    check: bool = True
    check_hours: int = 12


_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


@dataclass
class Config:
    thermometer: ThermometerConfig = field(default_factory=ThermometerConfig)
    web: WebConfig = field(default_factory=WebConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    cook: CookConfig = field(default_factory=CookConfig)
    alerts: AlertConfig = field(default_factory=AlertConfig)
    ntfy: NtfyConfig = field(default_factory=NtfyConfig)
    healthchecks: HealthchecksConfig = field(default_factory=HealthchecksConfig)
    updates: UpdatesConfig = field(default_factory=UpdatesConfig)
    probe_names: list[str] = field(default_factory=lambda: [f"Probe {i + 1}" for i in range(PROBE_COUNT)])
    # Named thermometers. Empty: lock onto the first IBT-4XS heard.
    devices: list[DeviceConfig] = field(default_factory=list)


def _section(cls, data: Any, name: str):
    if not isinstance(data, dict):
        raise ConfigError(f"[{name}] must be a table (section), got {data!r}")
    known = {f.name: f for f in fields(cls)}
    unknown = set(data) - set(known)
    if unknown:
        raise ConfigError(f"[{name}] unknown key(s): {', '.join(sorted(unknown))}")
    obj = cls()
    for key, value in data.items():
        setattr(obj, key, _coerce(getattr(obj, key), value, f"[{name}] {key}"))
    return obj


def _coerce(default: Any, value: Any, label: str) -> Any:
    if isinstance(default, bool):
        ok = isinstance(value, bool)
    elif isinstance(default, float):
        ok = isinstance(value, (int, float)) and not isinstance(value, bool)
        value = float(value) if ok else value
    elif isinstance(default, int):
        ok = isinstance(value, int) and not isinstance(value, bool)
    elif isinstance(default, list):
        ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
    else:
        ok = isinstance(value, type(default))
    if not ok:
        raise ConfigError(f"{label} must be {type(default).__name__}, got {value!r}")
    return value


def parse(data: dict[str, Any]) -> Config:
    sections = {
        "thermometer": ThermometerConfig, "web": WebConfig, "storage": StorageConfig,
        "cook": CookConfig, "alerts": AlertConfig, "ntfy": NtfyConfig,
        "healthchecks": HealthchecksConfig, "updates": UpdatesConfig,
    }
    unknown = set(data) - set(sections) - {"probes", "thermometers"}
    if unknown:
        raise ConfigError(f"unknown section(s): {', '.join(sorted(unknown))}")
    cfg = Config(**{name: _section(cls, data.get(name, {}), name) for name, cls in sections.items()})

    probes = data.get("probes", {})
    if not isinstance(probes, dict):
        raise ConfigError("[probes] must be a table (section)")
    names = probes.get("names")
    if names is not None:
        if not isinstance(names, list) or len(names) != PROBE_COUNT or not all(isinstance(n, str) for n in names):
            raise ConfigError(f"[probes] names must be a list of {PROBE_COUNT} strings")
        cfg.probe_names = names

    cfg.thermometer.address = cfg.thermometer.address.strip().upper()
    cfg.devices = _devices(data.get("thermometers", []), cfg.thermometer.address)
    cfg.web.public_url = cfg.web.public_url.rstrip("/")
    cfg.ntfy.server = cfg.ntfy.server.rstrip("/")
    cfg.healthchecks.api_url = cfg.healthchecks.api_url.rstrip("/")
    if cfg.ntfy.topic and not re.fullmatch(r"[-_A-Za-z0-9]{1,64}", cfg.ntfy.topic):
        raise ConfigError("[ntfy] topic may only contain letters, digits, - and _ (max 64)")
    if cfg.healthchecks.enabled and cfg.healthchecks.api_key and not cfg.healthchecks.check_uuid:
        raise ConfigError("[healthchecks] ping_url must contain the check UUID to allow pausing")
    if cfg.storage.sample_seconds < 1 or cfg.storage.flush_seconds < 1:
        raise ConfigError("[storage] sample_seconds and flush_seconds must be >= 1")
    if not 1 <= cfg.updates.check_hours <= 24 * 7:
        raise ConfigError("[updates] check_hours must be between 1 and 168")
    a = cfg.alerts
    a.units = a.units.strip().upper()
    if a.units not in ("C", "F"):
        raise ConfigError('[alerts] units must be "C" or "F"')
    if a.repeat_minutes <= 0 or a.max_repeats < 0:
        raise ConfigError("[alerts] repeat_minutes must be > 0 and max_repeats >= 0")
    if a.drop_c <= 0 or a.drop_minutes <= 0 or a.drop_grace_seconds < 0 or a.pit_grace_seconds < 0:
        raise ConfigError("[alerts] drop_c and drop_minutes must be > 0; grace seconds >= 0")
    if a.trend_min_minutes <= 0 or a.trend_window_minutes < a.trend_min_minutes * 2 or a.heads_up_minutes < 0:
        raise ConfigError("[alerts] trend_min_minutes must be > 0, trend_window_minutes at least twice it, "
                          "heads_up_minutes >= 0")
    if any(not math.isfinite(getattr(a, f.name)) for f in fields(a) if isinstance(getattr(a, f.name), float)):
        raise ConfigError("[alerts] values must be finite numbers")
    return cfg


def _devices(items: Any, legacy_address: str) -> list[DeviceConfig]:
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise ConfigError("[[thermometers]] entries must be tables with name and address")
    if items and legacy_address:
        raise ConfigError("use either [thermometer] address or [[thermometers]], not both")
    if legacy_address:
        return [DeviceConfig(name="Thermometer", address=legacy_address)]
    if len(items) > MAX_DEVICES:
        raise ConfigError(f"at most {MAX_DEVICES} [[thermometers]]")
    devices: list[DeviceConfig] = []
    for number, item in enumerate(items, start=1):
        unknown = set(item) - {"name", "address"}
        if unknown:
            raise ConfigError(f"[[thermometers]] #{number}: unknown key(s): {', '.join(sorted(unknown))}")
        name, address = item.get("name"), item.get("address")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 24:
            raise ConfigError(f"[[thermometers]] #{number}: name must be 1 to 24 characters")
        if not isinstance(address, str) or not address.strip():
            raise ConfigError(f"[[thermometers]] #{number}: address is required (see scan/scan.py)")
        device = DeviceConfig(name=" ".join(name.split()), address=address.strip().upper())
        if any(d.address == device.address for d in devices):
            raise ConfigError(f"[[thermometers]] address {device.address} is listed twice")
        if any(d.name.casefold() == device.name.casefold() for d in devices):
            raise ConfigError(f"[[thermometers]] name {device.name!r} is used twice")
        devices.append(device)
    return devices


def load(path: str | Path | None) -> Config:
    if path is None:
        return Config()
    try:
        with open(path, "rb") as fh:
            return parse(tomllib.load(fh))
    except FileNotFoundError as exc:
        raise ConfigError(f"config file not found: {path}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
