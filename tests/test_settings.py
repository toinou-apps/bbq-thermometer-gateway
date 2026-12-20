import pytest

from bbq.config import Config
from bbq.settings import Settings
from bbq.store import Store


def test_defaults_from_config_and_update_applies_live(tmp_path):
    cfg = Config()
    store = Store(str(tmp_path / "s.db"))
    s = Settings(cfg, store)
    assert s.values()["heads_up_minutes"] == 15.0 and s.values()["range_grace_seconds"] == 120
    s.update({"heads_up_minutes": 20, "drop_c": 7.5, "range_grace_seconds": 300, "lost_contact_minutes": 3})
    assert cfg.alerts.heads_up_minutes == 20.0 and isinstance(cfg.alerts.heads_up_minutes, float)
    assert cfg.alerts.pit_grace_seconds == 300 and isinstance(cfg.alerts.pit_grace_seconds, int)
    assert cfg.cook.lost_contact_minutes == 3.0
    assert s.describe()["changed"] == ["drop_c", "heads_up_minutes", "lost_contact_minutes", "range_grace_seconds"]
    store.close()

    # Saved: a restart with a fresh config gets the page's values back.
    cfg2 = Config()
    s2 = Settings(cfg2, Store(str(tmp_path / "s.db")))
    assert cfg2.alerts.drop_c == 7.5 and s2.defaults["drop_c"] == 5.0
    s2.update({"drop_c": None})  # back to the config.toml value
    assert cfg2.alerts.drop_c == 5.0 and "drop_c" not in s2.describe()["changed"]


@pytest.mark.parametrize("changes", [
    {"nope": 1}, {"heads_up_minutes": -1}, {"heads_up_minutes": 121}, {"max_repeats": 2.5},
    {"drop_c": "5"}, {"drop_c": True}, {"drop_c": float("nan")}, {"repeat_minutes": 0.1},
])
def test_invalid_changes_rejected_without_partial_apply(changes):
    cfg = Config()
    s = Settings(cfg, Store(":memory:"))
    with pytest.raises(ValueError):
        s.update({"snooze_minutes": 9, **changes})
    assert cfg.alerts.snooze_minutes == 5.0  # nothing applied


def test_invalid_saved_values_are_ignored():
    store = Store(":memory:")
    store.set_setting("settings", {"drop_c": 9999, "snooze_minutes": 7, "bogus": 1})
    cfg = Config()
    Settings(cfg, store)
    assert cfg.alerts.drop_c == 5.0 and cfg.alerts.snooze_minutes == 7.0


def test_describe_shape():
    d = Settings(Config(), Store(":memory:")).describe()
    assert set(d) == {"values", "defaults", "limits", "changed", "choices"}
    assert d["choices"]["units"] == {"value": "C", "default": "C", "options": ["C", "F"]}
    assert d["limits"]["heads_up_minutes"] == [0, 120]
    assert set(d["values"]) == set(d["defaults"]) == set(d["limits"])


def test_setting_back_to_the_default_is_not_marked_changed():
    s = Settings(Config(), Store(":memory:"))
    s.update({"drop_c": 9})
    s.update({"drop_c": 5})
    assert s.describe()["changed"] == []


def test_window_minimum_is_twice_the_minimum_data():
    with pytest.raises(ValueError):
        Settings(Config(), Store(":memory:")).update({"trend_window_minutes": 6})


def test_units_choice_saved_and_validated():
    store = Store(":memory:")
    cfg = Config()
    s = Settings(cfg, store)
    s.update({"units": "F"})
    assert cfg.alerts.units == "F" and s.describe()["choices"]["units"]["value"] == "F"
    assert "units" not in s.describe()["values"]  # number fields only
    cfg2 = Config()
    Settings(cfg2, store)  # restored after a restart
    assert cfg2.alerts.units == "F"
    for bad in ("K", "f", 1, True):
        with pytest.raises(ValueError, match="units must be one of C, F"):
            s.update({"units": bad})
    s.update({"units": None})
    assert cfg.alerts.units == "C" and "units" not in s.overrides
