"""Reusable probe settings ("Chicken: 75 °C", "BBQ smoke: 100–150 °C").

Applying a preset copies its values onto a probe; editing the preset later
does not change probes it was already applied to, so a running cook is never
altered behind your back.
"""

from __future__ import annotations

import secrets
from typing import Any

from .alerts import validate
from .store import Store

MAX_PRESETS = 50
MAX_NAME = 24

# The chicken figure is the UK Food Standards Agency's single-reading core
# temperature (75 °C for 30 s; or 70 °C held 2 min, which this alert cannot
# time). The other two are the examples this project was set up with.
DEFAULT_PRESETS: list[dict[str, Any]] = [
    {"name": "Chicken", "mode": "target", "target": 75.0, "low": None, "high": None},
    {"name": "Meat", "mode": "target", "target": 70.0, "low": None, "high": None},
    {"name": "BBQ smoke", "mode": "range", "target": None, "low": 100.0, "high": 150.0},
]


def clean_name(name: Any) -> str:
    if not isinstance(name, str):
        raise ValueError("name must be text")
    name = " ".join(name.split())
    if not 1 <= len(name) <= MAX_NAME:
        raise ValueError(f"name must be 1 to {MAX_NAME} characters")
    return name


class Presets:
    def __init__(self, store: Store):
        self.store = store
        saved = store.get_setting("presets")
        if saved is None:
            saved = [{"id": _new_id(), **p} for p in DEFAULT_PRESETS]
            store.set_setting("presets", saved)
        self.items: list[dict[str, Any]] = saved

    def _save(self) -> None:
        self.store.set_setting("presets", self.items)

    def list(self) -> list[dict[str, Any]]:
        return [dict(p) for p in self.items]

    def get(self, preset_id: str) -> dict[str, Any]:
        for preset in self.items:
            if preset["id"] == preset_id:
                return preset
        raise KeyError(preset_id)

    def _check_unique(self, name: str, ignore_id: str | None = None) -> None:
        for preset in self.items:
            if preset["id"] != ignore_id and preset["name"].casefold() == name.casefold():
                raise ValueError(f'a preset called "{preset["name"]}" already exists')

    @staticmethod
    def _values(mode: Any, target: Any, low: Any, high: Any) -> dict[str, Any]:
        if mode not in ("target", "range"):
            raise ValueError("a preset is either a target or a range")
        validate(mode, target, low, high)
        return {"mode": mode,
                "target": target if mode == "target" else None,
                "low": low if mode == "range" else None,
                "high": high if mode == "range" else None}

    def create(self, name: Any, mode: Any, target: float | None = None,
               low: float | None = None, high: float | None = None) -> dict[str, Any]:
        if len(self.items) >= MAX_PRESETS:
            raise ValueError(f"at most {MAX_PRESETS} presets")
        name = clean_name(name)
        self._check_unique(name)
        preset = {"id": _new_id(), "name": name, **self._values(mode, target, low, high)}
        self.items.append(preset)
        self._save()
        return dict(preset)

    def update(self, preset_id: str, *, name: Any = None, values: tuple | None = None) -> dict[str, Any]:
        preset = self.get(preset_id)
        new_name = clean_name(name) if name is not None else preset["name"]
        self._check_unique(new_name, ignore_id=preset_id)
        new_values = self._values(*values) if values is not None else {}
        preset["name"] = new_name
        preset.update(new_values)
        self._save()
        return dict(preset)

    def duplicate(self, preset_id: str) -> dict[str, Any]:
        source = self.get(preset_id)
        if len(self.items) >= MAX_PRESETS:
            raise ValueError(f"at most {MAX_PRESETS} presets")
        name = self._copy_name(source["name"])
        copy = {**source, "id": _new_id(), "name": name}
        self.items.insert(self.items.index(source) + 1, copy)
        self._save()
        return dict(copy)

    def delete(self, preset_id: str) -> None:
        self.items.remove(self.get(preset_id))
        self._save()

    def _copy_name(self, name: str) -> str:
        taken = {p["name"].casefold() for p in self.items}
        for n in range(1, MAX_PRESETS + 2):
            suffix = " (copy)" if n == 1 else f" (copy {n})"
            candidate = name[: MAX_NAME - len(suffix)].rstrip() + suffix
            if candidate.casefold() not in taken:
                return candidate
        raise ValueError("could not find a free name for the copy")


def _new_id() -> str:
    return secrets.token_hex(4)
