"""SQLite history: cooks, samples and small persisted settings.

Samples are buffered in memory and committed in batches to keep SD-card
writes down. Anything not yet flushed is lost if the Pi loses power, which is
at most flush_seconds of history.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from . import PROBE_COUNT

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cooks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reuse a cook number after a purge
    started_at REAL NOT NULL,
    ended_at REAL,
    end_reason TEXT,
    device TEXT
);
CREATE TABLE IF NOT EXISTS samples (
    cook_id INTEGER REFERENCES cooks(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    p1 REAL, p2 REAL, p3 REAL, p4 REAL,
    rssi INTEGER
);
CREATE INDEX IF NOT EXISTS samples_cook_ts ON samples(cook_id, ts);
CREATE INDEX IF NOT EXISTS samples_ts ON samples(ts);
CREATE TABLE IF NOT EXISTS events (
    cook_id INTEGER NOT NULL REFERENCES cooks(id) ON DELETE CASCADE,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    probe INTEGER,
    value REAL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS events_cook ON events(cook_id, ts);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

Sample = tuple[float, tuple[float | None, ...], int | None]


class Store:
    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")
            self._db.execute("PRAGMA synchronous = NORMAL")
        self._db.executescript(_SCHEMA)
        columns = {r["name"] for r in self._db.execute("PRAGMA table_info(cooks)")}
        # Columns added after the first release: older databases get them here.
        for column in ("device", "name", "notes", "probe_names"):
            if column not in columns:
                self._db.execute(f"ALTER TABLE cooks ADD COLUMN {column} TEXT")
        self._db.commit()
        self._buffer: list[tuple] = []

    def close(self) -> None:
        self.flush()
        self._db.close()

    # samples -----------------------------------------------------------

    def add_sample(self, ts: float, cook_id: int | None, probes: tuple[float | None, ...], rssi: int | None) -> None:
        assert len(probes) == PROBE_COUNT
        self._buffer.append((cook_id, ts, *probes, rssi))

    @property
    def pending(self) -> int:
        return len(self._buffer)

    def flush(self) -> None:
        if not self._buffer:
            return
        with self._db:
            self._db.executemany("INSERT INTO samples VALUES (?, ?, ?, ?, ?, ?, ?)", self._buffer)
        self._buffer.clear()

    def samples(self, cook_id: int, since: float | None = None) -> list[Sample]:
        # Reads include the unflushed buffer instead of forcing a commit, so
        # a page polling every few seconds does not defeat write batching.
        floor = since if since is not None else float("-inf")
        rows = self._db.execute(
            "SELECT ts, p1, p2, p3, p4, rssi FROM samples WHERE cook_id = ? AND ts > ? ORDER BY ts",
            (cook_id, floor),
        )
        result = [(r["ts"], (r["p1"], r["p2"], r["p3"], r["p4"]), r["rssi"]) for r in rows]
        result += [(row[1], tuple(row[2:6]), row[6]) for row in self._buffer
                   if row[0] == cook_id and row[1] > floor]
        return result

    def last_sample_ts(self, cook_id: int) -> float | None:
        buffered = [row[1] for row in self._buffer if row[0] == cook_id]
        if buffered:
            return max(buffered)
        row = self._db.execute("SELECT MAX(ts) AS ts FROM samples WHERE cook_id = ?", (cook_id,)).fetchone()
        return row["ts"]

    # cooks -------------------------------------------------------------

    def start_cook(self, ts: float, device: str | None = None, probe_names: list[str] | None = None) -> int:
        with self._db:
            cur = self._db.execute(
                "INSERT INTO cooks (started_at, device, probe_names) VALUES (?, ?, ?)",
                (ts, device, json.dumps(probe_names) if probe_names is not None else None))
        return int(cur.lastrowid)

    def update_cook(self, cook_id: int, **fields: Any) -> None:
        """Set name, notes or probe_names (a list) on a cook."""
        allowed = {"name", "notes", "probe_names"}
        if not fields or set(fields) - allowed:
            raise ValueError(f"can only update {', '.join(sorted(allowed))}")
        values = {k: json.dumps(v) if k == "probe_names" and v is not None else v for k, v in fields.items()}
        with self._db:
            self._db.execute(
                f"UPDATE cooks SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                (*values.values(), cook_id))

    def delete_cook(self, cook_id: int) -> bool:
        """Delete a cook with its samples and events. Refuses an active cook."""
        cook = self.get_cook(cook_id)
        if cook is None:
            return False
        if cook["ended_at"] is None:
            raise ValueError("end the cook before deleting it")
        self._buffer = [row for row in self._buffer if row[0] != cook_id]
        with self._db:
            self._db.execute("DELETE FROM cooks WHERE id = ?", (cook_id,))
        return True

    def add_event(self, cook_id: int, ts: float, kind: str, probe: int | None = None,
                  value: float | None = None, detail: str | None = None) -> None:
        with self._db:
            self._db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?, ?)", (cook_id, ts, kind, probe, value, detail))

    def events(self, cook_id: int) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT ts, kind, probe, value, detail FROM events WHERE cook_id = ? ORDER BY ts", (cook_id,))
        return [dict(r) for r in rows]

    def cook_stats(self, cook_id: int, now: float) -> dict[str, Any] | None:
        """Duration, per-probe min/max, and when each target was first reached."""
        cook = self.get_cook(cook_id)
        if cook is None:
            return None
        row = list(self._db.execute(
            "SELECT MIN(p1), MAX(p1), MIN(p2), MAX(p2), MIN(p3), MAX(p3), MIN(p4), MAX(p4) "
            "FROM samples WHERE cook_id = ?", (cook_id,)).fetchone())
        for buffered in self._buffer:  # include unflushed samples without forcing a write
            if buffered[0] != cook_id:
                continue
            for i, value in enumerate(buffered[2:6]):
                if value is not None:
                    row[2 * i] = value if row[2 * i] is None else min(row[2 * i], value)
                    row[2 * i + 1] = value if row[2 * i + 1] is None else max(row[2 * i + 1], value)
        end = cook["ended_at"] if cook["ended_at"] is not None else now
        reached: list[dict[str, Any]] = []
        seen: set[int] = set()
        for event in self.events(cook_id):
            if event["kind"] == "target" and event["probe"] not in seen:
                seen.add(event["probe"])
                reached.append({"probe": event["probe"], "target": _float(event["detail"]),
                                "value": event["value"], "after_seconds": event["ts"] - cook["started_at"]})
        return {
            "duration_seconds": max(0.0, end - cook["started_at"]),
            "probes": [{"number": i + 1, "min": row[2 * i], "max": row[2 * i + 1]} for i in range(PROBE_COUNT)],
            "targets_reached": reached,
        }

    def adopt_cooks(self, device: str) -> None:
        """Assign cooks recorded before multi-thermometer support to a device."""
        with self._db:
            self._db.execute("UPDATE cooks SET device = ? WHERE device IS NULL", (device,))

    def end_cook(self, cook_id: int, ts: float, reason: str) -> None:
        self.flush()
        with self._db:
            self._db.execute(
                "UPDATE cooks SET ended_at = ?, end_reason = ? WHERE id = ? AND ended_at IS NULL",
                (ts, reason, cook_id),
            )

    def last_ended_cook(self, device: str, before_id: int | None = None) -> dict[str, Any] | None:
        """The most recently ended cook of a device (older than before_id when given)."""
        row = self._db.execute(
            "SELECT * FROM cooks WHERE device = ? AND ended_at IS NOT NULL AND id < ? ORDER BY id DESC LIMIT 1",
            (device, before_id if before_id is not None else 2**62)).fetchone()
        return _cook(row) if row else None

    def reopen_cook(self, cook_id: int) -> None:
        """Make an ended cook the active one again."""
        with self._db:
            self._db.execute("UPDATE cooks SET ended_at = NULL, end_reason = NULL WHERE id = ?", (cook_id,))

    def merge_cook(self, source_id: int, into_id: int) -> None:
        """Move a cook's samples and events into another cook, then delete it."""
        self._buffer = [(into_id if row[0] == source_id else row[0], *row[1:]) for row in self._buffer]
        self.flush()
        with self._db:
            self._db.execute("UPDATE samples SET cook_id = ? WHERE cook_id = ?", (into_id, source_id))
            self._db.execute("UPDATE events SET cook_id = ? WHERE cook_id = ?", (into_id, source_id))
            self._db.execute("DELETE FROM cooks WHERE id = ?", (source_id,))

    def active_cook(self, device: str | None = None) -> dict[str, Any] | None:
        if device is None:
            row = self._db.execute(
                "SELECT * FROM cooks WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1").fetchone()
        else:
            row = self._db.execute(
                "SELECT * FROM cooks WHERE ended_at IS NULL AND device = ? ORDER BY id DESC LIMIT 1",
                (device,)).fetchone()
        return _cook(row) if row else None

    def get_cook(self, cook_id: int) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM cooks WHERE id = ?", (cook_id,)).fetchone()
        return _cook(row) if row else None

    def list_cooks(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.execute(
            """SELECT c.*, COUNT(s.ts) AS sample_count
               FROM cooks c LEFT JOIN samples s ON s.cook_id = c.id
               GROUP BY c.id ORDER BY c.id DESC LIMIT ?""",
            (limit,),
        )
        cooks = [_cook(r) for r in rows]
        for cook in cooks:
            cook["sample_count"] += sum(1 for row in self._buffer if row[0] == cook["id"])
        return cooks

    def purge(self, older_than: float) -> int:
        """Delete finished cooks (and their samples) that ended before older_than."""
        self.flush()
        with self._db:
            self._db.execute("DELETE FROM samples WHERE cook_id IS NULL AND ts < ?", (older_than,))
            cur = self._db.execute(
                "DELETE FROM cooks WHERE ended_at IS NOT NULL AND ended_at < ?", (older_than,)
            )
        return cur.rowcount

    # settings ----------------------------------------------------------

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self._db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value: Any) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value)),
            )


def _cook(row: sqlite3.Row) -> dict[str, Any]:
    cook = dict(row)
    if "probe_names" in cook:
        try:
            names = json.loads(cook["probe_names"]) if cook["probe_names"] else None
        except (TypeError, ValueError):
            names = None
        cook["probe_names"] = names if isinstance(names, list) and len(names) == PROBE_COUNT else None
    return cook


def _float(text: str | None) -> float | None:
    try:
        return float(text) if text is not None else None
    except ValueError:
        return None
