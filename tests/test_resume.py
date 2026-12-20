"""Ending a cook survives a service restart; an ended cook can be resumed."""

import pytest

from bbq.cook import read_boot_id
from bbq.device import RESUME_OFFER_SECONDS, RESUME_WINDOW_SECONDS
from bbq.web import make_app
from conftest import ADDR, DEV, Clock, dev, frame

H = {"X-BBQ": "1"}
T0 = 1_765_800_000.0


def restart(make_gateway, gw, path, wall, boot_id):
    gw.store.close()
    return make_gateway(path=path, mono=Clock(5.0), wall=wall, boot_id=boot_id)


def test_boot_id(tmp_path):
    f = tmp_path / "boot_id"
    f.write_text("abc-123\n")
    assert read_boot_id(str(f)) == "abc-123"
    assert read_boot_id(str(tmp_path / "missing")) is None


async def test_end_hold_survives_a_service_restart(make_gateway, tmp_path):
    path, wall = str(tmp_path / "h.db"), Clock(T0)
    gw = make_gateway(path=path, wall=wall, boot_id="boot-1")
    gw.on_frame(ADDR, frame(110.0, 60.0), -60)
    assert dev(gw).end_cook("manual")

    gw2 = restart(make_gateway, gw, path, Clock(T0 + 120), "boot-1")  # an update: same boot
    d = dev(gw2)
    assert d.tracker.blocked
    gw2.on_frame(ADDR, frame(110.0, 60.0), -60)  # thermometer still on: no new cook
    assert not d.tracker.active


async def test_a_reboot_forgets_the_hold(make_gateway, tmp_path):
    path, wall = str(tmp_path / "r.db"), Clock(T0)
    gw = make_gateway(path=path, wall=wall, boot_id="boot-1")
    gw.on_frame(ADDR, frame(110.0, 60.0), -60)
    dev(gw).end_cook("manual")

    for boot in ("boot-2", None):  # power cut, or a system without boot ids
        gw = restart(make_gateway, gw, path, Clock(T0 + 120), boot)
        assert not dev(gw).tracker.blocked
    gw.on_frame(ADDR, frame(110.0, 60.0), -60)
    assert dev(gw).tracker.active


async def test_starting_a_cook_clears_the_hold(make_gateway, tmp_path):
    path, wall = str(tmp_path / "c.db"), Clock(T0)
    gw = make_gateway(path=path, wall=wall, boot_id="boot-1")
    gw.on_frame(ADDR, frame(110.0), -60)
    d = dev(gw)
    d.end_cook("manual")
    assert d.start_cook()
    d.end_cook("auto")  # ended by silence: no hold
    gw2 = restart(make_gateway, gw, path, Clock(T0 + 60), "boot-1")
    assert not dev(gw2).tracker.blocked


async def test_resume_an_ended_cook(make_gateway, tmp_path):
    wall = Clock(T0)
    gw = make_gateway(wall=wall, boot_id="boot-1")
    d = dev(gw)
    d.set_probe_alert(2, "target", 63)
    gw.on_frame(ADDR, frame(110.0, 64.0), -60)
    assert d.ack(2)
    cook = d.cook_id
    wall.t += 60
    d.end_cook("manual")
    offer = d.state()["cook"]["resumable"]
    assert offer["cook_id"] == cook and offer["end_reason"] == "manual"

    wall.t += 60
    d.resume_cook(cook)
    assert d.tracker.active and d.cook_id == cook and d.cook_started_at == T0
    assert gw.store.get_cook(cook)["ended_at"] is None
    assert d.state()["cook"]["resumable"] is None
    assert d.alerts.probes[1].reached and d.alerts.probes[1].acked  # no repeat of an alert already dealt with
    sent = len(gw.notifier.sent)
    gw.on_frame(ADDR, frame(110.0, 65.0), -60)
    gw.tick()
    assert len(gw.notifier.sent) == sent
    with pytest.raises(ValueError):
        d.resume_cook(cook)  # already running


async def test_too_old_to_resume(make_gateway):
    wall = Clock(T0)
    gw = make_gateway(wall=wall)
    d = dev(gw)
    gw.on_frame(ADDR, frame(110.0), -60)
    cook = d.cook_id
    d.end_cook("manual")
    wall.t += RESUME_WINDOW_SECONDS + 1
    assert d.resumable() is None
    with pytest.raises(ValueError):
        d.resume_cook(cook)


async def test_a_cook_that_started_by_itself_folds_into_the_last_one(make_gateway, tmp_path):
    path, wall = str(tmp_path / "p.db"), Clock(T0)
    gw = make_gateway(path=path, wall=wall)
    gw.on_frame(ADDR, frame(120.0, 50.0), -60)
    old = dev(gw).cook_id
    for _ in range(3):
        wall.t += 60
        gw.on_frame(ADDR, frame(121.0, 51.0), -60)
    gw.store.close()

    # Power cut for 3 hours: the old cook goes stale and a new one starts by itself.
    wall2, mono = Clock(T0 + 3 * 3600), Clock(5.0)
    gw2 = make_gateway(path=path, mono=mono, wall=wall2)
    d = dev(gw2)
    gw2.tick()
    assert gw2.store.get_cook(old)["end_reason"] == "stale"
    mono.t += 5
    gw2.on_frame(ADDR, frame(125.0, 60.0), -60)
    new = d.cook_id
    assert d.tracker.active and new != old
    for _ in range(2):
        wall2.t += 60
        mono.t += 60
        gw2.on_frame(ADDR, frame(126.0, 61.0), -60)
    assert d.state()["cook"]["resumable"]["cook_id"] == old

    d.resume_cook(old)
    assert d.cook_id == old and d.tracker.active
    assert gw2.store.get_cook(new) is None
    cook = gw2.store.get_cook(old)
    assert cook["ended_at"] is None and cook["started_at"] == T0
    temps = [p[1] for _, p, _ in gw2.store.samples(old)]
    assert temps[0] == 50.0 and temps[-1] == 61.0  # one chart: before and after the cut
    wall2.t += 60
    gw2.on_frame(ADDR, frame(127.0, 62.0), -60)
    gw2.store.flush()
    assert gw2.store.samples(old)[-1][1][1] == 62.0


async def test_keep_new_cook_and_offer_expiry(make_gateway):
    wall, mono = Clock(T0), Clock(1000.0)
    gw = make_gateway(wall=wall, mono=mono)
    d = dev(gw)
    gw.on_frame(ADDR, frame(110.0), -60)
    d.end_cook("auto")
    wall.t += 60
    d.start_cook()  # started by hand: no offer
    assert d.resumable() is None
    d.end_cook("auto")
    mono.t += 4000  # off long enough for a new cook to start by itself
    wall.t += 60
    gw.on_frame(ADDR, frame(110.0), -60)
    assert d.resumable() is not None
    assert d.keep_new_cook()
    assert d.resumable() is None

    d.end_cook("auto")
    mono.t += 4000
    gw.on_frame(ADDR, frame(110.0), -60)
    assert d.resumable() is not None
    wall.t += RESUME_OFFER_SECONDS + 1
    assert d.resumable() is None


async def test_web_resume(aiohttp_client, make_gateway):
    gw = make_gateway()
    c = await aiohttp_client(make_app(gw))
    gw.on_frame(ADDR, frame(110.0), -60)
    d = dev(gw)
    cook = d.cook_id
    d.end_cook("manual")
    url = f"/api/devices/{DEV}/cook"
    r = await c.post(url + "/resume", json={"cook_id": "x"}, headers=H)
    assert r.status == 400
    r = await c.post(url + "/resume", json={"cook_id": cook + 5}, headers=H)
    assert r.status == 409
    r = await c.post(url + "/resume", json={"cook_id": cook}, headers=H)
    assert r.status == 200 and d.cook_id == cook
    r = await c.post(url + "/keep-new", headers=H)
    assert r.status == 200 and (await r.json())["changed"] is True
