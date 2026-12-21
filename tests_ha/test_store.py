"""The JSON store behaves like the Pi's SQLite store for what Device and Presets use.

Shared scenarios run against both bbq.store.Store(":memory:") and the integration's
JSON Store; the rest checks what only the JSON store does (pruning, saving, loading).
"""

from __future__ import annotations

import json

import pytest

from bbq.store import Store as PiStore
from custom_components.bbq_thermometer.core import store as json_store
from custom_components.bbq_thermometer.core.store import (
    CHANGE_SAVE_DELAY,
    MAX_ENDED_COOKS,
    SAMPLE_KEEP_SECONDS,
    SAMPLE_SAVE_DELAY,
    Store as JsonStore,
)

DEV = "AA:BB:CC:DD:EE:01"
DEV2 = "AA:BB:CC:DD:EE:02"
P = (20.0, None, 30.5, None)


@pytest.fixture(params=["pi", "json"])
def store(request):
    s = PiStore(":memory:") if request.param == "pi" else JsonStore()
    yield s
    s.close()


def _cook_view(cook: dict | None) -> dict | None:
    """The fields Device reads from a cook record."""
    if cook is None:
        return None
    return {k: cook[k] for k in ("id", "started_at", "ended_at", "end_reason", "device", "name", "probe_names")}


# shared behaviour ------------------------------------------------------------


def test_no_cooks(store) -> None:
    assert store.active_cook() is None
    assert store.active_cook(DEV) is None
    assert store.last_ended_cook(DEV) is None
    assert store.get_cook(1) is None
    assert store.samples(1) == []
    assert store.last_sample_ts(1) is None


def test_active_cook_is_per_device(store) -> None:
    a = store.start_cook(100.0, DEV, probe_names=["a", "b", "c", "d"])
    b = store.start_cook(200.0, DEV2)
    assert a != b
    assert store.active_cook(DEV)["id"] == a
    assert store.active_cook(DEV2)["id"] == b
    assert store.active_cook()["id"] == b  # the newest of all
    assert _cook_view(store.active_cook(DEV)) == {
        "id": a, "started_at": 100.0, "ended_at": None, "end_reason": None, "device": DEV,
        "name": None, "probe_names": ["a", "b", "c", "d"]}
    assert store.active_cook(DEV2)["probe_names"] is None
    store.end_cook(b, 300.0, "manual")
    assert store.active_cook()["id"] == a
    assert store.active_cook(DEV2) is None


def test_cook_ids_increase_and_are_not_reused(store) -> None:
    ids = [store.start_cook(float(i), DEV) for i in range(3)]
    assert ids == sorted(ids) and len(set(ids)) == 3
    for i in ids:
        store.end_cook(i, 10.0, "manual")
    store.merge_cook(ids[2], ids[1])  # deletes ids[2]
    assert store.start_cook(20.0, DEV) > ids[2]


def test_end_cook_only_once(store) -> None:
    c = store.start_cook(100.0, DEV)
    store.end_cook(c, 200.0, "manual")
    store.end_cook(c, 300.0, "auto")  # already ended: unchanged
    cook = store.get_cook(c)
    assert (cook["ended_at"], cook["end_reason"]) == (200.0, "manual")
    store.end_cook(999, 300.0, "auto")  # unknown cook: no error


def test_last_ended_cook_and_before_id(store) -> None:
    c1 = store.start_cook(100.0, DEV)
    store.end_cook(c1, 150.0, "manual")
    other = store.start_cook(160.0, DEV2)
    store.end_cook(other, 170.0, "manual")
    c2 = store.start_cook(200.0, DEV)
    store.end_cook(c2, 250.0, "auto")
    c3 = store.start_cook(300.0, DEV)  # active: never "last ended"
    assert store.last_ended_cook(DEV)["id"] == c2
    assert store.last_ended_cook(DEV, before_id=c3)["id"] == c2
    assert store.last_ended_cook(DEV, before_id=c2)["id"] == c1
    assert store.last_ended_cook(DEV, before_id=c1) is None
    assert store.last_ended_cook(DEV2)["id"] == other
    assert _cook_view(store.last_ended_cook(DEV)) == {
        "id": c2, "started_at": 200.0, "ended_at": 250.0, "end_reason": "auto", "device": DEV,
        "name": None, "probe_names": None}


def test_reopen_cook(store) -> None:
    c = store.start_cook(100.0, DEV)
    store.end_cook(c, 200.0, "manual")
    store.reopen_cook(c)
    cook = store.active_cook(DEV)
    assert cook["id"] == c and cook["ended_at"] is None and cook["end_reason"] is None
    assert store.last_ended_cook(DEV) is None
    store.end_cook(c, 300.0, "auto")  # can end again
    assert store.get_cook(c)["ended_at"] == 300.0


def test_samples_since_and_last_ts(store) -> None:
    c = store.start_cook(0.0, DEV)
    other = store.start_cook(0.0, DEV2)
    for ts in (10.0, 15.0, 20.0):
        store.add_sample(ts, c, P, -60)
    store.add_sample(12.0, other, P, -70)
    store.add_sample(13.0, None, P, -70)  # no cook: never read back by cook
    assert store.samples(c) == [(10.0, P, -60), (15.0, P, -60), (20.0, P, -60)]
    assert store.samples(c, since=15.0) == [(20.0, P, -60)]  # strictly after
    assert store.samples(c, since=9.0) == store.samples(c)
    assert store.samples(other) == [(12.0, P, -70)]
    assert store.last_sample_ts(c) == 20.0
    assert store.last_sample_ts(other) == 12.0
    sample = store.samples(c)[0]
    assert isinstance(sample[1], tuple)  # Device stores probes as a tuple in its history


def test_samples_survive_flush(store) -> None:
    c = store.start_cook(0.0, DEV)
    store.add_sample(10.0, c, P, -60)
    store.flush()
    store.add_sample(15.0, c, P, -61)
    assert store.samples(c) == [(10.0, P, -60), (15.0, P, -61)]
    assert store.last_sample_ts(c) == 15.0


def test_merge_cook(store) -> None:
    old = store.start_cook(0.0, DEV)
    store.add_sample(10.0, old, P, -60)
    store.add_event(old, 11.0, "target", 1, 90.0, "90")
    store.end_cook(old, 20.0, "auto")
    new = store.start_cook(30.0, DEV)
    store.add_sample(40.0, new, P, -61)
    store.add_event(new, 41.0, "drop", 2, 80.0, None)
    store.merge_cook(new, old)
    assert store.get_cook(new) is None
    assert store.samples(new) == []
    assert store.samples(old) == [(10.0, P, -60), (40.0, P, -61)]
    assert [e["kind"] for e in store.events(old)] == ["target", "drop"]
    assert store.events(new) == []
    assert store.last_sample_ts(old) == 40.0
    store.reopen_cook(old)  # what Device.resume_cook does next
    assert store.active_cook(DEV)["id"] == old


def test_update_cook(store) -> None:
    c = store.start_cook(0.0, DEV, probe_names=["a", "b", "c", "d"])
    store.update_cook(c, probe_names=["w", "x", "y", "z"])
    assert store.get_cook(c)["probe_names"] == ["w", "x", "y", "z"]
    store.update_cook(c, name="Brisket")
    assert store.get_cook(c)["name"] == "Brisket"
    with pytest.raises(ValueError):
        store.update_cook(c, started_at=5.0)
    with pytest.raises(ValueError):
        store.update_cook(c)


def test_events_in_order(store) -> None:
    c = store.start_cook(0.0, DEV)
    store.add_event(c, 5.0, "target", 1, 90.0, "90")
    store.add_event(c, 6.0, "drop", None, None, None)
    assert store.events(c) == [
        {"ts": 5.0, "kind": "target", "probe": 1, "value": 90.0, "detail": "90"},
        {"ts": 6.0, "kind": "drop", "probe": None, "value": None, "detail": None},
    ]


def test_settings_default_and_copies(store) -> None:
    assert store.get_setting("missing") is None
    assert store.get_setting("missing", 5) == 5
    value = {"cook_id": 3, "probes": [{"reached": True}], "names": ["a", "b"]}
    store.set_setting("k", value)
    value["probes"][0]["reached"] = False  # changing what was saved...
    got = store.get_setting("k")
    assert got == {"cook_id": 3, "probes": [{"reached": True}], "names": ["a", "b"]}  # ...does not change it
    got["names"].append("c")  # changing what was read...
    assert store.get_setting("k")["names"] == ["a", "b"]  # ...does not either
    store.set_setting("k", None)
    assert store.get_setting("k") is None
    assert store.get_setting("k", "default") is None  # a stored null is not "missing"


def test_presets_round_trip(store) -> None:
    from custom_components.bbq_thermometer.core.presets import Presets  # noqa: PLC0415
    first = Presets(store)
    ids = [p["id"] for p in first.list()]
    assert ids
    again = Presets(store)  # loads what the first one saved, no new defaults
    assert [p["id"] for p in again.list()] == ids


# JSON store only ---------------------------------------------------------------


def test_sample_pruning() -> None:
    s = JsonStore()
    c = s.start_cook(0.0, DEV)
    s.add_sample(0.0, c, P, -60)
    s.add_sample(100.0, c, P, -60)
    s.add_sample(SAMPLE_KEEP_SECONDS, c, P, -60)  # 0.0 is exactly at the edge: kept
    assert [r[0] for r in s.samples(c)] == [0.0, 100.0, SAMPLE_KEEP_SECONDS]
    s.add_sample(SAMPLE_KEEP_SECONDS + 50.0, c, P, -60)
    assert [r[0] for r in s.samples(c)] == [100.0, SAMPLE_KEEP_SECONDS, SAMPLE_KEEP_SECONDS + 50.0]
    # Long enough for Device's longest read: the trend / drop window, at most 120 min + 1.
    assert SAMPLE_KEEP_SECONDS >= 121 * 60


def test_sample_pruning_is_per_cook() -> None:
    s = JsonStore()
    a, b = s.start_cook(0.0, DEV), s.start_cook(0.0, DEV2)
    s.add_sample(0.0, a, P, -60)
    s.add_sample(SAMPLE_KEEP_SECONDS + 10.0, b, P, -60)
    assert len(s.samples(a)) == 1


def test_ended_cook_pruning() -> None:
    s = JsonStore()
    active = s.start_cook(0.0, DEV2)
    s.add_sample(1.0, active, P, -60)
    ids = []
    for i in range(MAX_ENDED_COOKS + 5):
        c = s.start_cook(float(i), DEV)
        s.add_sample(float(i), c, P, -60)
        s.add_event(c, float(i), "target", 1, 1.0, None)
        s.end_cook(c, float(i) + 0.5, "manual")
        ids.append(c)
    dropped, kept = ids[:5], ids[5:]
    for c in dropped:
        assert s.get_cook(c) is None
        assert s.samples(c) == [] and s.events(c) == []
    for c in kept:
        assert s.get_cook(c) is not None and len(s.events(c)) == 1
    # Only the last ended cook can be resumed, so only it keeps its samples.
    assert len(s.samples(ids[-1])) == 1
    for c in kept[:-1]:
        assert s.samples(c) == []
    assert s.active_cook(DEV2)["id"] == active  # an active cook is never pruned
    assert s.samples(active) == [(1.0, P, -60)]
    assert s.last_ended_cook(DEV)["id"] == ids[-1]
    doc = s.data()
    assert set(doc["samples"]) == {str(active), str(ids[-1])}
    # next_id stays ahead of every id ever handed out
    assert s.start_cook(100.0, DEV) == ids[-1] + 1


def test_events_capped() -> None:
    s = JsonStore()
    c = s.start_cook(0.0, DEV)
    for i in range(json_store.MAX_EVENTS_PER_COOK + 10):
        s.add_event(c, float(i), "drop")
    events = s.events(c)
    assert len(events) == json_store.MAX_EVENTS_PER_COOK
    assert events[0]["ts"] == 10.0


def _filled() -> JsonStore:
    s = JsonStore()
    old = s.start_cook(10.0, DEV, probe_names=["a", "b", "c", "d"])
    s.add_sample(11.0, old, P, -60)
    s.add_event(old, 12.0, "target", 1, 90.0, "90")
    s.end_cook(old, 20.0, "manual")
    s.start_cook(30.0, DEV)
    cur = s.start_cook(40.0, DEV2)
    s.add_sample(41.0, cur, (None, None, None, 55.5), None)
    s.set_setting("presets", [{"id": "x", "name": "Pork"}])
    s.set_setting("device:aabbccddee01:alert_runtime", {"cook_id": old, "probes": [{"reached": True}]})
    return s


def test_data_round_trip_through_json() -> None:
    s = _filled()
    loaded = json.loads(json.dumps(s.data()))
    t = JsonStore(loaded)
    for dev in (DEV, DEV2):
        assert t.active_cook(dev) == s.active_cook(dev)
        assert t.last_ended_cook(dev) == s.last_ended_cook(dev)
    for cid in range(1, 5):
        assert t.get_cook(cid) == s.get_cook(cid)
        assert t.samples(cid) == s.samples(cid)
        assert t.last_sample_ts(cid) == s.last_sample_ts(cid)
        assert t.events(cid) == s.events(cid)
    assert t.get_setting("presets") == s.get_setting("presets")
    assert t.get_setting("device:aabbccddee01:alert_runtime") == s.get_setting("device:aabbccddee01:alert_runtime")
    assert t.start_cook(50.0, DEV) == s.start_cook(50.0, DEV)  # same next id


def test_data_is_a_copy() -> None:
    s = _filled()
    doc = s.data()
    doc["cooks"].clear()
    doc["settings"].clear()
    assert s.active_cook(DEV) is not None
    assert s.get_setting("presets") is not None


def test_returned_cooks_are_copies() -> None:
    s = JsonStore()
    c = s.start_cook(0.0, DEV)
    s.active_cook(DEV)["ended_at"] = 5.0
    s.get_cook(c)["device"] = "other"
    assert s.active_cook(DEV)["id"] == c


def test_schedule_save_delays() -> None:
    calls: list[float] = []
    s = JsonStore(None, calls.append)
    c = s.start_cook(0.0, DEV)
    assert calls == [CHANGE_SAVE_DELAY]
    calls.clear()
    s.add_sample(1.0, c, P, -60)
    assert calls == [SAMPLE_SAVE_DELAY]
    calls.clear()
    s.add_sample(2.0, None, P, -60)  # not recorded: nothing to save
    assert calls == []
    for action in (
        lambda: s.set_setting("k", 1),
        lambda: s.add_event(c, 3.0, "drop"),
        lambda: s.update_cook(c, name="x"),
        lambda: s.end_cook(c, 4.0, "manual"),
        lambda: s.reopen_cook(c),
        lambda: s.delete_settings("k"),
        lambda: s.forget_device(DEV2),
    ):
        calls.clear()
        action()
        assert calls == [CHANGE_SAVE_DELAY]
    calls.clear()
    s.flush()
    assert calls == [0]
    calls.clear()
    s.close()
    assert calls == [0]
    assert SAMPLE_SAVE_DELAY > CHANGE_SAVE_DELAY


@pytest.mark.parametrize("doc", [
    None,
    [],
    "text",
    42,
    {"settings": [], "cooks": {}, "samples": [], "events": "x", "next_id": "7"},
    {"unrelated": True},
])
def test_malformed_document_loads_empty(doc) -> None:
    s = JsonStore(doc)
    assert s.active_cook() is None
    assert s.active_cook(DEV) is None
    assert s.last_ended_cook(DEV) is None
    assert s.get_setting("presets") is None
    assert s.samples(1) == []
    assert s.start_cook(1.0, DEV) == 1
    assert s.data()["next_id"] == 2


def test_partly_malformed_document_keeps_the_good_parts() -> None:
    s = JsonStore({"settings": {"a": 1}, "cooks": "broken", "next_id": 3})
    assert s.get_setting("a") == 1
    assert s.active_cook() is None
    assert s.start_cook(1.0, DEV) == 3


def test_bad_next_id_does_not_reuse_cook_ids() -> None:
    """A lost or wrong next_id must not hand out an id that a kept cook already has."""
    good = _filled().data()
    good["next_id"] = "oops"
    s = JsonStore(good)
    existing = {c["id"] for c in good["cooks"]}
    new = s.start_cook(99.0, DEV)
    assert new not in existing


def test_forget_device_and_delete_settings() -> None:
    s = _filled()
    s.set_setting("device:aabbccddee02:probe_names", ["a", "b", "c", "d"])
    s.forget_device(DEV)
    assert s.active_cook(DEV) is None and s.last_ended_cook(DEV) is None
    assert s.samples(1) == [] and s.events(1) == []
    assert s.active_cook(DEV2) is not None
    s.delete_settings("device:aabbccddee01:")
    assert s.get_setting("device:aabbccddee01:alert_runtime") is None
    assert s.get_setting("device:aabbccddee02:probe_names") == ["a", "b", "c", "d"]
    assert s.get_setting("presets") is not None
