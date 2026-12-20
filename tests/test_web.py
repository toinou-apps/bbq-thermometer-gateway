import pytest

from bbq.web import make_app
from conftest import ADDR, DEV, dev, frame

H = {"X-BBQ": "1"}


@pytest.fixture
async def client(aiohttp_client, make_gateway):
    gw = make_gateway()
    c = await aiohttp_client(make_app(gw))
    c.gw = gw
    return c


async def test_csrf_header_required(client):
    resp = await client.post(f"/api/devices/{DEV}/cook/start", json={})
    assert resp.status == 403
    assert not dev(client.gw).tracker.active


async def test_state_and_index(client):
    resp = await client.get("/api/state")
    assert resp.status == 200
    assert (await resp.json())["source"] == "simulate"
    assert (await client.get("/healthz")).status == 200
    assert (await client.get("/")).status == 200


async def test_configure_probes_ack_snooze(client):
    gw = client.gw
    gw.on_frame(ADDR, frame(110.0, 60.0), -60)
    resp = await client.post(f"/api/devices/{DEV}/probes/1", json={"name": "Grill", "mode": "range", "low": 100, "high": 150},
                             headers=H)
    assert resp.status == 200
    resp = await client.post(f"/api/devices/{DEV}/probes/2", json={"name": "Brisket", "mode": "target", "target": 70}, headers=H)
    assert resp.status == 200
    gw.on_frame(ADDR, frame(120.0, 70.5), -60)
    assert [n.key for n in gw.notifier.sent] == ["target:2"]

    # ntfy http action buttons send a POST without a body.
    resp = await client.post(f"/api/devices/{DEV}/probes/2/snooze", headers=H)
    assert (await resp.json()) == {"ok": True, "changed": True}
    resp = await client.post(f"/api/devices/{DEV}/probes/2/ack", headers=H)
    assert (await resp.json())["changed"] is True

    state = await (await client.get("/api/state")).json()
    assert [p["name"] for p in state["devices"][0]["probes"][:2]] == ["Grill", "Brisket"]
    assert state["devices"][0]["probes"][0]["mode"] == "range" and state["devices"][0]["probes"][0]["range_status"] == "ok"
    assert state["devices"][0]["probes"][1]["target"] == 70 and state["devices"][0]["probes"][1]["acked"] is True

    resp = await client.post(f"/api/devices/{DEV}/probes/2", json={"mode": "off"}, headers=H)
    assert resp.status == 200
    assert dev(gw).alerts.probes[1].mode == "off"


@pytest.mark.parametrize("path, body", [
    (f"/api/devices/{DEV}/probes/9", {"mode": "target", "target": 50}),
    (f"/api/devices/{DEV}/probes/x", {"mode": "target", "target": 50}),
    (f"/api/devices/{DEV}/probes/1", {"mode": "target", "target": "hot"}),
    (f"/api/devices/{DEV}/probes/1", {"mode": "target", "target": 900}),
    (f"/api/devices/{DEV}/probes/1", {"mode": "target", "target": True}),
    (f"/api/devices/{DEV}/probes/1", {"mode": "target"}),
    (f"/api/devices/{DEV}/probes/1", {"mode": "range", "low": 150, "high": 100}),
    (f"/api/devices/{DEV}/probes/1", {"mode": "range"}),
    (f"/api/devices/{DEV}/probes/1", {"mode": "warm"}),
    (f"/api/devices/{DEV}/probes/1", {"mode": 3}),
    (f"/api/devices/{DEV}/probes/1", {"name": ""}),
    (f"/api/devices/{DEV}/probes/1", {"name": 5}),
    (f"/api/devices/{DEV}/probes/9/ack", None),
])
async def test_validation(client, path, body):
    resp = await client.post(path, json=body, headers=H) if body is not None else await client.post(path, headers=H)
    assert resp.status == 400
    assert "error" in await resp.json()


async def test_invalid_mode_does_not_half_apply_name(client):
    resp = await client.post(f"/api/devices/{DEV}/probes/1", json={"name": "Grill", "mode": "range", "low": 150, "high": 100},
                             headers=H)
    assert resp.status == 400
    assert dev(client.gw).names[0] == "Probe 1"


@pytest.mark.parametrize("raw", ['{"mode": "range", "low": NaN, "high": 150}',
                                 '{"mode": "range", "low": -Infinity}',
                                 '{"mode": "target", "target": 1e999}'])
async def test_non_finite_numbers_rejected(client, raw):
    # Review finding #6: these used to be stored and broke the page's JSON.
    resp = await client.post(f"/api/devices/{DEV}/probes/1", data=raw, headers={**H, "Content-Type": "application/json"})
    assert resp.status == 400
    assert dev(client.gw).alerts.probes[0].mode == "off"
    text = await (await client.get("/api/state")).text()
    assert "Infinity" not in text and "NaN" not in text


async def test_non_json_body(client):
    resp = await client.post(f"/api/devices/{DEV}/probes/1", data="nope", headers={**H, "Content-Type": "application/json"})
    assert resp.status == 400


async def test_cook_start_end_samples_csv(client):
    gw = client.gw
    assert (await (await client.post(f"/api/devices/{DEV}/cook/start", headers=H)).json())["changed"] is True
    assert (await (await client.post(f"/api/devices/{DEV}/cook/start", headers=H)).json())["changed"] is False
    cook = dev(gw).cook_id
    gw.on_frame(ADDR, frame(100.5, None, 20.0), -70)

    data = await (await client.get(f"/api/cooks/{cook}/samples")).json()
    assert data["samples"][0][1:] == [100.5, None, 20.0, None]
    since = data["samples"][0][0]
    assert (await (await client.get(f"/api/cooks/{cook}/samples?since={since}")).json())["samples"] == []
    assert (await client.get(f"/api/cooks/{cook}/samples?since=abc")).status == 400

    resp = await client.get(f"/api/cooks/{cook}/csv")
    text = await resp.text()
    assert resp.headers["Content-Disposition"].startswith(f'attachment; filename="Smoker-cook-{cook}-')
    lines = text.strip().splitlines()
    assert lines[0] == "time_utc,Probe 1 (C),Probe 2 (C),Probe 3 (C),Probe 4 (C),rssi_dbm"
    assert lines[1].endswith(",100.5,,20.0,,-70")

    assert (await (await client.post(f"/api/devices/{DEV}/cook/end", headers=H)).json())["changed"] is True
    cooks = (await (await client.get("/api/cooks")).json())["cooks"]
    assert cooks[0]["id"] == cook and cooks[0]["end_reason"] == "manual"
    assert (cooks[0]["device_id"], cooks[0]["device_name"]) == (DEV, "Smoker")
    assert "device" not in cooks[0]

    assert (await client.get("/api/cooks/999/samples")).status == 404
    assert (await client.get("/api/cooks/abc/csv")).status == 404


async def test_test_notification(client):
    assert (await client.post("/api/test-notification", headers=H)).status == 200
    assert client.gw.notifier.sent[-1].key == "test"
    assert (await client.post("/api/test-notification", headers=H)).status == 429
    client.gw.notifier.cfg.enabled = False
    assert (await client.post("/api/test-notification", headers=H)).status == 409


async def test_sse_stream(client):
    resp = await client.get("/api/events")
    assert resp.headers["Content-Type"].startswith("text/event-stream")
    line = await resp.content.readline()
    assert line == b"event: state\n"
    data = await resp.content.readline()
    assert data.startswith(b"data: {")
    resp.close()


@pytest.mark.parametrize("host, ok", [
    ("127.0.0.1:8080", True),
    ("192.168.1.20:8080", True),
    ("[fe80::1]:8080", True),
    ("100.101.102.103", True),
    ("localhost:8080", True),
    ("bbq-pi:8080", True),
    ("bbq-pi.local:8080", True),
    ("BBQ-PI.tail1234.ts.net:8080", True),
    ("grill.example.org", True),         # from allowed_hosts
    ("attacker.example.com:8080", False),
    ("bbq-pi.attacker.com", False),
    ("", False),
])
def test_host_ok(host, ok):
    from bbq.web import allowed_hosts, host_ok
    allowed = allowed_hosts("http://bbq-pi:8080", ["grill.example.org"], hostname="bbq-pi")
    assert host_ok(host, allowed) is ok


async def test_dns_rebinding_host_rejected(client):
    # Review finding #7.
    resp = await client.get("/api/state", headers={"Host": "evil.example.com"})
    assert resp.status == 421
    resp = await client.post(f"/api/devices/{DEV}/cook/start", headers={**H, "Host": "evil.example.com"})
    assert resp.status == 421
    assert not dev(client.gw).tracker.active


async def test_shutdown_with_open_sse_is_fast(make_gateway, unused_tcp_port):
    # Review finding #5: an open browser tab made shutdown take ~120 s.
    import asyncio
    import time
    import aiohttp
    from aiohttp import web as aioweb

    runner = aioweb.AppRunner(make_app(make_gateway()), shutdown_timeout=5)
    await runner.setup()
    site = aioweb.TCPSite(runner, "127.0.0.1", unused_tcp_port)
    await site.start()
    session = aiohttp.ClientSession()
    resp = await session.get(f"http://127.0.0.1:{unused_tcp_port}/api/events")
    assert await resp.content.readline() == b"event: state\n"
    started = time.monotonic()
    await runner.cleanup()
    took = time.monotonic() - started
    resp.close()
    await session.close()
    assert took < 3, f"shutdown took {took:.1f}s"


async def test_unknown_thermometer_is_404(client):
    for path in ("/api/devices/nope/cook/start", "/api/devices/nope/probes/1/ack",
                 "/api/devices/nope/probes/1"):
        resp = await client.post(path, json={"mode": "off"}, headers=H)
        assert resp.status == 404, path
        assert (await resp.json())["error"] == "no such thermometer"


async def test_old_single_thermometer_routes_are_gone(client):
    assert (await client.post("/api/cook/start", headers=H)).status == 404
    assert (await client.post("/api/probes/1/ack", headers=H)).status == 404


async def test_apply_preset_to_unknown_thermometer_is_404(client):
    resp = await client.post("/api/devices/nope/probes/1/preset", json={}, headers=H)
    assert resp.status == 404


async def test_csv_filename_with_accented_thermometer_name(aiohttp_client, make_gateway):
    # Raw UTF-8 in the header reaches browsers as mojibake ("d-Ã©tÃ©").
    gw = make_gateway(devices=(("Barbecue d'été 🔥", ADDR),))
    client = await aiohttp_client(make_app(gw))
    gw.on_frame(ADDR, frame(100.0), -70)
    cook = dev(gw).cook_id
    resp = await client.get(f"/api/cooks/{cook}/csv")
    assert resp.status == 200
    raw = resp.raw_headers
    value = next(v for k, v in raw if k.lower() == b"content-disposition")
    value.decode("ascii")  # header must be pure ASCII
    text = value.decode()
    assert f'filename="Barbecue-d-t-cook-{cook}-' in text
    assert f"filename*=UTF-8''Barbecue-d-%C3%A9t%C3%A9-cook-{cook}-" in text


# --- settings, drop config, history endpoints ----------------------------------------

async def test_settings_endpoints(client):
    data = await (await client.get("/api/settings")).json()
    assert data["values"]["heads_up_minutes"] == 15.0 and data["changed"] == []
    resp = await client.post("/api/settings", json={"heads_up_minutes": 10, "drop_c": 6}, headers=H)
    assert resp.status == 200 and (await resp.json())["values"]["heads_up_minutes"] == 10.0
    state = await (await client.get("/api/state")).json()
    assert state["rules"]["heads_up_minutes"] == 10.0 and state["rules"]["drop_c"] == 6.0
    resp = await client.post("/api/settings", json={"heads_up_minutes": 999}, headers=H)
    assert resp.status == 400 and "heads_up_minutes" in (await resp.json())["error"]
    assert (await client.post("/api/settings", json={"drop_c": 6}, headers={})).status == 403
    resp = await client.post("/api/settings", json={"heads_up_minutes": None}, headers=H)
    assert (await resp.json())["values"]["heads_up_minutes"] == 15.0


async def test_units_setting(client):
    data = await (await client.get("/api/settings")).json()
    assert data["choices"]["units"]["value"] == "C" and "units" not in data["values"]
    resp = await client.post("/api/settings", json={"units": "F"}, headers=H)
    assert resp.status == 200 and (await resp.json())["choices"]["units"]["value"] == "F"
    assert (await (await client.get("/api/state")).json())["units"] == "F"
    resp = await client.post("/api/settings", json={"units": "K"}, headers=H)
    assert resp.status == 400 and "units" in (await resp.json())["error"]


async def test_probe_drop_settings(client):
    base = f"/api/devices/{DEV}/probes/1"
    resp = await client.post(base, json={"mode": "range", "low": 100, "high": 150,
                                         "drop": {"c": 12, "minutes": 5}}, headers=H)
    assert resp.status == 200
    p = (await (await client.get("/api/state")).json())["devices"][0]["probes"][0]
    assert p["drop"] == {"enabled": True, "c": 12.0, "minutes": 5.0, "custom": True, "alerted": False}
    resp = await client.post(base, json={"drop": {"enabled": False}}, headers=H)
    assert resp.status == 200
    p = (await (await client.get("/api/state")).json())["devices"][0]["probes"][0]
    assert p["drop"]["enabled"] is False and p["drop"]["c"] == 12.0  # only the field sent changes
    resp = await client.post(base, json={"drop": {"enabled": None, "c": None, "minutes": None}}, headers=H)
    p = (await (await client.get("/api/state")).json())["devices"][0]["probes"][0]
    assert p["drop"] == {"enabled": True, "c": 5.0, "minutes": 10.0, "custom": False, "alerted": False}
    for bad in ({"drop": {"c": 0.2}}, {"drop": {"enabled": "yes"}}, {"drop": 5}, {"drop": {"colour": 1}},
                {"drop": {"minutes": 1e999}}):
        resp = await client.post(base, json=bad, headers=H)
        assert resp.status == 400, bad


async def test_history_name_notes_stats_delete(client):
    gw = client.gw
    d = dev(gw)
    d.set_name(1, "Grill")
    gw.on_frame(ADDR, frame(110.0, 55.0), -70)
    cook = d.cook_id
    resp = await client.post(f"/api/cooks/{cook}", json={"name": "  Brisket 5 kg ", "notes": "oak"}, headers=H)
    body = await resp.json()
    assert resp.status == 200 and body["cook"]["name"] == "Brisket 5 kg" and body["cook"]["notes"] == "oak"
    detail = await (await client.get(f"/api/cooks/{cook}")).json()
    assert detail["probe_names"][0] == "Grill" and detail["device_name"] == "Smoker"
    assert detail["stats"]["probes"][0]["max"] == 110.0 and detail["events"] == []
    listed = (await (await client.get("/api/cooks")).json())["cooks"][0]
    assert listed["name"] == "Brisket 5 kg" and "stats" in listed and listed["device_id"] == DEV

    for bad in ({"name": 5}, {"name": "x" * 61}, {"notes": "y" * 2001}, {}):
        assert (await client.post(f"/api/cooks/{cook}", json=bad, headers=H)).status == 400, bad
    resp = await client.post(f"/api/cooks/{cook}", json={"name": None}, headers=H)
    assert (await resp.json())["cook"]["name"] is None

    resp = await client.delete(f"/api/cooks/{cook}", headers=H)
    assert resp.status == 409 and "end the cook" in (await resp.json())["error"]
    d.end_cook("manual")
    assert (await client.delete(f"/api/cooks/{cook}", headers={})).status == 403
    assert (await client.delete(f"/api/cooks/{cook}", headers=H)).status == 200
    assert (await client.get(f"/api/cooks/{cook}")).status == 404
    assert (await client.delete(f"/api/cooks/{cook}", headers=H)).status == 404


async def test_csv_uses_the_probe_names_of_that_cook(client):
    gw = client.gw
    d = dev(gw)
    d.set_name(2, "Brisket")
    gw.on_frame(ADDR, frame(110.0, 55.0), -70)
    cook = d.cook_id
    d.end_cook("manual")
    d.set_name(2, "Chicken")  # renamed for a later cook
    text = await (await client.get(f"/api/cooks/{cook}/csv")).text()
    assert text.splitlines()[0] == "time_utc,Probe 1 (C),Brisket (C),Probe 3 (C),Probe 4 (C),rssi_dbm"


async def test_page_files_are_revalidated(client):
    # So a phone picks up new page scripts after an update.
    resp = await client.get("/static/app.js")
    assert resp.status == 200 and resp.headers["Cache-Control"] == "no-cache"
    etag_or_date = resp.headers.get("ETag") or resp.headers.get("Last-Modified")
    assert etag_or_date
    assert (await client.get("/")).headers["Cache-Control"] == "no-cache"
