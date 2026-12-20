import pytest

from bbq.alerts import AlertEngine
from bbq.config import AlertConfig, CookConfig

URL = "http://bbq-pi:8080"


def engine(**alert_overrides):
    cfg = AlertConfig(**alert_overrides)
    return AlertEngine(cfg, CookConfig(), ["Grill", "Brisket", "P3", "P4"], URL + "/")


def reading(value, probe=2):
    probes = [None, None, None, None]
    probes[probe - 1] = value
    return tuple(probes)


def keys(notices):
    return [n.key for n in notices]


# --- target mode -------------------------------------------------------------

def test_target_fires_once_with_actions():
    e = engine()
    e.configure(2, "target", 70)
    assert e.on_reading(0, reading(69.9), True) == []
    [n] = e.on_reading(1, reading(70.0), True)
    assert n.key == "target:2" and n.priority == 5
    assert "Brisket reached 70" in n.title
    labels = [(a.kind, a.label, a.url) for a in n.actions]
    assert labels == [
        ("http", "Acknowledge", f"{URL}/api/probes/2/ack"),
        ("http", "Snooze 5 min", f"{URL}/api/probes/2/snooze"),
        ("view", "Open", f"{URL}/"),
    ]
    assert e.on_reading(2, reading(71.0), True) == []


def test_no_alerts_without_active_cook():
    e = engine()
    e.configure(2, "target", 63)
    e.configure(1, "range", low=100, high=150)
    assert e.on_reading(0, (50.0, 70.0, None, None), cook_active=False) == []
    assert e.on_reading(500, (50.0, 70.0, None, None), cook_active=False) == []
    assert e.tick(500, cook_active=False, lost_contact=True) == []


def test_repeats_until_ack():
    e = engine()
    e.configure(2, "target", 63)
    e.on_reading(0, reading(64.0), True)
    assert e.tick(60, cook_active=True, lost_contact=False) == []
    [r1] = e.tick(120, cook_active=True, lost_contact=False)
    assert r1.title.startswith("Reminder 1/15")
    [r2] = e.tick(240, cook_active=True, lost_contact=False)
    assert r2.title.startswith("Reminder 2/15")
    assert e.ack(2)
    assert e.tick(10_000, cook_active=True, lost_contact=False) == []


def test_repeats_capped():
    e = engine(max_repeats=2)
    e.configure(2, "target", 63)
    e.on_reading(0, reading(64.0), True)
    sent = []
    for t in range(120, 2000, 120):
        sent += e.tick(t, cook_active=True, lost_contact=False)
    assert len(sent) == 2


def test_snooze_then_realert_only_if_still_hot():
    e = engine()
    e.configure(2, "target", 63)
    e.on_reading(0, reading(64.0), True)
    assert e.snooze(2, now=10)
    assert e.tick(200, cook_active=True, lost_contact=False) == []  # snoozed until 310
    [n] = e.tick(310, cook_active=True, lost_contact=False)
    assert n.title.startswith("Reminder 1/15")

    e.snooze(2, now=320)
    e.on_reading(400, reading(62.0), True)  # cooled, but within hysteresis
    assert e.tick(700, cook_active=True, lost_contact=False) == []
    assert e.probes[1].reached


def test_rearm_after_hysteresis():
    e = engine()
    e.configure(2, "target", 63)
    e.on_reading(0, reading(63.5), True)
    e.on_reading(1, reading(61.5), True)
    assert e.probes[1].reached
    e.on_reading(2, reading(60.9), True)
    assert not e.probes[1].reached
    assert keys(e.on_reading(3, reading(63.0), True)) == ["target:2"]


def test_unplugged_probe_does_not_remind():
    e = engine()
    e.configure(2, "target", 63)
    e.on_reading(0, reading(64.0), True)
    e.on_reading(5, reading(None), True)
    assert e.tick(120, cook_active=True, lost_contact=False) == []


def test_ack_and_snooze_noop_when_not_reached():
    e = engine()
    e.configure(2, "target", 63)
    assert not e.ack(2)
    assert not e.snooze(2, 0)
    with pytest.raises(ValueError):
        e.ack(5)
    with pytest.raises(ValueError):
        e.configure(0, "target", 50)


# --- range mode --------------------------------------------------------------

def feed(e, start, end, probes, step=10):
    """Frames every `step` s from start to end inclusive; returns all notices."""
    out = []
    t = start
    while t <= end:
        out += e.on_reading(t, probes, True)
        t += step
    return out


def test_range_low_then_back_in_range():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    feed(e, -10, -10, reading(120.0, probe=1))  # the grill got up to temperature
    assert feed(e, 0, 110, reading(90.0, probe=1)) == []  # lid open, within grace
    [n] = feed(e, 120, 120, reading(91.0, probe=1))
    assert n.key == "range:1" and n.priority == 4
    assert n.title == "Grill too low: 91 °C"
    assert "100–150 °C" in n.message
    assert feed(e, 130, 300, reading(91.0, probe=1)) == []  # once per excursion
    # Just inside the range is not enough after an alert (2 C hysteresis)...
    assert feed(e, 310, 320, reading(101.0, probe=1)) == []
    # ...clearly inside is.
    [back] = feed(e, 330, 330, reading(110.0, probe=1))
    assert back.title == "Grill back in range: 110 °C" and back.priority == 3


def test_range_high_after_grace():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    [n] = feed(e, 0, 120, reading(160.0, probe=1))
    assert "too high" in n.title


def test_range_dip_shorter_than_grace_is_silent():
    e = engine()
    e.configure(1, "range", low=100, high=None)
    feed(e, 0, 100, reading(90.0, probe=1))
    feed(e, 110, 110, reading(105.0, probe=1))
    assert feed(e, 120, 200, reading(90.0, probe=1)) == []


def test_range_switching_side_restarts_grace():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    feed(e, 0, 100, reading(90.0, probe=1))
    assert feed(e, 110, 220, reading(160.0, probe=1)) == []  # jumped from too low to too high
    assert "too high" in feed(e, 230, 230, reading(160.0, probe=1))[0].title


def test_range_timer_restarts_after_data_gap_or_unplug():
    # Review finding #8: the 2 min must be continuous out-of-range readings.
    e = engine()
    e.configure(1, "range", low=100, high=150)
    feed(e, -10, -10, reading(120.0, probe=1))
    feed(e, 0, 60, reading(90.0, probe=1))
    assert feed(e, 180, 180, reading(90.0, probe=1)) == []  # 120 s gap in the data
    assert feed(e, 190, 290, reading(90.0, probe=1)) == []
    assert len(feed(e, 300, 300, reading(90.0, probe=1))) == 1

    e = engine()
    e.configure(1, "range", low=100, high=150)
    feed(e, -10, -10, reading(120.0, probe=1))
    feed(e, 0, 60, reading(90.0, probe=1))
    feed(e, 70, 70, reading(None, probe=1))  # unplugged
    assert feed(e, 80, 190, reading(90.0, probe=1)) == []
    assert len(feed(e, 200, 200, reading(90.0, probe=1))) == 1


def test_range_min_only_and_max_only():
    e = engine()
    e.configure(1, "range", low=100)
    e.configure(3, "range", high=40)
    notices = feed(e, 0, 120, (500.0, None, 50.0, None))
    assert keys(notices) == ["range:3"]
    assert "at most 40 °C" in notices[0].message


def test_range_status_in_snapshot():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    e.on_reading(0, (90.0, None, None, None), True)
    assert e.snapshot(0)["probes"][0]["range_status"] == "heating"
    e.on_reading(1, (120.0, None, None, None), True)
    assert e.snapshot(1)["probes"][0]["range_status"] == "ok"
    e.on_reading(1.5, (90.0, None, None, None), True)
    assert e.snapshot(1.5)["probes"][0]["range_status"] == "low"
    e.on_reading(2, (None, None, None, None), True)
    assert e.snapshot(2)["probes"][0]["range_status"] is None
    assert e.snapshot(2)["probes"][1]["range_status"] is None  # mode off


# --- both together (the user's example) -----------------------------------------

def test_grill_range_and_meat_target_together():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    e.configure(2, "target", 70)
    e.on_reading(0, (120.0, 50.0, None, None), True)
    feed(e, 10, 120, (95.0, 69.0, None, None))
    assert sorted(keys(e.on_reading(130, (95.0, 70.2, None, None), True))) == ["range:1", "target:2"]


# --- restart persistence (review finding #3) ---------------------------------------

def test_runtime_roundtrip_does_not_repage():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    e.configure(2, "target", 70)
    feed(e, 0, 120, (90.0, 71.0, None, None))
    e.ack(2)
    saved_settings, saved_runtime = e.settings(), e.runtime()

    after = engine()
    after.load_settings(saved_settings)
    after.restore_runtime(saved_runtime, now=5)
    assert feed(after, 5, 400, (90.0, 71.0, None, None)) == []
    assert after.tick(400, cook_active=True, lost_contact=False) == []


def test_runtime_restore_resumes_reminders_on_schedule():
    e = engine()
    e.configure(2, "target", 70)
    e.on_reading(0, reading(71.0), True)
    after = engine()
    after.load_settings(e.settings())
    after.restore_runtime(e.runtime(), now=10)
    assert after.on_reading(11, reading(71.0), True) == []
    assert after.tick(60, cook_active=True, lost_contact=False) == []
    assert after.tick(130, cook_active=True, lost_contact=False)[0].title.startswith("Reminder")


# --- configuration ---------------------------------------------------------------

@pytest.mark.parametrize("args, message", [
    (("bogus",), "mode must be"),
    (("target",), "needs a target"),
    (("range",), "minimum, a maximum or both"),
    (("range", None, 150, 100), "minimum must be below"),
    (("range", None, 100, 100), "minimum must be below"),
    (("target", 900), "between"),
    (("range", None, -60, None), "between"),
    (("target", float("nan")), "between"),
    (("range", None, float("-inf"), None), "between"),
])
def test_configure_validation(args, message):
    with pytest.raises(ValueError, match=message):
        engine().configure(1, *args)


def test_switching_mode_clears_other_fields_and_state():
    e = engine()
    e.configure(2, "target", 63)
    e.on_reading(0, reading(64.0), True)
    e.configure(2, "range", None, 100, 150)
    state = e.probes[1]
    assert state.target is None and not state.reached
    assert (state.low, state.high) == (100, 150)
    e.configure(2, "off")
    assert state.config() == {"mode": "off", "target": None, "low": None, "high": None, "preset_id": None,
                              "drop": {"enabled": None, "c": None, "minutes": None}}


def test_settings_roundtrip_and_reset():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    e.configure(2, "target", 70)
    saved = e.settings()
    assert saved["version"] == 2
    other = engine()
    other.load_settings(saved)
    assert other.settings() == saved
    other.load_settings(None)

    e.on_reading(0, (120.0, 71.0, None, None), True)
    assert e.probes[1].reached
    e.reset()
    assert not e.probes[1].reached and e.probes[1].target == 70


def test_migrates_version_1_settings():
    e = engine()
    e.load_settings({"targets": [None, 63.0, None, 90.0], "pit": {"probe": 1, "low": 100.0, "high": 130.0}})
    assert [p.mode for p in e.probes] == ["range", "target", "off", "target"]
    assert (e.probes[0].low, e.probes[0].high) == (100.0, 130.0)
    assert e.probes[3].target == 90.0


def test_invalid_saved_settings_fall_back_to_off():
    e = engine()
    e.load_settings({"probes": [{"mode": "range", "low": 150, "high": 100}, {"mode": "target", "target": 70}]})
    assert e.probes[0].mode == "off"
    assert e.probes[1].mode == "target"


# --- lost contact ------------------------------------------------------------------

def test_lost_contact_once_then_restored():
    e = engine()
    [n] = e.tick(300, cook_active=True, lost_contact=True)
    assert n.key == "lost_contact" and n.priority == 5
    assert ("http", "End cook", f"{URL}/api/cook/end") == (n.actions[0].kind, n.actions[0].label, n.actions[0].url)
    assert e.tick(400, cook_active=True, lost_contact=True) == []
    assert keys(e.on_reading(500, reading(50.0), True)) == ["contact_restored"]
    assert keys(e.tick(900, cook_active=True, lost_contact=True)) == ["lost_contact"]


def test_no_stale_reminders_while_lost():
    e = engine()
    e.configure(2, "target", 63)
    e.on_reading(0, reading(64.0), True)
    assert keys(e.tick(400, cook_active=True, lost_contact=True)) == ["lost_contact"]


def test_snapshot_target():
    e = engine()
    e.configure(2, "target", 63)
    e.on_reading(0, reading(64.0), True)
    e.snooze(2, 0)
    snap = e.snapshot(60)["probes"][1]
    assert snap["reached"] is True and snap["mode"] == "target"
    assert snap["snoozed_for"] == 240


def test_resaving_same_values_does_not_rearm():
    e = engine()
    e.configure(2, "target", 70)
    e.on_reading(0, reading(71.0), True)
    e.ack(2)
    e.configure(2, "target", 70.0)
    assert e.probes[1].reached and e.probes[1].acked
    assert e.on_reading(1, reading(71.0), True) == []
    e.configure(2, "target", 72)  # a real change re-arms
    assert not e.probes[1].reached


# --- heads-up and drop alerts ---------------------------------------------------

def info(value, eta=None, rate=0.5, drop_peak=None, recent=None):
    return {"value": value, "eta_seconds": eta, "rate": rate, "recent_rate": rate if recent is None else recent,
            "drop_peak": drop_peak if drop_peak is not None else value}


def trends(probe, item):
    out = [None, None, None, None]
    out[probe - 1] = item
    return out


def test_heads_up_once_before_target():
    e = engine()
    e.configure(2, "target", 70)
    assert e.on_trends(0, trends(2, info(50.0, eta=1800)), True) == []  # 30 min away
    [n] = e.on_trends(1, trends(2, info(62.0, eta=900)), True)  # 15 min
    assert n.key == "heads_up:2" and n.event == "heads_up" and n.priority == 4
    assert n.title == "Brisket about 15 min from 70 °C"
    assert "estimate" in n.message
    assert e.on_trends(2, trends(2, info(64.0, eta=600)), True) == []  # only once
    assert e.snapshot(2)["probes"][1]["heads_up_sent"] is True


def test_heads_up_rearms_with_the_target_and_can_be_disabled():
    e = engine()
    e.configure(2, "target", 70)
    e.on_trends(0, trends(2, info(62.0, eta=600)), True)
    e.configure(2, "target", 80)  # new target: new heads-up
    assert len(e.on_trends(1, trends(2, info(70.0, eta=600)), True)) == 1
    off = engine(heads_up_minutes=0.0)
    off.configure(2, "target", 70)
    assert off.on_trends(0, trends(2, info(69.0, eta=60)), True) == []


def test_no_heads_up_without_estimate_or_after_target_or_for_range():
    e = engine()
    e.configure(2, "target", 70)
    assert e.on_trends(0, trends(2, info(69.0, eta=None)), True) == []
    e.on_reading(1, reading(70.5), True)  # reached
    assert e.on_trends(2, trends(2, info(70.5, eta=60)), True) == []
    r = engine()
    r.configure(1, "range", low=100, high=150)
    assert [n.key for n in r.on_trends(0, trends(1, info(120.0, eta=60)), True)] == []
    assert e.on_trends(3, trends(2, info(65.0, eta=60)), cook_active=False) == []


def test_drop_alert_after_grace():
    e = engine()  # defaults: 5 °C in 10 min, grace 120 s
    e.configure(1, "range", low=100, high=150)
    assert e.on_trends(0, trends(1, info(126.0, drop_peak=130.0)), True) == []  # 4 °C: fine
    assert e.on_trends(10, trends(1, info(124.0, drop_peak=130.0)), True) == []  # 6 °C: grace starts
    assert e.on_trends(129, trends(1, info(123.0, drop_peak=130.0)), True) == []
    [n] = e.on_trends(130, trends(1, info(123.0, drop_peak=130.0)), True)
    assert n.key == "drop:1" and n.event == "drop" and n.priority == 4
    assert n.title == "Grill dropping: 123 °C"
    assert "fell 7.0 °C in the last 10 min (from 130 °C)" in n.message
    assert e.on_trends(200, trends(1, info(120.0, drop_peak=130.0)), True) == []  # once


def test_lid_opening_shorter_than_grace_is_silent():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    e.on_trends(0, trends(1, info(110.0, drop_peak=130.0)), True)
    e.on_trends(60, trends(1, info(118.0, drop_peak=130.0)), True)
    assert e.on_trends(90, trends(1, info(127.0, drop_peak=130.0)), True) == []  # recovered
    assert e.on_trends(300, trends(1, info(110.0, drop_peak=130.0)), True) == []  # new dip, grace restarts


def test_drop_rearms_after_recovery():
    e = engine(drop_grace_seconds=0)
    e.configure(1, "target", 90)
    assert len(e.on_trends(0, trends(1, info(60.0, drop_peak=66.0)), True)) == 1
    assert e.on_trends(1, trends(1, info(62.0, drop_peak=66.0)), True) == []  # still 4 down: not re-armed
    e.on_trends(2, trends(1, info(64.0, drop_peak=66.0)), True)  # within 2.5 °C: re-armed
    assert len(e.on_trends(3, trends(1, info(58.0, drop_peak=66.0)), True)) == 1


def test_no_drop_alert_for_resting_meat_off_probes_or_when_disabled():
    e = engine(drop_grace_seconds=0)
    e.configure(2, "target", 70)
    e.on_reading(0, reading(71.0), True)  # reached: the meat is pulled to rest
    assert e.on_trends(1, trends(2, info(55.0, drop_peak=71.0)), True) == []
    assert e.on_trends(1, trends(3, info(20.0, drop_peak=60.0)), True) == []  # probe 3 mode off
    e.configure(1, "range", low=100, high=150)
    e.set_drop(1, False, None, None)
    assert e.on_trends(2, trends(1, info(90.0, drop_peak=130.0)), True) == []


def test_per_probe_drop_overrides_and_validation():
    e = engine(drop_grace_seconds=0)
    e.configure(1, "range", low=100, high=150)
    e.set_drop(1, None, 15.0, 5)
    assert e.drop_rule(1) == {"enabled": True, "c": 15.0, "minutes": 5.0, "custom": True}
    assert e.on_trends(0, trends(1, info(120.0, drop_peak=130.0)), True) == []  # 10 < 15
    assert len(e.on_trends(1, trends(1, info(114.0, drop_peak=130.0)), True)) == 1
    for bad in ((None, 0.5, None), (None, None, 500), ("yes", None, None), (None, float("nan"), None),
                (None, True, None)):
        with pytest.raises(ValueError):
            e.set_drop(1, *bad)
    assert e.drop_rule(2)["enabled"] is False  # mode off
    assert engine().drop_rule(1) == {"enabled": False, "c": 5.0, "minutes": 10.0, "custom": False}


def test_unplugged_probe_resets_drop_timer():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    e.on_trends(0, trends(1, info(120.0, drop_peak=130.0)), True)
    e.on_trends(100, trends(1, None), True)
    assert e.on_trends(200, trends(1, info(120.0, drop_peak=130.0)), True) == []  # grace restarted at 200


def test_drop_settings_and_heads_up_state_persist():
    e = engine(drop_grace_seconds=0)
    e.configure(1, "range", low=100, high=150)
    e.configure(2, "target", 70)
    e.set_drop(1, None, 8.0, None)
    e.on_trends(0, [info(120.0, drop_peak=130.0), info(65.0, eta=300), None, None], True)
    other = engine(drop_grace_seconds=0)
    other.load_settings(e.settings())
    other.restore_runtime(e.runtime(), now=5)
    assert other.drop_rule(1)["c"] == 8.0
    assert other.on_trends(6, [info(120.0, drop_peak=130.0), info(66.0, eta=240), None, None], True) == []


def test_event_tags_for_history():
    e = engine()
    e.configure(2, "target", 63)
    [n] = e.on_reading(0, reading(64.0), True)
    assert n.event == "target"
    [r] = e.tick(120, cook_active=True, lost_contact=False)
    assert r.event == ""  # reminders are not history events
    [lost] = e.tick(500, cook_active=True, lost_contact=True)
    assert lost.event == "lost_contact"


def test_no_heads_up_when_not_rising_right_now():
    # Review S2: a stall after a fast rise keeps the 20-min estimate short.
    e = engine()
    e.configure(2, "target", 70)
    assert e.on_trends(0, trends(2, info(66.0, eta=300, rate=1.5, recent=0.0)), True) == []
    unknown = {**info(66.0, eta=300, rate=1.5), "recent_rate": None}  # too little recent data
    assert e.on_trends(1, trends(2, unknown), True) == []
    assert len(e.on_trends(2, trends(2, info(66.0, eta=300, rate=1.5, recent=0.4)), True)) == 1


def test_no_too_low_alert_while_the_grill_heats_up():
    # Found while making the README screenshots: every cook with a pit range
    # paged "too low" 2 minutes after lighting.
    e = engine()
    e.configure(1, "range", low=107, high=135)
    t, notices = 0, []
    for temp in range(20, 107):  # 1 °C every 10 s: about 15 minutes of heating
        notices += e.on_reading(t, reading(float(temp), probe=1), True)
        t += 10
    assert notices == []
    assert e.snapshot(t)["probes"][0]["range_status"] == "heating"
    feed(e, t, t + 60, reading(115.0, probe=1))  # in range: now armed
    [n] = feed(e, t + 70, t + 200, reading(95.0, probe=1))
    assert n.title == "Grill too low: 95 °C"


def test_too_hot_still_alerts_straight_away_and_min_only_heats_up_quietly():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    e.configure(3, "range", low=60)
    assert keys(feed(e, 0, 120, (160.0, None, 20.0, None))) == ["range:1"]


def test_heating_up_starts_again_with_each_cook_and_survives_a_restart():
    e = engine()
    e.configure(1, "range", low=100, high=150)
    feed(e, 0, 10, reading(120.0, probe=1))
    saved = e.runtime()
    e2 = engine()
    e2.configure(1, "range", low=100, high=150)
    e2.restore_runtime(saved, 20)
    assert len(feed(e2, 20, 150, reading(90.0, probe=1))) == 1  # still armed after restart
    e.reset()  # new cook
    assert feed(e, 200, 400, reading(90.0, probe=1)) == []


# --- Fahrenheit ---------------------------------------------------------------

def test_fahrenheit_texts_target_and_range():
    e = engine(units="F")
    e.configure(2, "target", 70)
    [n] = e.on_reading(1, reading(70.0), True)
    assert n.title == "Brisket reached 158 °F"
    assert n.message == "Brisket is at 158.0 °F (target 158 °F)."

    r = engine(units="F")
    r.configure(1, "range", low=100, high=150)
    feed(r, -10, -10, reading(120.0, probe=1))
    [low] = feed(r, 0, 120, reading(90.0, probe=1))
    assert low.title == "Grill too low: 194 °F"
    assert "below 212 °F" in low.message and "212–302 °F" in low.message


def test_fahrenheit_texts_heads_up_and_drop():
    e = engine(units="F")
    e.configure(2, "target", 70)
    [n] = e.on_trends(1, trends(2, info(62.0, eta=900)), True)
    assert n.title == "Brisket about 15 min from 158 °F"
    assert "at 143.6 °F" in n.message

    d = engine(units="F")
    d.configure(1, "range", low=100, high=150)
    d.on_trends(10, trends(1, info(124.0, drop_peak=130.0)), True)
    [drop] = d.on_trends(130, trends(1, info(123.0, drop_peak=130.0)), True)
    assert drop.title == "Grill dropping: 253 °F"
    # A fall is a difference: 7 °C is 12.6 °F, not 44.6 °F.
    assert "fell 12.6 °F in the last 10 min (from 266 °F)" in drop.message
