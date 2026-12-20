"""Alert timings and the temperature unit, changed on the web page.

config.toml provides the defaults; changes made on the page are saved in the
database and applied to the shared config objects, so every thermometer sees
them immediately.
"""

from __future__ import annotations

import math
from typing import Any

from .config import Config
from .store import Store
from .units import UNITS

STORE_KEY = "settings"

# name -> (config section, attribute, minimum, maximum, integer?)
SPEC: dict[str, tuple[str, str, float, float, bool]] = {
    "repeat_minutes": ("alerts", "repeat_minutes", 0.5, 60, False),
    "max_repeats": ("alerts", "max_repeats", 0, 50, True),
    "snooze_minutes": ("alerts", "snooze_minutes", 1, 120, False),
    "range_grace_seconds": ("alerts", "pit_grace_seconds", 0, 1800, True),
    "lost_contact_minutes": ("cook", "lost_contact_minutes", 1, 60, False),
    "trend_window_minutes": ("alerts", "trend_window_minutes", 10, 120, False),
    "heads_up_minutes": ("alerts", "heads_up_minutes", 0, 120, False),
    "drop_c": ("alerts", "drop_c", 1, 100, False),
    "drop_minutes": ("alerts", "drop_minutes", 1, 120, False),
    "drop_grace_seconds": ("alerts", "drop_grace_seconds", 0, 1800, True),
}

# name -> (config section, attribute, allowed values). Not numbers, so kept
# apart from SPEC: the page shows them as a choice, not a number field.
CHOICES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "units": ("alerts", "units", UNITS),
}
ALL = (*SPEC, *CHOICES)


class Settings:
    def __init__(self, cfg: Config, store: Store):
        self.cfg = cfg
        self.store = store
        self.defaults = {name: self._read(name) for name in ALL}
        saved = store.get_setting(STORE_KEY) or {}
        self.overrides: dict[str, Any] = {}
        for name, value in saved.items() if isinstance(saved, dict) else ():
            try:
                self.overrides[name] = self._apply(name, value)
            except ValueError:
                pass  # ignore stale or invalid saved values

    def _read(self, name: str) -> Any:
        section, attr, *_ = SPEC[name] if name in SPEC else CHOICES[name]
        return getattr(getattr(self.cfg, section), attr)

    def _apply(self, name: str, value: Any) -> Any:
        if name in CHOICES:
            section, attr, _ = CHOICES[name]
            if value is None:
                value = self.defaults[name]
            else:
                self._check(name, value)
            setattr(getattr(self.cfg, section), attr, value)
            return value
        if name not in SPEC:
            raise ValueError(f"unknown setting {name!r}")
        section, attr, _, _, integer = SPEC[name]
        if value is None:
            value = self.defaults[name]
        else:
            self._check(name, value)
        value = int(value) if integer else float(value)
        setattr(getattr(self.cfg, section), attr, value)
        return value

    def update(self, changes: dict[str, Any]) -> None:
        """Apply {name: value or None (back to default)}; all or nothing."""
        for name, value in changes.items():
            if name not in ALL:
                raise ValueError(f"unknown setting {name!r}")
            if value is not None:
                self._check(name, value)
        for name, value in changes.items():
            self._apply(name, value)
            if value is None or self._read(name) == self.defaults[name]:
                self.overrides.pop(name, None)
            else:
                self.overrides[name] = self._read(name)
        self.store.set_setting(STORE_KEY, self.overrides)

    def _check(self, name: str, value: Any) -> None:
        if name in CHOICES:
            allowed = CHOICES[name][2]
            if value not in allowed:
                raise ValueError(f"{name} must be one of {', '.join(allowed)}")
            return
        _, _, low, high, integer = SPEC[name]
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                or not low <= value <= high or (integer and value != int(value))):
            kind = "a whole number" if integer else "a number"
            raise ValueError(f"{name} must be {kind} from {low:g} to {high:g}")

    def values(self) -> dict[str, Any]:
        return {name: self._read(name) for name in SPEC}

    def describe(self) -> dict[str, Any]:
        return {
            "values": self.values(),
            "defaults": {name: self.defaults[name] for name in SPEC},
            "limits": {name: [spec[2], spec[3]] for name, spec in SPEC.items()},
            "changed": sorted(self.overrides),
            # Choices are reported apart, so pages that only know number
            # settings are not given a text value to show as a number.
            "choices": {name: {"value": self._read(name), "default": self.defaults[name],
                               "options": list(spec[2])} for name, spec in CHOICES.items()},
        }
