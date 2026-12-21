"""Edge cases of the cook-history archive (archive.py) and the phase 3 entities.

The archive must hold what bbq/store.py would hold if the Pi's Device wrote to
it directly: phase 6 serves the page's History tab from it. Tests named
``test_bug_*`` fail on purpose: each shows a confirmed defect.
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import timedelta

import pytest

from homeassistant.const import ATTR_ENTITY_ID, EVENT_HOMEASSISTANT_STOP, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from pytest_homeassistant.common import async_fire_time_changed

from bbq.config import Config as PiConfig
from bbq.decoder import Frame as PiFrame
from bbq.device import RESUME_OFFER_SECONDS
from bbq.device import Device as PiDevice
from bbq.store import Store as PiStore
from custom_components.bbq_thermometer import DATA
from custom_components.bbq_thermometer.archive import FLUSH_SECONDS, HistoryArchive
from custom_components.bbq_thermometer.const import DOMAIN
from custom_components.bbq_thermometer.core.config import Config as CoreConfig
from custom_components.bbq_thermometer.core.decoder import Frame as CoreFrame
from custom_components.bbq_thermometer.core.device import Device as CoreDevice
from custom_components.bbq_thermometer.memstore import Store as MemStore

from .conftest import ADDRESS, inject

T0 = 1_765_800_000.0
COOK = "switch.smoker_cook"
READY1 = "sensor.smoker_probe_1_ready_at"
RESUME = "button.smoker_resume_last_cook"


class Clock:
    def __init__(self, t: float) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


def _dump(db: sqlite3.Connection) -> dict:
    """What the History tab reads: every cook, sample and event row."""
    db.row_factory = sqlite3.Row
    return {
        "cooks": [dict(r) for r in db.execute("SELECT * FROM cooks ORDER BY id")],
        "samples": [tuple(r) for r in db.execute("SELECT * FROM samples ORDER BY cook_id, ts")],
        "events": [tuple(r) for r in db.execute("SELECT * FROM events ORDER BY cook_id, ts, kind")],
        "seq": [tuple(r) for r in db.execute("SELECT * FROM sqlite_sequence WHERE name = 'cooks'")],
    }


class Twin:
    """The Pi's Device on bbq/store.py, and the integration's Device on memstore + archive, fed alike."""

    def __init__(self, tmp_path, archive: HistoryArchive, mem: MemStore) -> None:
        self.mono, self.wall = Clock(1000.0), Clock(T0)
        self.pi_store = PiStore(str(tmp_path / "pi.db"))
        kw = dict(name="Smoker", address=ADDRESS, multi=False, legacy=False, clock=self.mono, wall=self.wall,
                  notify=lambda _n: None, cook_changed=lambda: None, boot_id="boot-1")
        self.pi = PiDevice(PiConfig(), self.pi_store, **kw)
        self.archive = archive
        self.mem = mem
        self.ha = CoreDevice(CoreConfig(), mem, **kw)

    @classmethod
    async def create(cls, tmp_path) -> Twin:
        archive = HistoryArchive(str(tmp_path / "ha.db"))
        highest = await archive.async_open()
        return cls(tmp_path, archive, MemStore(None, None, archive.record, min_next_id=highest + 1))

    def both(self, fn) -> tuple:
        return fn(self.pi), fn(self.ha)

    def frames(self, values, step: float = 5.0) -> None:
        for probes in values:
            probes = tuple(probes) + (None,) * (4 - len(probes))
            self.pi.on_frame(PiFrame(probes, ADDRESS), -60)
            self.ha.on_frame(CoreFrame(probes, ADDRESS), -60)
            self.both(lambda d: d.tick())
            self.mono.t += step
            self.wall.t += step

    def advance(self, seconds: float) -> None:
        self.mono.t += seconds
        self.wall.t += seconds

    async def dumps(self) -> tuple[dict, dict]:
        self.pi_store.flush()
        ha = await self.archive.async_run(lambda s: (s.flush(), _dump(s._db))[1])
        return _dump(self.pi_store._db), ha


# 1. Fidelity: the archive holds what the Pi's database would --------------------


async def test_archive_matches_the_pi_database_over_a_whole_scenario(tmp_path) -> None:
    t = await Twin.create(tmp_path)
    t.both(lambda d: d.set_probe_alert(1, "target", 60.0))
    # Cook A starts by itself, probe 1 crosses its target (a "target" event).
    t.frames([(40.0 + i, 100.0) for i in range(30)])
    cook_a = t.ha.cook_id
    assert cook_a == t.pi.cook_id
    t.both(lambda d: d.set_name(2, "Brisket"))  # update_cook(probe_names=...)
    t.both(lambda d: d.end_cook("manual"))
    t.advance(120)
    t.both(lambda d: d.resume_cook(cook_a))  # reopen_cook
    t.frames([(70.0 + i, 101.0) for i in range(10)])
    t.both(lambda d: d.end_cook("auto"))  # no end hold: the next frame starts a cook by itself
    t.advance(300)
    t.frames([(65.0, 99.0)] * 6)
    cook_b = t.ha.cook_id
    assert cook_b == t.pi.cook_id and cook_b != cook_a
    assert t.ha.resumable()["cook_id"] == cook_a
    t.both(lambda d: d.resume_cook(cook_a))  # merge_cook(b -> a) then reopen_cook(a)
    t.frames([(66.0, 98.0)] * 6)
    t.both(lambda d: d.end_cook("manual"))
    t.frames([(20.0,)] * 3)  # thermometer still on after End cook: no samples

    pi, ha = await t.dumps()
    assert len(pi["samples"]) == 30 + 10 + 6 + 6
    assert any(e[2] == "target" for e in pi["events"])
    assert ha == pi
    assert await t.archive.async_run(lambda s: s.cook_stats(cook_a, t.wall.t)) == t.pi_store.cook_stats(cook_a, t.wall.t)
    await t.archive.async_close()


async def test_archive_has_unflushed_samples_in_reads_and_orders_merge_like_the_pi(tmp_path) -> None:
    """A merge with samples still in the 30 s buffer moves them too (merge_cook re-tags the buffer)."""
    t = await Twin.create(tmp_path)
    t.frames([(50.0,)] * 4)
    a = t.ha.cook_id
    t.both(lambda d: d.end_cook("auto"))
    t.advance(60)
    t.frames([(51.0,)] * 4)  # cook b, unflushed on both sides
    t.both(lambda d: d.resume_cook(a))
    pi, ha = await t.dumps()
    assert ha == pi
    assert [c["id"] for c in ha["cooks"]] == [a]
    assert len(ha["samples"]) == 8
    await t.archive.async_close()


async def test_forget_device_keeps_history_and_ends_only_that_thermometers_cook(tmp_path) -> None:
    archive = HistoryArchive(str(tmp_path / "f.db"))
    await archive.async_open()
    mem = MemStore(None, None, archive.record)
    keep = mem.start_cook(T0, "AA:BB:CC:DD:EE:02")
    gone = mem.start_cook(T0, ADDRESS)
    mem.add_sample(T0 + 1, gone, (1.0, None, None, None), -60)  # still buffered
    mem.add_event(gone, T0 + 1, "target", 1, 1.0, "1")
    mem.forget_device(ADDRESS)
    rows = await archive.async_run(lambda s: (s.flush(), _dump(s._db))[1])
    by_id = {c["id"]: c for c in rows["cooks"]}
    assert by_id[keep]["ended_at"] is None
    assert by_id[gone]["end_reason"] == "removed" and by_id[gone]["ended_at"] == T0 + 1
    assert len(rows["samples"]) == 1 and len(rows["events"]) == 1
    await archive.async_close()


# 2. Ids --------------------------------------------------------------------------


async def test_ids_never_reuse_the_archives_after_the_json_document_is_older(tmp_path) -> None:
    archive = HistoryArchive(str(tmp_path / "ids.db"))
    await archive.async_open()
    mem = MemStore(None, None, archive.record)
    for _ in range(5):
        mem.end_cook(mem.start_cook(T0, ADDRESS), T0 + 1, "manual")
    await archive.async_close()

    # A restored JSON backup that only knew cooks 1-2 (next_id 3).
    archive = HistoryArchive(str(tmp_path / "ids.db"))
    highest = await archive.async_open()
    assert highest == 5
    doc = {"cooks": [{"id": 2, "started_at": T0, "ended_at": T0, "end_reason": "manual", "device": ADDRESS,
                      "name": None, "notes": None, "probe_names": None}], "next_id": 3}
    mem = MemStore(doc, None, archive.record, min_next_id=highest + 1)
    assert mem.start_cook(T0 + 10, ADDRESS) == 6
    rows = await archive.async_run(lambda s: _dump(s._db))
    assert [c["id"] for c in rows["cooks"]] == [1, 2, 3, 4, 5, 6]
    assert rows["seq"] == [("cooks", 6)]
    await archive.async_close()


async def test_archive_lost_new_cooks_keep_the_json_ids_and_bump_the_sequence(tmp_path) -> None:
    archive = HistoryArchive(str(tmp_path / "new.db"))
    highest = await archive.async_open()
    assert highest == 0
    doc = {"cooks": [], "next_id": 42}
    mem = MemStore(doc, None, archive.record, min_next_id=highest + 1)
    assert mem.start_cook(T0, ADDRESS) == 42
    assert await archive.async_run(lambda s: s.max_cook_id()) == 42
    await archive.async_close()


async def test_changes_to_a_cook_missing_from_the_archive_are_ignored_without_error(tmp_path) -> None:
    archive = HistoryArchive(str(tmp_path / "m.db"))
    await archive.async_open()
    await archive.async_run(lambda s: s.update_cook(9, name="x"))
    await archive.async_run(lambda s: s.end_cook(9, T0, "manual"))  # empty buffer: nothing to flush
    await archive.async_run(lambda s: s.reopen_cook(9))
    assert await archive.async_run(lambda s: s.list_cooks()) == []
    await archive.async_close()


def _active_cook_doc(cook_id: int) -> dict:
    """A JSON document holding an active cook the archive never saw.

    How it happens: the integration is upgraded from phase 2 (JSON only) mid-cook;
    the .db file is deleted, corrupt or restored from an older backup; or a power
    cut loses the last WAL commits (synchronous=NORMAL) while HA's JSON save survived.
    """
    return {"cooks": [{"id": cook_id, "started_at": T0, "ended_at": None, "end_reason": None, "device": ADDRESS,
                       "name": None, "notes": None, "probe_names": None}], "next_id": cook_id + 1}


async def test_regression_a_cook_missing_from_the_archive_blocks_every_later_sample(tmp_path, caplog) -> None:
    """Samples of a cook the archive lacks fail the FOREIGN KEY on flush; Store.flush only clears
    its buffer after a successful insert, so every later flush (and end_cook, merge_cook, purge,
    forget_device, which flush first) fails too: no sample of any cook is written again."""
    archive = HistoryArchive(str(tmp_path / "poison.db"))
    highest = await archive.async_open()
    mem = MemStore(_active_cook_doc(7), None, archive.record, min_next_id=highest + 1)
    mono, wall = Clock(1000.0), Clock(T0 + 60)
    dev = CoreDevice(CoreConfig(), mem, name="Smoker", address=ADDRESS, multi=False, legacy=False, clock=mono,
                     wall=wall, notify=lambda _n: None, cook_changed=lambda: None)
    assert dev.cook_id == 7
    dev.on_frame(CoreFrame((50.0, None, None, None), ADDRESS), -60)
    dev.end_cook("auto")
    assert dev.start_cook()
    new = dev.cook_id
    for _ in range(5):
        mono.t += 5
        wall.t += 5
        dev.on_frame(CoreFrame((60.0, None, None, None), ADDRESS), -60)
    dev.end_cook("manual")
    archive.flush()

    def written(s):
        return s._db.execute("SELECT COUNT(*) FROM samples WHERE cook_id = ?", (new,)).fetchone()[0]

    try:
        cook = await archive.async_run(lambda s: s.get_cook(new))
        assert cook is not None and cook["ended_at"] is not None, "the new cook was never ended in the archive"
        assert await archive.async_run(written) == 5
        assert "FOREIGN KEY constraint failed" not in caplog.text
    finally:
        await archive.async_run(lambda s: s._buffer.clear())
        await archive.async_close()


async def test_regression_closing_with_an_unwritable_sample_raises_and_leaves_the_thread(tmp_path) -> None:
    """The STOP handler's async_close: Store.close() flushes first, the flush raises, so the
    connection is never closed, the worker is never shut down, and on_stop ends in an exception."""
    archive = HistoryArchive(str(tmp_path / "close.db"))
    await archive.async_open()
    archive.record("add_sample", (T0, 99, (1.0, None, None, None), -60))  # cook 99 is not in the archive
    try:
        await archive.async_close()
    finally:
        if archive._store is not None:
            await archive.async_run(lambda s: s._buffer.clear())
            await archive.async_close()


async def test_regression_json_lost_leaves_the_archives_cook_running_forever(tmp_path) -> None:
    """The archive had an active cook; the JSON document is lost (or restored from before the cook).
    Nothing ever ends that cook in the archive: the History tab would show it running, its
    cook_stats duration growing forever. (On the Pi, the store is the only copy.)"""
    archive = HistoryArchive(str(tmp_path / "orphan.db"))
    await archive.async_open()
    mem = MemStore(None, None, archive.record)
    running = mem.start_cook(T0, ADDRESS)
    mem.add_sample(T0 + 5, running, (50.0, None, None, None), -60)
    await archive.async_close()

    archive = HistoryArchive(str(tmp_path / "orphan.db"))
    highest = await archive.async_open()
    mem = MemStore(None, None, archive.record, min_next_id=highest + 1)
    archive.reconcile(mem.data())  # as runtime.async_get_domain_data does at start-up
    dev = CoreDevice(CoreConfig(), mem, name="Smoker", address=ADDRESS, multi=False, legacy=False,
                     clock=Clock(1000.0), wall=Clock(T0 + 3600), notify=lambda _n: None, cook_changed=lambda: None)
    assert dev.cook_id is None
    dev.tick()
    cook = await archive.async_run(lambda s: s.get_cook(running))
    await archive.async_close()
    assert cook["ended_at"] is not None, "the archive still shows a cook no thermometer is running"


async def test_regression_upgrading_mid_cook_from_the_json_only_version_loses_all_history(
        hass: HomeAssistant, entry, freezer, hass_storage, caplog) -> None:
    """Phase 2 kept cooks only in the JSON document. Upgrading during a cook (or with a cook
    still resumable) leaves that cook out of the new .db, and the archive then stops writing."""
    hass_storage[DOMAIN] = {"version": 1, "minor_version": 1, "key": DOMAIN, "data": _active_cook_doc(3)}
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.device.cook_id == 3
    for _ in range(8):
        inject(hass, (60.0, None, None, None))
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: COOK}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: COOK}, blocking=True)
    new = entry.runtime_data.device.cook_id
    for _ in range(8):
        inject(hass, (61.0, None, None, None))
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=FLUSH_SECONDS))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()

    archive = hass.data[DATA].archive
    on_disk = await archive.async_run(
        lambda s: s._db.execute("SELECT COUNT(*) FROM samples WHERE cook_id = ?", (new,)).fetchone()[0])
    await archive.async_run(lambda s: s._buffer.clear())  # so the STOP at teardown can close it
    assert on_disk > 0, "no sample of the cook started after the upgrade reached the database"
    assert "FOREIGN KEY constraint failed" not in caplog.text


# 3. Threads and shutdown ----------------------------------------------------------


async def test_sqlite_connection_lives_on_the_archive_thread_only(tmp_path) -> None:
    archive = HistoryArchive(str(tmp_path / "t.db"))
    await archive.async_open()
    name = await archive.async_run(lambda _s: threading.current_thread().name)
    assert name.startswith("bbq_thermometer_archive")
    with pytest.raises(sqlite3.ProgrammingError):  # check_same_thread guards any use from the loop
        archive._store._db.execute("SELECT 1")
    await archive.async_close()


async def test_changes_after_close_are_dropped_quietly(tmp_path) -> None:
    archive = HistoryArchive(str(tmp_path / "c.db"))
    await archive.async_open()
    archive.record("start_cook", (1, T0, ADDRESS, None))
    archive.record("add_sample", (T0 + 1, 1, (1.0, None, None, None), -60))
    await archive.async_close()  # flushes the buffered sample
    archive.record("add_sample", (T0 + 2, 1, (2.0, None, None, None), -60))  # dropped, no error
    archive.flush()
    archive.purge(0)
    with sqlite3.connect(archive.path) as db:
        assert db.execute("SELECT COUNT(*) FROM samples").fetchone()[0] == 1
    await archive.async_close()  # a second close (unload, then STOP) is harmless


@pytest.mark.parametrize("expected_lingering_timers", [True])  # ticks after a STOP fired by hand
async def test_home_assistant_stop_writes_buffered_samples_and_the_json_document(
        hass: HomeAssistant, setup, freezer, hass_storage) -> None:
    for i in range(4):  # 20 s: still in the 30 s sample buffer
        inject(hass, (50.0 + i, None, None, None))
        freezer.tick(timedelta(seconds=5))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
    cook = setup.runtime_data.device.cook_id
    archive = hass.data[DATA].archive
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()

    with sqlite3.connect(archive.path) as db:
        assert db.execute("SELECT COUNT(*) FROM samples WHERE cook_id = ?", (cook,)).fetchone()[0] == 4
    saved = hass_storage[DOMAIN]["data"]
    assert [c["id"] for c in saved["cooks"]] == [cook]

    # The thermometer keeps ticking until Home Assistant has stopped: no error, the sample is dropped.
    inject(hass, (60.0, None, None, None))
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    with sqlite3.connect(archive.path) as db:
        assert db.execute("SELECT COUNT(*) FROM samples").fetchone()[0] == 4


# 4. Entities ----------------------------------------------------------------------


async def _ready_at_changes(hass: HomeAssistant, freezer, start_second: int) -> list[str]:
    """Ready-at values shown in the second 10 minutes of a steady 0.5 °C/min rise.

    Readings come at the thermometer's 0.1 °C resolution, so the raw estimate
    (now + eta) saw-tooths by about 15 s even at a perfectly constant rate.
    """
    freezer.move_to(f"2026-12-21 12:00:{start_second:02d}+00:00")
    await hass.services.async_call("number", "set_value",
                                   {ATTR_ENTITY_ID: "number.smoker_probe_1_target", "value": 90}, blocking=True)
    await hass.services.async_call("select", "select_option",
                                   {ATTR_ENTITY_ID: "select.smoker_probe_1_mode", "option": "target"}, blocking=True)
    seen: list[str] = []
    for i in range(20 * 60):  # one advert and one tick a second
        inject(hass, (round(40.0 + i / 120, 1), None, None, None))
        freezer.tick(timedelta(seconds=1))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()
        state = hass.states.get(READY1).state
        if i >= 10 * 60 and (not seen or seen[-1] != state):
            seen.append(state)
    return seen


async def test_ready_at_is_steady_when_the_estimate_sits_inside_a_minute(hass: HomeAssistant, setup,
                                                                         freezer) -> None:
    assert len(await _ready_at_changes(hass, freezer, 0)) == 1


async def test_regression_ready_at_flaps_when_the_estimate_straddles_a_half_minute(hass: HomeAssistant, setup,
                                                                            freezer) -> None:
    """Started 30 s later, the same cook's estimate jitters across hh:mm:30: round() flips the state
    between two minutes about every 6 s (101 state writes in 10 minutes, measured)."""
    seen = await _ready_at_changes(hass, freezer, 30)
    assert len(seen) <= 3, f"{len(seen)} ready-at state changes in 10 minutes"


async def test_cook_switch_off_sets_the_end_hold_for_this_boot(hass: HomeAssistant, setup, freezer) -> None:
    inject(hass, (25.0, None, None, None))
    freezer.tick(timedelta(seconds=1))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: COOK}, blocking=True)
    domain = hass.data[DATA]
    hold = domain.store.get_setting(f"device:{setup.runtime_data.device.id}:end_hold")
    if domain.boot_id:
        assert hold["boot"] == domain.boot_id
    else:
        assert hold is None  # no boot id (not Linux): the hold is not kept across restarts
    attrs = hass.states.get(COOK).attributes
    assert attrs["auto_start_blocked"] is True
    # Turning it off again, or on twice, is harmless.
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: COOK}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: COOK}, blocking=True)
    await hass.services.async_call("switch", "turn_on", {ATTR_ENTITY_ID: COOK}, blocking=True)
    assert len(await domain.archive.async_run(lambda s: s.list_cooks())) == 2


async def test_resume_button_during_a_cook_that_started_by_itself(hass: HomeAssistant, setup, freezer) -> None:
    async def tick(seconds: float, probes=(25.0, None, None, None)) -> None:
        if probes is not None:
            inject(hass, probes)
        freezer.tick(timedelta(seconds=seconds))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()

    await tick(1)
    device = setup.runtime_data.device
    first = device.cook_id
    device.end_cook("auto")  # as after a silence: no hold, the next advert starts a cook
    await tick(1)
    await tick(1)
    second = device.cook_id
    assert second not in (None, first)
    assert hass.states.get(RESUME).state != STATE_UNAVAILABLE
    # After the auto cook's first hour, the offer lapses.
    for _ in range(int(RESUME_OFFER_SECONDS / 20) + 1):
        await tick(20)
    assert hass.states.get(RESUME).state == STATE_UNAVAILABLE

    # A fresh auto cook within the window: pressing merges it into the last one, in the archive too.
    device.end_cook("auto")
    await tick(1)
    await tick(1)
    third = device.cook_id
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: RESUME}, blocking=True)
    assert device.cook_id == second
    ids = [c["id"] for c in await hass.data[DATA].archive.async_run(lambda s: s.list_cooks())]
    assert third not in ids and second in ids
