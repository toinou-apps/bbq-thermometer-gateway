import asyncio

import pytest

from bbq.config import Config
from bbq.gateway import RateLimited
from bbq.store import Store
from conftest import ADDR, ADDR2, DEV, DEV2, Clock, dev, frame


def keys(gw):
    return [n.key for n in gw.notifier.sent]


def titles(gw):
    return [n.title for n in gw.notifier.sent]


async def settle():
    await asyncio.sleep(0)
    await asyncio.sleep(0)


# --- single thermometer ------------------------------------------------------------

async def test_auto_lock_when_no_thermometers_configured(make_gateway):
    mono, wall = Clock(1000.0), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall, devices=None)
    assert gw.devices == {}
    gw.on_frame(ADDR.lower(), frame(None, None, None, None), -60)
    d = dev(gw)
    assert d.name == "Thermometer" and not d.tracker.active
    assert gw.store.get_setting("devices") == [{"address": ADDR, "name": "Thermometer"}]

    mono.t += 1; wall.t += 1
    gw.on_frame(ADDR, frame(25.0, 5.0), -61)
    assert d.tracker.active and d.cook_id is not None
    await settle()
    assert gw.pinger.calls == [True]

    gw.on_frame(ADDR2, frame(99.0), -40)  # a second one is not auto-adopted
    assert list(gw.devices) == [DEV]
    assert [u["address"] for u in gw.state()["unknown_devices"]] == [ADDR2]

    for _ in range(10):
        mono.t += 1; wall.t += 1
        gw.on_frame(ADDR, frame(26.0, 5.0), -61)
    assert len(gw.store.samples(d.cook_id)) == 3  # 1 at start + every 5 s


async def test_sampling_survives_jitter_and_clock_steps(make_gateway):
    cfg = Config()
    cfg.storage.sample_seconds = 1
    mono, wall = Clock(), Clock(1_765_800_000.3)
    gw = make_gateway(cfg=cfg, mono=mono, wall=wall)
    for i in range(60):  # readings arrive slightly early or late around 1 s
        step = 0.998 if i % 2 else 1.002
        mono.t += step; wall.t += step
        gw.on_frame(ADDR, frame(100.0), -60)
    cook = dev(gw).cook_id
    assert len(gw.store.samples(cook)) == 60
    wall.t -= 3600  # clock stepped back an hour: recording carries on
    for _ in range(5):
        mono.t += 1; wall.t += 1
        gw.on_frame(ADDR, frame(100.0), -60)
    assert len(gw.store.samples(cook)) == 65


async def test_no_samples_without_cook(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    for _ in range(20):
        mono.t += 1; wall.t += 1
        gw.on_frame(ADDR, frame(None, None, None, None), -60)
    gw.store.flush()
    assert gw.store._db.execute("SELECT COUNT(*) FROM samples").fetchone()[0] == 0


async def test_user_example_grill_range_and_meat_target(make_gateway):
    mono = Clock()
    gw = make_gateway(mono=mono)
    d = dev(gw)
    d.set_name(1, "Grill")
    d.set_name(2, "  Brisket  ")
    d.set_probe_alert(1, "range", low=100, high=150)
    d.set_probe_alert(2, "target", target=70)
    gw.on_frame(ADDR, frame(120.0, 60.0), -60)  # grill up to temperature
    for _ in range(130):
        mono.t += 1
        gw.on_frame(ADDR, frame(95.0, 69.0), -60)
    # One thermometer: no thermometer name in the titles.
    assert titles(gw) == ["Grill too low: 95 °C"]
    gw.on_frame(ADDR, frame(120.0, 70.4), -60)
    assert titles(gw)[-1] == "Brisket reached 70 °C"
    state = gw.state()["devices"][0]
    assert state["probes"][0]["mode"] == "range" and state["probes"][0]["range_status"] == "ok"
    assert state["probes"][1]["name"] == "Brisket"


async def test_target_alert_flow_and_end_cook(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    d = dev(gw)
    d.set_probe_alert(2, "target", 63)
    gw.on_frame(ADDR, frame(110.0, 60.0), -60)
    gw.on_frame(ADDR, frame(110.0, 63.2), -60)
    assert keys(gw) == ["target:2"]
    assert gw.notifier.sent[0].actions[0].url == f"http://bbq-pi:8080/api/devices/{DEV}/probes/2/ack"

    mono.t += 120
    gw.tick()
    assert titles(gw)[-1].startswith("Reminder 1/")
    assert d.ack(2)
    mono.t += 600
    gw.on_frame(ADDR, frame(110.0, 64.0), -60)
    gw.tick()
    assert len(gw.notifier.sent) == 2

    cook = d.cook_id
    assert d.end_cook("manual")
    await settle()
    assert gw.store.get_cook(cook)["end_reason"] == "manual"
    assert d.tracker.blocked
    gw.on_frame(ADDR, frame(110.0, 64.0), -60)
    assert not d.tracker.active
    assert gw.pinger.calls == [True, False]


async def test_setting_target_below_current_value_alerts_now(make_gateway):
    gw = make_gateway()
    gw.on_frame(ADDR, frame(110.0, 70.0), -60)
    dev(gw).set_probe_alert(2, "target", 63)
    assert keys(gw) == ["target:2"]


async def test_lost_contact_then_auto_end(make_gateway):
    mono = Clock()
    gw = make_gateway(mono=mono)
    d = dev(gw)
    gw.on_frame(ADDR, frame(100.0), -60)
    mono.t += 299
    gw.tick()
    assert keys(gw) == []
    mono.t += 1
    gw.tick()
    assert keys(gw) == ["lost_contact"]
    assert gw.notifier.sent[0].title == "Lost contact with the thermometer"
    assert gw.state()["devices"][0]["link"]["lost_contact"] is True

    mono.t += 120 * 60
    gw.tick()
    await settle()
    assert not d.tracker.active and not d.tracker.blocked
    assert gw.store.list_cooks()[0]["end_reason"] == "auto"


async def test_manual_start_while_thermometer_silent(make_gateway):
    mono = Clock()
    gw = make_gateway(mono=mono)
    d = dev(gw)
    gw.on_frame(ADDR, frame(100.0), -60)
    d.end_cook("manual")
    mono.t += 3 * 3600
    assert d.start_cook()
    gw.tick()
    assert d.tracker.active and keys(gw) == []
    mono.t += 300
    gw.tick()
    assert keys(gw) == ["lost_contact"]


async def test_restart_resumes_cook_settings_and_alert_state(make_gateway, tmp_path):
    path = str(tmp_path / "persist.db")
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(path=path, mono=mono, wall=wall)
    d = dev(gw)
    d.set_probe_alert(1, "target", 60)
    d.set_probe_alert(3, "range", low=100, high=130)
    d.set_name(1, "Brisket")
    gw.on_frame(ADDR, frame(61.0), -60)
    assert keys(gw) == ["target:1"]
    d.ack(1)
    cook = d.cook_id
    gw.store.close()

    mono2 = Clock(5.0)
    gw2 = make_gateway(path=path, mono=mono2, wall=Clock(wall.t + 60))
    d2 = dev(gw2)
    assert d2.tracker.active and d2.cook_id == cook
    assert d2.names[0] == "Brisket"
    assert d2.alerts.settings()["probes"][2]["mode"] == "range"
    await gw2.start()
    assert gw2.pinger.calls == [True]
    for _ in range(60):
        mono2.t += 10
        gw2.on_frame(ADDR, frame(62.0), -60)
        gw2.tick()
    assert keys(gw2) == []  # acknowledged target does not page again
    await gw2.stop()


async def test_stale_cook_after_power_cut_is_ended_not_paged(make_gateway, tmp_path):
    path = str(tmp_path / "p.db")
    wall = Clock(1_765_800_000.0)
    gw = make_gateway(path=path, wall=wall)
    gw.on_frame(ADDR, frame(50.0), -60)
    cook = dev(gw).cook_id
    gw.store.close()

    gw2 = make_gateway(path=path, mono=Clock(5.0), wall=Clock(wall.t + 3 * 86400))
    assert dev(gw2).tracker.active
    gw2.tick()
    assert not dev(gw2).tracker.active
    assert gw2.store.get_cook(cook)["end_reason"] == "stale"
    assert keys(gw2) == []


async def test_stale_check_waits_for_clock_correction(make_gateway, tmp_path):
    path = str(tmp_path / "p.db")
    wall = Clock(1_765_800_000.0)
    gw = make_gateway(path=path, wall=wall)
    gw.on_frame(ADDR, frame(50.0), -60)
    gw.store.close()

    wall2, mono = Clock(wall.t + 10), Clock(5.0)
    gw2 = make_gateway(path=path, mono=mono, wall=wall2)
    gw2.tick()
    assert dev(gw2).tracker.active
    wall2.t += 3 * 86400
    mono.t += 20
    gw2.tick()
    assert not dev(gw2).tracker.active and keys(gw2) == []


@pytest.mark.allow_swallowed_errors
async def test_frame_errors_do_not_escape(make_gateway, monkeypatch):
    gw = make_gateway()

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(gw.store, "start_cook", boom)
    gw.on_frame(ADDR, frame(50.0), -60)  # must not raise into the radio loop


async def test_set_name_validation(make_gateway):
    d = dev(make_gateway())
    for bad in ("   ", "x" * 25):
        with pytest.raises(ValueError):
            d.set_name(1, bad)
    with pytest.raises(ValueError):
        d.set_name(5, "Grill")


async def test_test_notification_rate_limited(make_gateway):
    mono = Clock()
    gw = make_gateway(mono=mono)
    gw.test_notification()
    with pytest.raises(RateLimited):
        gw.test_notification()
    mono.t += 30
    gw.test_notification()
    assert keys(gw) == ["test", "test"]


# --- several thermometers ----------------------------------------------------------

def two(make_gateway, **kw):
    return make_gateway(devices=(("Smoker", ADDR), ("Kettle", ADDR2)), **kw)


async def test_independent_cooks_and_named_alerts(make_gateway):
    mono = Clock()
    gw = two(make_gateway, mono=mono)
    smoker, kettle = dev(gw, DEV), dev(gw, DEV2)
    smoker.set_name(1, "Brisket")
    smoker.set_probe_alert(1, "target", 90)
    kettle.set_name(1, "Chicken")
    kettle.set_probe_alert(1, "target", 75)

    gw.on_frame(ADDR, frame(80.0), -60)
    assert smoker.tracker.active and not kettle.tracker.active
    await settle()
    gw.on_frame(ADDR2, frame(20.0), -70)
    assert kettle.tracker.active and kettle.cook_id != smoker.cook_id

    gw.on_frame(ADDR2, frame(76.0), -70)
    gw.on_frame(ADDR, frame(91.0), -60)
    assert titles(gw) == ["Kettle · Chicken reached 75 °C", "Smoker · Brisket reached 90 °C"]
    assert gw.notifier.sent[0].actions[0].url.endswith(f"/api/devices/{DEV2}/probes/1/ack")

    # Ending one cook leaves the other running; healthchecks stays active.
    kettle.end_cook("manual")
    await settle()
    assert smoker.tracker.active and not kettle.tracker.active
    assert gw.pinger.calls[-1] is True
    smoker.end_cook("manual")
    await settle()
    assert gw.pinger.calls[-1] is False


async def test_lost_contact_is_per_thermometer(make_gateway):
    mono = Clock()
    gw = two(make_gateway, mono=mono)
    gw.on_frame(ADDR, frame(80.0), -60)
    gw.on_frame(ADDR2, frame(80.0), -60)
    for _ in range(31):  # Kettle goes quiet, Smoker keeps reporting
        mono.t += 10
        gw.on_frame(ADDR, frame(80.0), -60)
        gw.tick()
    assert titles(gw) == ["Lost contact with Kettle"]
    n = gw.notifier.sent[0]
    assert n.actions[0].url.endswith(f"/api/devices/{DEV2}/cook/end")
    state = {d["name"]: d for d in gw.state()["devices"]}
    assert state["Kettle"]["link"]["lost_contact"] and not state["Smoker"]["link"]["lost_contact"]


async def test_settings_are_per_thermometer_and_persist(make_gateway, tmp_path):
    path = str(tmp_path / "multi.db")
    gw = two(make_gateway, path=path)
    dev(gw, DEV).set_name(1, "Pit")
    dev(gw, DEV2).set_probe_alert(2, "target", 70)
    gw.store.close()
    gw2 = two(make_gateway, path=path)
    assert dev(gw2, DEV).names[0] == "Pit" and dev(gw2, DEV2).names[0] == "Probe 1"
    assert dev(gw2, DEV2).alerts.probes[1].target == 70 and dev(gw2, DEV).alerts.probes[1].mode == "off"


async def test_unknown_thermometers_listed_and_forgotten(make_gateway):
    mono = Clock()
    gw = make_gateway(mono=mono)
    gw.on_frame("99:99:99:99:99:99", frame(50.0), -85)
    assert gw.state()["unknown_devices"] == [{"address": "99:99:99:99:99:99", "rssi": -85, "seen_ago": 0.0}]
    assert len(gw.devices) == 1
    for i in range(20):  # capped
        gw.on_frame(f"00:00:00:00:00:{i:02X}", frame(50.0), -85)
    assert len(gw.unknown) == 10
    mono.t += 601
    gw.tick()
    assert gw.state()["unknown_devices"] == []


async def test_migrates_single_thermometer_database(tmp_path, make_gateway):
    """A database from before multi-thermometer support keeps its cooks and settings."""
    path = str(tmp_path / "old.db")
    store = Store(path)
    store._db.execute("DROP TABLE cooks")
    store._db.execute("CREATE TABLE cooks (id INTEGER PRIMARY KEY, started_at REAL NOT NULL, "
                      "ended_at REAL, end_reason TEXT)")
    store._db.execute("INSERT INTO cooks (started_at, ended_at, end_reason) VALUES (1.0, 2.0, 'manual')")
    store._db.commit()
    store.set_setting("locked_address", ADDR)
    store.set_setting("probe_names", ["Pit", "Brisket", "P3", "P4"])
    store.set_setting("alert_settings", {"targets": [None, 63.0, None, None],
                                         "pit": {"probe": 1, "low": 100.0, "high": 130.0}})
    store.close()

    gw = two(make_gateway, path=path)
    smoker, kettle = dev(gw, DEV), dev(gw, DEV2)
    assert smoker.names[:2] == ["Pit", "Brisket"]
    assert smoker.alerts.probes[0].mode == "range" and smoker.alerts.probes[1].target == 63.0
    assert kettle.names[0] == "Probe 1" and kettle.alerts.probes[1].mode == "off"
    [old] = gw.store.list_cooks()
    assert old["device"] == ADDR


async def test_state_shape(make_gateway):
    gw = make_gateway()
    s = gw.state()
    assert set(s) == {"now", "version", "units", "source", "public_url", "radio", "auto_lock", "devices", "unknown_devices",
                      "presets", "rules", "notify", "healthchecks", "update"}
    assert s["radio"] == {"ok": None, "error": None} and s["auto_lock"] is False
    gw.set_radio(False, "BleakError: adapter powered off")
    assert gw.state()["radio"] == {"ok": False, "error": "BleakError: adapter powered off"}
    gw.set_radio(True)
    assert gw.state()["radio"] == {"ok": True, "error": None}
    [d] = s["devices"]
    assert set(d) == {"id", "name", "address", "link", "cook", "probes", "source", "removable"}
    assert (d["source"], d["removable"]) == ("config", False)
    assert d["id"] == DEV and d["name"] == "Smoker"
    assert d["link"] == {"up": False, "silence_seconds": None, "rssi": None, "lost_contact": False}
    assert set(d["probes"][0]) == {"number", "name", "value", "mode", "target", "low", "high", "reached", "acked",
                                   "snoozed_for", "repeats", "range_status", "range_alerted", "preset_id",
                                   "heads_up_sent", "drop", "trend"}
    assert d["cook"] == {"active": False, "id": None, "started_at": None, "auto_start_blocked": False,
                         "resumable": None}
    assert s["rules"]["range_grace_seconds"] == 120


# --- start-up noise, recorded on a real IBT-4XS (10:08:2C:46:43:55) --------------------

REAL = "10:08:2C:46:43:55"


def real_frame(p1, p2, p3, p4):
    """Payload exactly as the thermometer sends it: empty sockets 0xFFF6, 0.1 C units."""
    from bbq.decoder import decode_bytes

    def raw(v):
        return "f6ff" if v is None else int(round(v * 10)).to_bytes(2, "little", signed=True).hex()

    data = bytes.fromhex("0000" + "0000" + REAL.replace(":", "").lower() + "".join(raw(v) for v in (p1, p2, p3, p4)))
    return decode_bytes(data)


def test_real_payload_helper_matches_capture():
    # "last payload : 0000:000010082c464355f6ffd200f6fff6ff" from the user's scan.
    from bbq.decoder import decode_bytes
    assert decode_bytes(bytes.fromhex("0000000010082c464355f6ffd200f6fff6ff")) == real_frame(None, 21.0, None, None)


def power_on(gw, mono, wall, then):
    """The sequence recorded when the thermometer is switched on (5 frames/s)."""
    for frame in [real_frame(0.0, 0.0, 0.0, 0.0)] * 4 + [real_frame(301.0, None, None, None)] * 12 + [then] * 30:
        mono.t += 0.2; wall.t += 0.2
        gw.on_frame(REAL, frame, -55)


async def test_switching_on_with_probe_2_ignores_startup_noise(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall, devices=(("Smoker", REAL),))
    power_on(gw, mono, wall, then=real_frame(None, 21.0, None, None))
    d = dev(gw, "10082c464355")
    assert d.tracker.active  # the real probe started the cook
    rows = gw.store.samples(d.cook_id)
    assert rows and all(r[1] == (None, 21.0, None, None) for r in rows), rows
    assert d.latest == (None, 21.0, None, None)


async def test_switching_on_with_nothing_plugged_in_starts_no_cook(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall, devices=(("Smoker", REAL),))
    power_on(gw, mono, wall, then=real_frame(None, None, None, None))
    d = dev(gw, "10082c464355")
    assert not d.tracker.active
    assert d.latest == (None, None, None, None)
    assert d.tracker.link_up(mono.t)  # still shown as switched on


async def test_over_range_after_startup_is_a_real_reading(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall, devices=(("Smoker", REAL),))
    power_on(gw, mono, wall, then=real_frame(250.0, 21.0, None, None))
    for _ in range(60):  # well after start-up: probe 1 goes past the 300 C limit
        mono.t += 0.2; wall.t += 0.2
        gw.on_frame(REAL, real_frame(301.0, 21.0, None, None), -55)
    assert dev(gw, "10082c464355").latest[0] == 301.0


async def test_startup_filter_applies_again_after_switching_off_and_on(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall, devices=(("Smoker", REAL),))
    power_on(gw, mono, wall, then=real_frame(None, 21.0, None, None))
    mono.t += 120; wall.t += 120  # switched off for 2 minutes
    power_on(gw, mono, wall, then=real_frame(None, 22.0, None, None))
    d = dev(gw, "10082c464355")
    assert all(r[1][0] is None for r in gw.store.samples(d.cook_id))


# --- trend, heads-up, drop, history events ------------------------------------------

def cook_minutes(gw, mono, wall, minutes, pit, meat, step=5.0):
    """Feed one frame every `step` s; pit/meat are functions of elapsed minutes."""
    t = 0.0
    while t <= minutes * 60:
        gw.on_frame(ADDR, frame(pit(t / 60), meat(t / 60)), -60)
        gw.tick()
        mono.t += step; wall.t += step; t += step


async def test_ready_at_estimate_and_heads_up(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    d = dev(gw)
    d.set_name(2, "Brisket")
    d.set_probe_alert(2, "target", 70)
    # Meat rises 0.5 °C/min from 40 °C: reaches 70 °C after 60 min.
    cook_minutes(gw, mono, wall, 3, pit=lambda m: 120.0, meat=lambda m: 40 + 0.5 * m)
    p = gw.state()["devices"][0]["probes"][1]
    assert p["trend"]["eta_seconds"] is None  # only 3 min of data: no estimate yet
    cook_minutes(gw, mono, wall, 30, pit=lambda m: 120.0, meat=lambda m: 41.5 + 0.5 * m)
    p = gw.state()["devices"][0]["probes"][1]
    assert p["trend"]["rate_per_min"] == pytest.approx(0.5, abs=0.01)
    assert p["trend"]["eta_seconds"] == pytest.approx((70 - p["value"]) / 0.5 * 60, rel=0.05)
    assert 19 <= p["trend"]["basis_minutes"] <= 20.5
    assert not [n for n in gw.notifier.sent if n.key == "heads_up:2"]
    cook_minutes(gw, mono, wall, 15, pit=lambda m: 120.0, meat=lambda m: 56.5 + 0.5 * m)
    [heads] = [n for n in gw.notifier.sent if n.key == "heads_up:2"]
    assert heads.title == "Brisket about 15 min from 70 °C"
    pit = gw.state()["devices"][0]["probes"][0]
    assert pit["trend"]["eta_seconds"] is None  # mode off: no estimate
    events = gw.store.events(d.cook_id)
    assert [e["kind"] for e in events] == ["heads_up"] and events[0]["probe"] == 2


async def test_drop_alert_end_to_end_and_history(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    d = dev(gw)
    d.set_name(1, "Grill")
    d.set_probe_alert(1, "range", low=80, high=150)
    cook_minutes(gw, mono, wall, 10, pit=lambda m: 125.0, meat=lambda m: 50.0)
    # Lid open: 12 °C dip for 1 minute, recovers: no alert.
    cook_minutes(gw, mono, wall, 1, pit=lambda m: 113.0, meat=lambda m: 50.0)
    cook_minutes(gw, mono, wall, 3, pit=lambda m: 125.0, meat=lambda m: 50.0)
    assert not [n for n in gw.notifier.sent if n.key.startswith("drop:")]
    # Fire dying: down 8 °C and stays there.
    cook_minutes(gw, mono, wall, 4, pit=lambda m: 117.0, meat=lambda m: 50.0)
    [n] = [n for n in gw.notifier.sent if n.key == "drop:1"]
    assert n.title == "Grill dropping: 117 °C"
    assert gw.state()["devices"][0]["probes"][0]["drop"]["alerted"] is True
    # The meat probe (mode off) never alerts on drops.
    assert not [n for n in gw.notifier.sent if n.key == "drop:2"]
    summary = gw.cook_summary(gw.store.get_cook(d.cook_id))
    assert [e["kind"] for e in gw.store.events(d.cook_id)] == ["drop"]
    assert summary["probe_names"][0] == "Grill"
    assert summary["stats"]["probes"][0]["max"] == 125.0 and summary["stats"]["probes"][0]["min"] == 113.0


async def test_target_event_gives_time_to_target(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    d = dev(gw)
    d.set_probe_alert(2, "target", 60)
    cook_minutes(gw, mono, wall, 25, pit=lambda m: 120.0, meat=lambda m: 40 + m)
    stats = gw.cook_summary(gw.store.get_cook(d.cook_id))["stats"]
    [reached] = stats["targets_reached"]
    assert reached["probe"] == 2 and reached["target"] == 60.0
    assert reached["after_seconds"] == pytest.approx(20 * 60, abs=10)


async def test_drop_alert_survives_restart_and_history_rebuilds(make_gateway, tmp_path):
    path = str(tmp_path / "trend.db")
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(path=path, mono=mono, wall=wall)
    dev(gw).set_probe_alert(2, "target", 90)
    cook_minutes(gw, mono, wall, 20, pit=lambda m: 120.0, meat=lambda m: 40 + 0.5 * m)
    gw.store.close()
    mono2, wall2 = Clock(5.0), Clock(wall.t + 10)
    gw2 = make_gateway(path=path, mono=mono2, wall=wall2)
    assert len(dev(gw2).history) >= 200  # last 20 min reloaded from the database
    gw2.on_frame(ADDR, frame(120.0, 50.2), -60)
    gw2.tick()
    p = gw2.state()["devices"][0]["probes"][1]
    assert p["trend"]["rate_per_min"] == pytest.approx(0.5, abs=0.02)  # estimate available straight away


async def test_settings_change_applies_to_running_cook(make_gateway):
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    dev(gw).set_probe_alert(1, "range", low=80, high=150)
    gw.settings.update({"drop_c": 20, "drop_grace_seconds": 0})
    cook_minutes(gw, mono, wall, 5, pit=lambda m: 125.0, meat=lambda m: 50.0)
    cook_minutes(gw, mono, wall, 2, pit=lambda m: 110.0, meat=lambda m: 50.0)  # 15 °C < 20
    assert not [n for n in gw.notifier.sent if n.key == "drop:1"]
    assert gw.state()["rules"]["drop_c"] == 20.0


# --- review findings (Sonnet 5.5 review of the trend/drop features) -----------------

async def test_resting_meat_cooling_past_hysteresis_gives_no_heads_up_or_drop(make_gateway):
    # H1: target 90, rise 1 °C/min to 91, then rest: cools 0.7 °C/min well past 90-2 and 90-5.
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    dev(gw).set_probe_alert(2, "target", 90)
    cook_minutes(gw, mono, wall, 30, pit=lambda m: 120.0, meat=lambda m: 61 + m)
    dev(gw).ack(2)
    cook_minutes(gw, mono, wall, 25, pit=lambda m: 120.0, meat=lambda m: 91 - 0.7 * m)
    keys = [n.key for n in gw.notifier.sent]
    assert keys.count("heads_up:2") <= 1 and "drop:2" not in keys, keys
    assert keys.count("target:2") == 1


async def test_stall_is_seen_as_not_rising_now(make_gateway):
    # S2: fast rise then flat (the stall). The 20-min average still predicts
    # arrival, but the recent rate - which gates the heads-up - is ~0.
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    dev(gw).set_probe_alert(2, "target", 95)
    cook_minutes(gw, mono, wall, 12, pit=lambda m: 120.0, meat=lambda m: 30 + 3 * m)
    cook_minutes(gw, mono, wall, 8, pit=lambda m: 120.0, meat=lambda m: 66.0)
    t = dev(gw).trends[1]
    assert t["eta_seconds"] is not None and t["rate"] > 0.5
    assert abs(t["recent_rate"]) < 0.05


async def test_clock_stepping_back_does_not_break_the_estimate(make_gateway):
    # M1
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    dev(gw).set_probe_alert(2, "target", 90)
    cook_minutes(gw, mono, wall, 30, pit=lambda m: 120.0, meat=lambda m: 40 + 0.5 * m)
    wall.t -= 3600
    cook_minutes(gw, mono, wall, 6, pit=lambda m: 120.0, meat=lambda m: 55 + 0.5 * m)
    trend = gw.state()["devices"][0]["probes"][1]["trend"]
    assert trend["rate_per_min"] == pytest.approx(0.5, abs=0.02) and trend["basis_minutes"] > 0
    assert len(dev(gw).history) < 100


async def test_a_bogus_above_range_reading_does_not_cause_a_drop_alert(make_gateway):
    # S1: one 301.0 (above range) mid-cook must not become the "peak".
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    dev(gw).set_probe_alert(1, "range", low=80, high=400)
    cook_minutes(gw, mono, wall, 2, pit=lambda m: 120.0, meat=lambda m: 50.0)
    cook_minutes(gw, mono, wall, 0, pit=lambda m: 301.0, meat=lambda m: 50.0)
    cook_minutes(gw, mono, wall, 5, pit=lambda m: 120.0, meat=lambda m: 50.0)
    assert not [n for n in gw.notifier.sent if n.key == "drop:1"]


async def test_range_probe_below_min_gets_the_range_alert_not_also_a_drop(make_gateway):
    # L2: a range probe falling out of range was paged twice.
    mono, wall = Clock(), Clock(1_765_800_000.0)
    gw = make_gateway(mono=mono, wall=wall)
    dev(gw).set_probe_alert(1, "range", low=110, high=150)
    cook_minutes(gw, mono, wall, 5, pit=lambda m: 120.0, meat=lambda m: 50.0)
    cook_minutes(gw, mono, wall, 5, pit=lambda m: 100.0, meat=lambda m: 50.0)
    keys = [n.key for n in gw.notifier.sent]
    assert "range:1" in keys and "drop:1" not in keys, keys


async def test_estimate_works_with_the_smallest_window(make_gateway):
    # M3: a 10-min window (the minimum on the page) must produce an estimate.
    mono, wall = Clock(), Clock(1_765_800_000.3)
    gw = make_gateway(mono=mono, wall=wall)
    gw.settings.update({"trend_window_minutes": 10})
    dev(gw).set_probe_alert(2, "target", 90)
    cook_minutes(gw, mono, wall, 6, pit=lambda m: 120.0, meat=lambda m: 40 + 0.5 * m, step=5.0)
    assert gw.state()["devices"][0]["probes"][1]["trend"]["eta_seconds"] is not None
