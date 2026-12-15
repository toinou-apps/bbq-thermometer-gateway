from bbq.store import Store


def test_cook_lifecycle_and_samples(tmp_path):
    store = Store(str(tmp_path / "sub" / "bbq.db"))
    cook = store.start_cook(1000.0)
    assert store.active_cook()["id"] == cook

    store.add_sample(1001.0, cook, (20.0, None, 30.5, None), -70)
    store.add_sample(1006.0, cook, (21.0, None, 31.0, None), -71)
    assert store.pending == 2
    # Reading flushes the buffer first.
    rows = store.samples(cook)
    assert store.pending == 2  # reading does not force a commit (review #9)
    assert store.list_cooks()[0]["sample_count"] == 2
    assert store.last_sample_ts(cook) == 1006.0
    assert rows == [(1001.0, (20.0, None, 30.5, None), -70), (1006.0, (21.0, None, 31.0, None), -71)]
    assert store.samples(cook, since=1001.0) == rows[1:]
    store.flush()
    assert store.pending == 0
    assert store.samples(cook) == rows
    store.add_sample(1011.0, cook, (22.0, None, 31.5, None), -72)
    assert [r[0] for r in store.samples(cook, since=1001.0)] == [1006.0, 1011.0]  # db + buffer merged
    assert store.last_sample_ts(cook) == 1011.0
    assert store.last_sample_ts(999) is None

    store.end_cook(cook, 2000.0, "manual")
    assert store.active_cook() is None
    assert store.get_cook(cook)["end_reason"] == "manual"
    # Ending twice does not overwrite the first end.
    store.end_cook(cook, 3000.0, "auto")
    assert store.get_cook(cook)["ended_at"] == 2000.0
    store.close()


def test_persistence_across_reopen(tmp_path):
    path = str(tmp_path / "bbq.db")
    store = Store(path)
    cook = store.start_cook(1.0)
    store.add_sample(2.0, cook, (1.0, 2.0, 3.0, 4.0), None)
    store.set_setting("targets", [63.0, None, None, None])
    store.close()  # close flushes

    store = Store(path)
    assert store.active_cook()["id"] == cook
    assert len(store.samples(cook)) == 1
    assert store.get_setting("targets") == [63.0, None, None, None]
    assert store.get_setting("missing", "dflt") == "dflt"
    store.close()


def test_list_and_purge():
    store = Store(":memory:")
    old = store.start_cook(10.0)
    store.add_sample(11.0, old, (1.0, None, None, None), None)
    store.end_cook(old, 20.0, "manual")
    new = store.start_cook(100.0)
    store.add_sample(101.0, new, (1.0, None, None, None), None)
    store.add_sample(5.0, None, (1.0, None, None, None), None)

    cooks = store.list_cooks()
    assert [c["id"] for c in cooks] == [new, old]
    assert cooks[0]["sample_count"] == 1

    assert store.purge(older_than=50.0) == 1
    assert store.get_cook(old) is None
    assert store.samples(old) == []
    # Active cooks are never purged even if old.
    assert store.purge(older_than=10_000.0) == 0
    assert len(store.samples(new)) == 1


def test_settings_overwrite():
    store = Store(":memory:")
    store.set_setting("k", {"a": 1})
    store.set_setting("k", {"a": 2})
    assert store.get_setting("k") == {"a": 2}


def test_cook_ids_not_reused_after_purge():
    store = Store(":memory:")
    first = store.start_cook(10.0)
    store.end_cook(first, 20.0, "manual")
    assert store.purge(older_than=50.0) == 1
    assert store.start_cook(100.0) > first


def test_cook_name_notes_probe_names_and_events():
    store = Store(":memory:")
    cook = store.start_cook(1000.0, "AA", probe_names=["Grill", "Brisket", "P3", "P4"])
    assert store.get_cook(cook)["probe_names"] == ["Grill", "Brisket", "P3", "P4"]
    store.update_cook(cook, name="Brisket 5 kg", notes="oak, wrapped at 70")
    store.update_cook(cook, probe_names=["Grill", "Point", "P3", "P4"])
    c = store.get_cook(cook)
    assert (c["name"], c["notes"], c["probe_names"][1]) == ("Brisket 5 kg", "oak, wrapped at 70", "Point")
    import pytest
    with pytest.raises(ValueError):
        store.update_cook(cook, device="x")

    store.add_sample(1010.0, cook, (110.0, 40.0, None, None), -60)
    store.add_sample(3000.0, cook, (130.0, 70.5, None, None), -60)
    store.add_event(cook, 2800.0, "target", 2, 70.2, "70")
    store.add_event(cook, 2900.0, "target", 2, 71.0, "70")  # reminder-ish duplicate ignored in stats
    store.add_event(cook, 2950.0, "drop", 1, 100.0, None)
    stats = store.cook_stats(cook, now=4000.0)
    assert stats["duration_seconds"] == 3000.0
    assert stats["probes"][0] == {"number": 1, "min": 110.0, "max": 130.0}
    assert stats["probes"][2] == {"number": 3, "min": None, "max": None}
    assert stats["targets_reached"] == [{"probe": 2, "target": 70.0, "value": 70.2, "after_seconds": 1800.0}]
    assert [e["kind"] for e in store.events(cook)] == ["target", "target", "drop"]
    store.end_cook(cook, 5000.0, "manual")
    assert store.cook_stats(cook, now=9999.0)["duration_seconds"] == 4000.0
    assert store.cook_stats(999, now=0) is None


def test_delete_cook():
    import pytest
    store = Store(":memory:")
    cook = store.start_cook(1.0)
    store.add_sample(2.0, cook, (1.0, None, None, None), None)
    store.add_event(cook, 2.0, "target", 1, 1.0, "1")
    with pytest.raises(ValueError, match="end the cook"):
        store.delete_cook(cook)
    store.end_cook(cook, 3.0, "manual")
    store.add_sample(2.5, cook, (1.0, None, None, None), None)  # still in the write buffer
    assert store.delete_cook(cook) is True
    assert store.get_cook(cook) is None and store.samples(cook) == [] and store.events(cook) == []
    store.flush()
    assert store._db.execute("SELECT COUNT(*) FROM samples").fetchone()[0] == 0
    assert store.delete_cook(cook) is False


def test_old_database_gets_new_columns(tmp_path):
    import sqlite3
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE cooks (id INTEGER PRIMARY KEY, started_at REAL NOT NULL, ended_at REAL, "
                      "end_reason TEXT, device TEXT); INSERT INTO cooks VALUES (1, 1.0, 2.0, 'manual', 'AA');")
    con.commit(); con.close()
    store = Store(str(path))
    c = store.get_cook(1)
    assert (c["name"], c["notes"], c["probe_names"]) == (None, None, None)
    store.update_cook(1, name="Old cook")
    assert store.list_cooks()[0]["name"] == "Old cook"


def test_stats_include_unsaved_samples_without_forcing_a_write():
    store = Store(":memory:")
    cook = store.start_cook(0.0)
    store.add_sample(1.0, cook, (100.0, None, None, None), None)
    store.flush()
    store.add_sample(2.0, cook, (130.0, 20.0, None, None), None)
    stats = store.cook_stats(cook, now=10.0)
    assert store.pending == 1  # review L1: reading stats did not commit
    assert stats["probes"][0] == {"number": 1, "min": 100.0, "max": 130.0}
    assert stats["probes"][1] == {"number": 2, "min": 20.0, "max": 20.0}
