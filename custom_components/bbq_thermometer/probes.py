"""Probe alert settings as Home Assistant controls: a mode plus target / low / high numbers.

The Pi's page sets a probe's mode and its temperatures in one go. Home
Assistant has one entity per value, so the values are kept here as well
(per thermometer, in the shared store) and applied to the alert engine when
they make a complete setting: a target for "target" mode, a low and/or high
for "range" mode. Changing a number for a mode that is not selected only
remembers it.
"""

from __future__ import annotations

from typing import Any

from .core import PROBE_COUNT
from .core.alerts import MAX_C, MIN_C, MODES, validate
from .core.device import Device
from .core.models import Notice

FIELDS = ("target", "low", "high")
VALUES_KEY = "ha_probe_values"


class ProbeSettingError(ValueError):
    """A setting that can't be applied; translation_key names the message."""

    def __init__(self, translation_key: str, **placeholders: Any) -> None:
        super().__init__(translation_key)
        self.translation_key = translation_key
        self.placeholders = {k: str(v) for k, v in placeholders.items()}


class ProbeSettings:
    def __init__(self, device: Device) -> None:
        self.device = device
        saved = device._get(VALUES_KEY)  # noqa: SLF001 - the device's own settings keys
        self.values: list[dict[str, float | None]] = []
        for i in range(PROBE_COUNT):
            item = saved[i] if isinstance(saved, list) and len(saved) == PROBE_COUNT else None
            state = device.alerts.probes[i]
            values = {f: getattr(state, f) for f in FIELDS}  # what the engine uses wins
            for f in FIELDS:
                if values[f] is None and isinstance(item, dict) and _valid_temp(item.get(f)):
                    values[f] = float(item[f])
            self.values.append(values)

    def _save(self) -> None:
        self.device._set(VALUES_KEY, self.values)  # noqa: SLF001

    def mode(self, probe: int) -> str:
        return self.device.alerts.probes[_index(probe)].mode

    def value(self, probe: int, field: str) -> float | None:
        return self.values[_index(probe)][field]

    def set_mode(self, probe: int, mode: str) -> None:
        if mode not in MODES:
            raise ProbeSettingError("invalid_mode")
        values = self.values[_index(probe)]
        if mode == "target" and values["target"] is None:
            raise ProbeSettingError("target_missing", probe=probe)
        if mode == "range" and values["low"] is None and values["high"] is None:
            raise ProbeSettingError("range_missing", probe=probe)
        self._apply(probe, mode, values)

    def set_value(self, probe: int, field: str, value: float) -> None:
        if field not in FIELDS:
            raise ValueError(field)
        if not _valid_temp(value):
            raise ProbeSettingError("temperature_out_of_bounds", min=MIN_C, max=MAX_C)
        values = dict(self.values[_index(probe)])
        values[field] = float(value)
        mode = self.mode(probe)
        if (mode == "target" and field == "target") or (mode == "range" and field in ("low", "high")):
            self._apply(probe, mode, values)
        else:
            if field in ("low", "high") and _crossed(values):
                raise ProbeSettingError("range_order")
            self.values[_index(probe)] = values
            self._save()

    def set_probe(self, probe: int, mode: str | None = None, **fields: float | None) -> None:
        """Several values at once (the set_probe service). A field given as None is cleared."""
        values = dict(self.values[_index(probe)])
        for field, value in fields.items():
            if field not in FIELDS:
                raise ValueError(field)
            if value is not None and not _valid_temp(value):
                raise ProbeSettingError("temperature_out_of_bounds", min=MIN_C, max=MAX_C)
            values[field] = float(value) if value is not None else None
        mode = mode or self.mode(probe)
        if mode == "target" and values["target"] is None:
            raise ProbeSettingError("target_missing", probe=probe)
        if mode == "range" and values["low"] is None and values["high"] is None:
            raise ProbeSettingError("range_missing", probe=probe)
        self._apply(probe, mode, values)

    def apply_preset(self, probe: int, preset: dict[str, Any]) -> None:
        """A preset's mode and values, as the Pi's apply_preset does (renaming is the caller's)."""
        mode = preset["mode"]
        values = dict(self.values[_index(probe)])
        if mode == "target":
            values["target"] = preset["target"]
        elif mode == "range":
            values["low"], values["high"] = preset["low"], preset["high"]
        self._apply(probe, mode, values, preset_id=preset["id"])

    def preset_id(self, probe: int) -> str | None:
        return self.device.alerts.probes[_index(probe)].preset_id

    def _apply(self, probe: int, mode: str, values: dict[str, float | None], *,
               preset_id: str | None = None) -> None:
        # Refused in every mode, like the number entities: a crossed range kept
        # for later would only fail when range mode is picked.
        if _crossed(values):
            raise ProbeSettingError("range_order")
        try:
            validate(mode, values["target"], values["low"], values["high"])
        except ValueError as exc:
            raise ProbeSettingError("invalid_setting", error=exc) from exc
        state = self.device.alerts.probes[_index(probe)]
        engine = (mode, values["target"] if mode == "target" else None,
                  values["low"] if mode == "range" else None, values["high"] if mode == "range" else None)
        # Setting what is already set changes nothing, as on the Pi page (which only
        # sends changed values): the alert stays acknowledged and the preset stays shown.
        if preset_id is not None or (state.mode, state.target, state.low, state.high) != engine:
            self.device.set_probe_alert(probe, mode, values["target"], values["low"], values["high"],
                                        preset_id=preset_id)
        self.values[_index(probe)] = values
        self._save()


def event_type(notice: Notice) -> tuple[str, int | None]:
    """The Home Assistant event type and probe number for an alert from the engine."""
    kind, _, tail = notice.key.partition(":")
    probe = int(tail) if tail.isdigit() else None
    if kind == "target":
        return ("target_reached" if notice.event else "target_reminder"), probe
    if kind == "range":
        return ("out_of_range" if notice.event else "back_in_range"), probe
    if kind == "drop":
        return "dropping", probe
    return kind, probe  # heads_up, lost_contact, contact_restored


PROBE_EVENT_TYPES = ["target_reached", "target_reminder", "heads_up", "out_of_range", "back_in_range",
                     "dropping"]
THERMOMETER_EVENT_TYPES = ["lost_contact", "contact_restored", "cook_started", "cook_ended"]


def _valid_temp(value: Any) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and MIN_C <= float(value) <= MAX_C)


def _crossed(values: dict[str, float | None]) -> bool:
    return values["low"] is not None and values["high"] is not None and values["low"] >= values["high"]


def _index(probe: int) -> int:
    if isinstance(probe, bool) or not isinstance(probe, int) or not 1 <= probe <= PROBE_COUNT:
        raise ValueError(f"probe must be 1..{PROBE_COUNT}")
    return probe - 1
