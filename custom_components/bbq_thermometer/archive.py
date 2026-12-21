"""The full cook history, in the Pi's own SQLite format, written on a background thread.

Every cook, sample and event the in-memory store sees (memstore.on_change) is
replayed here in order, on one dedicated thread, so Home Assistant's event
loop never waits for the disk. The page's History tab and CSV downloads read
it through ``async_run``. The file is the Pi's database format (core/store.py
is a byte-for-byte copy), so a Pi database could be dropped in as is.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

from .core.store import Store

_LOGGER = logging.getLogger(__name__)
T = TypeVar("T")

FILE_NAME = "bbq_thermometer.db"
FLUSH_SECONDS = 30.0  # samples are batched, like the Pi's flush_seconds
RETENTION_DAYS = 365  # finished cooks older than this are deleted, like the Pi
PURGE_SECONDS = 24 * 3600


class ArchiveStore(Store):
    """The copied SQLite store, plus what mirroring needs: cooks keep the in-memory store's ids."""

    def insert_cook(self, cook_id: int, ts: float, device: str | None, probe_names: list[str] | None) -> None:
        with self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO cooks (id, started_at, device, probe_names) VALUES (?, ?, ?, ?)",
                (cook_id, ts, device, json.dumps(probe_names) if probe_names is not None else None))

    def max_cook_id(self) -> int:
        row = self._db.execute("SELECT MAX(id) AS id FROM cooks").fetchone()
        seq = self._db.execute("SELECT seq FROM sqlite_sequence WHERE name = 'cooks'").fetchone()
        return max(row["id"] or 0, seq["seq"] if seq else 0)

    def flush(self) -> None:
        """As the Pi's, but a sample whose cook is not in the database is dropped (and logged)
        instead of failing every later write: the Pi's flush keeps a failed batch for good."""
        try:
            super().flush()
        except sqlite3.IntegrityError:
            known = {r["id"] for r in self._db.execute("SELECT id FROM cooks")}
            kept = [row for row in self._buffer if row[0] is None or row[0] in known]
            _LOGGER.warning("history archive: dropped %d samples of cooks it does not have",
                            len(self._buffer) - len(kept))
            self._buffer[:] = kept
            super().flush()

    def forget_device(self, device: str) -> None:
        """A removed thermometer keeps its history, as on the Pi: only a cook still running is ended."""
        self.flush()
        with self._db:
            self._db.execute(
                "UPDATE cooks SET ended_at = COALESCE((SELECT MAX(ts) FROM samples WHERE cook_id = cooks.id),"
                " started_at), end_reason = 'removed' WHERE device = ? AND ended_at IS NULL", (device,))

    def reconcile(self, doc: dict[str, Any]) -> None:
        """Make the archive agree with the in-memory store's saved document at start-up.

        The two are saved apart, so one can be older than the other (an update
        from a version without the archive, a restored backup, a power cut).
        Cooks the archive lacks are added with what the document still holds;
        a cook the archive thinks is running but the document doesn't know is
        ended, as the Pi ends cooks left running by a crash ("stale").
        """
        self.flush()
        cooks = doc.get("cooks", [])
        running_ids = {c["id"] for c in cooks if c.get("ended_at") is None}
        with self._db:
            for cook in cooks:
                names = cook.get("probe_names")
                cur = self._db.execute(
                    "INSERT OR IGNORE INTO cooks (id, started_at, ended_at, end_reason, device, name, notes,"
                    " probe_names) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (cook["id"], cook["started_at"], cook.get("ended_at"), cook.get("end_reason"),
                     cook.get("device"), cook.get("name"), cook.get("notes"),
                     json.dumps(names) if names is not None else None))
                if cur.rowcount:
                    key = str(cook["id"])
                    self._db.executemany(
                        "INSERT INTO samples VALUES (?, ?, ?, ?, ?, ?, ?)",
                        [(cook["id"], ts, *probes, rssi) for ts, probes, rssi in doc.get("samples", {}).get(key, [])])
                    self._db.executemany(
                        "INSERT INTO events (cook_id, ts, kind, probe, value, detail) VALUES (?, ?, ?, ?, ?, ?)",
                        [(cook["id"], e["ts"], e["kind"], e.get("probe"), e.get("value"), e.get("detail"))
                         for e in doc.get("events", {}).get(key, [])])
                elif cook.get("ended_at") is not None:
                    self._db.execute(
                        "UPDATE cooks SET ended_at = ?, end_reason = ? WHERE id = ? AND ended_at IS NULL",
                        (cook["ended_at"], cook.get("end_reason"), cook["id"]))
            for row in self._db.execute("SELECT id FROM cooks WHERE ended_at IS NULL").fetchall():
                if row["id"] not in running_ids:
                    self._db.execute(
                        "UPDATE cooks SET ended_at = COALESCE((SELECT MAX(ts) FROM samples WHERE cook_id = ?),"
                        " started_at), end_reason = 'stale' WHERE id = ?", (row["id"], row["id"]))


class HistoryUnavailable(Exception):
    """The archive is closed, or could not be opened."""


class HistoryArchive:
    """Owns the SQLite store; every call runs on its single worker thread, in order."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bbq_thermometer_archive")
        self._store: ArchiveStore | None = None
        self._failed = False

    async def async_open(self) -> int:
        """Open (or create) the database; returns the highest cook id it holds.

        A database that can't be opened (corrupt, disk full) leaves the
        history off and is logged: the thermometers still work."""
        def open_db() -> int:
            self._store = ArchiveStore(self.path)
            return self._store.max_cook_id()
        try:
            return await asyncio.get_running_loop().run_in_executor(self._executor, open_db)
        except (sqlite3.Error, OSError):
            _LOGGER.exception("Could not open the cook history %s: history is off until it is fixed", self.path)
            self._store = None
            self._failed = True
            return 0

    @property
    def available(self) -> bool:
        return self._store is not None and not self._failed

    def reconcile(self, doc: dict[str, Any]) -> None:
        self._submit(lambda store: store.reconcile(doc))

    async def async_run(self, fn: Callable[[ArchiveStore], T]) -> T:
        """Run fn(store) on the archive's thread, after every change queued before it."""
        def call() -> T:
            if self._store is None:
                raise HistoryUnavailable("the cook history is not open")
            return fn(self._store)
        return await asyncio.get_running_loop().run_in_executor(self._executor, call)

    def record(self, name: str, args: tuple) -> None:
        """Queue one change from the in-memory store (memstore.on_change). Never blocks."""
        if self._failed:
            return

        def apply() -> None:
            store = self._store
            if store is None:
                return
            try:
                if name == "start_cook":
                    store.insert_cook(*args)
                elif name == "update_cook":
                    cook_id, fields = args
                    store.update_cook(cook_id, **fields)
                elif name in ("add_sample", "add_event", "end_cook", "reopen_cook", "merge_cook",
                              "forget_device", "delete_cook"):
                    getattr(store, name)(*args)
                else:
                    _LOGGER.warning("history archive: unknown change %s", name)
            except Exception:
                _LOGGER.exception("history archive: could not record %s", name)

        try:
            self._executor.submit(apply)
        except RuntimeError:  # shut down
            self._failed = True

    def flush(self) -> None:
        """Write the batched samples (queued like any other change)."""
        self._submit(lambda store: store.flush())

    def purge(self, older_than: float) -> None:
        self._submit(lambda store: store.purge(older_than))

    def _submit(self, fn: Callable[[ArchiveStore], Any]) -> None:
        def call() -> None:
            if self._store is not None:
                try:
                    fn(self._store)
                except Exception:
                    _LOGGER.exception("history archive: background write failed")
        try:
            self._executor.submit(call)
        except RuntimeError:
            pass

    async def async_close(self) -> None:
        def close() -> None:
            store, self._store = self._store, None
            if store is not None:
                try:
                    store.flush()
                except Exception:
                    _LOGGER.exception("history archive: last samples not written")
                finally:
                    store._db.close()
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(self._executor, close)
        except RuntimeError:
            pass
        self._failed = True
        # Wait for the worker thread to end, without blocking the event loop.
        await loop.run_in_executor(None, self._executor.shutdown, True)
