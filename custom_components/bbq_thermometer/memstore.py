"""bbq/store.py's interface in memory, for the copied Device and Presets.

The copied SQLite store can't be used by Device directly: every call would
touch the disk from Home Assistant's event loop. This keeps what Device and
Presets need (settings, cook records, the recent samples the rise rate,
ready-at estimate and drop alert use) in one JSON document, which the caller
saves with Home Assistant's helpers.storage.Store when ``schedule_save``
asks. Every change to cooks, samples and events is also passed to
``on_change(name, args)``, which the history archive (archive.py) replays on
the SQLite store in the background, for the cook history on the page.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from .core import PROBE_COUNT

Sample = tuple[float, tuple[float | None, ...], int | None]

# Samples older than this (per cook, behind its newest sample) are dropped.
# The longest window read back is the trend or drop window (at most 120 min,
# the limits in the options) plus a minute.
SAMPLE_KEEP_SECONDS = 125 * 60
# Ended cooks kept for "resume last cook"; only the last one per thermometer is ever read.
MAX_ENDED_COOKS = 20
MAX_EVENTS_PER_COOK = 200
SAMPLE_SAVE_DELAY = 30.0  # like flush_seconds on the Pi: batch the frequent writes
CHANGE_SAVE_DELAY = 1.0

SCHEMA_VERSION = 1


def empty_document() -> dict[str, Any]:
    return {"settings": {}, "cooks": [], "samples": {}, "events": {}, "next_id": 1}


class Store:
    def __init__(self, data: dict[str, Any] | None = None,
                 schedule_save: Callable[[float], None] | None = None,
                 on_change: Callable[[str, tuple], None] | None = None, *, min_next_id: int = 1):
        doc = empty_document()
        if isinstance(data, dict):
            for key, default in doc.items():
                value = data.get(key)
                if isinstance(value, type(default)) and not isinstance(value, bool):
                    doc[key] = value
        # A hand-edited or damaged document must not break the cook lookups.
        doc["cooks"] = [c for c in doc["cooks"] if isinstance(c, dict) and isinstance(c.get("id"), int)
                        and not isinstance(c.get("id"), bool) and isinstance(c.get("started_at"), (int, float))]
        highest = max((c["id"] for c in doc["cooks"]), default=0)
        # The archive may hold cooks this document lost (a restored backup): never reuse their ids.
        doc["next_id"] = max(doc["next_id"], highest + 1, min_next_id)
        self._doc = doc
        self._schedule_save = schedule_save or (lambda _delay: None)
        self._on_change = on_change or (lambda _name, _args: None)

    # the document ------------------------------------------------------

    def data(self) -> dict[str, Any]:
        """A copy of the whole document."""
        return copy.deepcopy(self._doc)

    def document(self) -> dict[str, Any]:
        """The document itself, for a save that serialises it at once in the event loop."""
        return self._doc

    def _changed(self, delay: float = CHANGE_SAVE_DELAY) -> None:
        self._schedule_save(delay)

    def close(self) -> None:
        self.flush()

    def flush(self) -> None:
        self._changed(0)

    @property
    def pending(self) -> int:
        return 0

    # samples -----------------------------------------------------------

    def add_sample(self, ts: float, cook_id: int | None, probes: tuple[float | None, ...], rssi: int | None) -> None:
        assert len(probes) == PROBE_COUNT
        if cook_id is None:
            return
        self._on_change("add_sample", (ts, cook_id, tuple(probes), rssi))
        rows = self._doc["samples"].setdefault(str(cook_id), [])
        rows.append([ts, list(probes), rssi])
        keep = ts - SAMPLE_KEEP_SECONDS
        drop = 0
        while drop < len(rows) and rows[drop][0] < keep:
            drop += 1
        if drop:
            del rows[:drop]
        self._changed(SAMPLE_SAVE_DELAY)

    def samples(self, cook_id: int, since: float | None = None) -> list[Sample]:
        floor = since if since is not None else float("-inf")
        rows = self._doc["samples"].get(str(cook_id), [])
        return [(r[0], tuple(r[1]), r[2]) for r in rows if r[0] > floor]

    def last_sample_ts(self, cook_id: int) -> float | None:
        rows = self._doc["samples"].get(str(cook_id), [])
        return max((r[0] for r in rows), default=None)

    # cooks -------------------------------------------------------------

    def _find(self, cook_id: int) -> dict[str, Any] | None:
        for cook in self._doc["cooks"]:
            if cook["id"] == cook_id:
                return cook
        return None

    def start_cook(self, ts: float, device: str | None = None, probe_names: list[str] | None = None) -> int:
        cook_id = int(self._doc["next_id"])
        self._doc["next_id"] = cook_id + 1
        self._doc["cooks"].append({
            "id": cook_id, "started_at": ts, "ended_at": None, "end_reason": None, "device": device,
            "name": None, "notes": None,
            "probe_names": list(probe_names) if probe_names is not None else None,
        })
        self._on_change("start_cook", (cook_id, ts, device, probe_names))
        self._changed()
        return cook_id

    def update_cook(self, cook_id: int, **fields: Any) -> None:
        allowed = {"name", "notes", "probe_names"}
        if not fields or set(fields) - allowed:
            raise ValueError(f"can only update {', '.join(sorted(allowed))}")
        cook = self._find(cook_id)
        if cook is not None:
            cook.update(fields)
            self._on_change("update_cook", (cook_id, dict(fields)))
            self._changed()

    def add_event(self, cook_id: int, ts: float, kind: str, probe: int | None = None,
                  value: float | None = None, detail: str | None = None) -> None:
        rows = self._doc["events"].setdefault(str(cook_id), [])
        rows.append({"ts": ts, "kind": kind, "probe": probe, "value": value, "detail": detail})
        self._on_change("add_event", (cook_id, ts, kind, probe, value, detail))
        del rows[:-MAX_EVENTS_PER_COOK]
        self._changed()

    def events(self, cook_id: int) -> list[dict[str, Any]]:
        return [dict(e) for e in self._doc["events"].get(str(cook_id), [])]

    def end_cook(self, cook_id: int, ts: float, reason: str) -> None:
        cook = self._find(cook_id)
        if cook is not None and cook["ended_at"] is None:
            cook["ended_at"] = ts
            cook["end_reason"] = reason
            self._on_change("end_cook", (cook_id, ts, reason))
            self._prune()
            self._changed()

    def _prune(self) -> None:
        """Forget the oldest ended cooks, and the samples of all but each thermometer's last one.

        Only the last ended cook can be resumed, which reads its recent samples
        back; Home Assistant's recorder keeps the long-term history.
        """
        ended = sorted((c for c in self._doc["cooks"] if c["ended_at"] is not None), key=lambda c: c["id"])
        for cook in ended[:-MAX_ENDED_COOKS]:
            self._doc["cooks"].remove(cook)
            self._doc["samples"].pop(str(cook["id"]), None)
            self._doc["events"].pop(str(cook["id"]), None)
        last: dict[Any, int] = {}
        for cook in ended:
            last[cook["device"]] = cook["id"]
        keep = set(last.values())
        for cook in ended:
            if cook["id"] not in keep:
                self._doc["samples"].pop(str(cook["id"]), None)

    def last_ended_cook(self, device: str, before_id: int | None = None) -> dict[str, Any] | None:
        limit = before_id if before_id is not None else 2**62
        found = [c for c in self._doc["cooks"]
                 if c["device"] == device and c["ended_at"] is not None and c["id"] < limit]
        return dict(max(found, key=lambda c: c["id"])) if found else None

    def reopen_cook(self, cook_id: int) -> None:
        cook = self._find(cook_id)
        if cook is not None:
            cook["ended_at"] = None
            cook["end_reason"] = None
            self._on_change("reopen_cook", (cook_id,))
            self._changed()

    def merge_cook(self, source_id: int, into_id: int) -> None:
        self._on_change("merge_cook", (source_id, into_id))
        source, into = str(source_id), str(into_id)
        samples = self._doc["samples"]
        merged = samples.get(into, []) + samples.pop(source, [])
        merged.sort(key=lambda r: r[0])
        if merged:
            samples[into] = merged
        events = self._doc["events"]
        moved = events.get(into, []) + events.pop(source, [])
        if moved:
            events[into] = sorted(moved, key=lambda e: e["ts"])[-MAX_EVENTS_PER_COOK:]
        cook = self._find(source_id)
        if cook is not None:
            self._doc["cooks"].remove(cook)
        self._changed()

    def delete_cook(self, cook_id: int) -> bool:
        """Delete a cook (the page's History). Refuses an active cook, as bbq/store.py does."""
        cook = self._find(cook_id)
        if cook is None:
            return False
        if cook["ended_at"] is None:
            raise ValueError("end the cook before deleting it")
        self._on_change("delete_cook", (cook_id,))
        self._doc["cooks"].remove(cook)
        self._doc["samples"].pop(str(cook_id), None)
        self._doc["events"].pop(str(cook_id), None)
        self._changed()
        return True

    def active_cook(self, device: str | None = None) -> dict[str, Any] | None:
        found = [c for c in self._doc["cooks"]
                 if c["ended_at"] is None and (device is None or c["device"] == device)]
        return dict(max(found, key=lambda c: c["id"])) if found else None

    def get_cook(self, cook_id: int) -> dict[str, Any] | None:
        cook = self._find(cook_id)
        return dict(cook) if cook is not None else None

    # settings ----------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        if key not in self._doc["settings"]:
            return default
        # A copy, like the JSON round trip in bbq/store.py: callers may change what they get.
        return copy.deepcopy(self._doc["settings"][key])

    def set_setting(self, key: str, value: Any) -> None:
        self._doc["settings"][key] = copy.deepcopy(value)
        self._changed()

    def delete_settings(self, prefix: str) -> None:
        """Forget every setting whose key starts with prefix (a removed thermometer)."""
        for key in [k for k in self._doc["settings"] if k.startswith(prefix)]:
            del self._doc["settings"][key]
        self._changed()

    def forget_device(self, device: str) -> None:
        """Forget a removed thermometer's cooks, samples and events here.

        The history archive keeps them (only ends a running cook), as the Pi does."""
        self._on_change("forget_device", (device,))
        for cook in [c for c in self._doc["cooks"] if c["device"] == device]:
            self._doc["cooks"].remove(cook)
            self._doc["samples"].pop(str(cook["id"]), None)
            self._doc["events"].pop(str(cook["id"]), None)
        self._changed()
