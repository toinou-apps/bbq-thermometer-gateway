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
