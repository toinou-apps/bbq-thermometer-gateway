"""The Pi's page in Home Assistant: its API (same JSON as the Pi), live state, files and panel."""

from __future__ import annotations

from datetime import timedelta
from http import HTTPStatus

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from pytest_homeassistant.common import async_fire_time_changed

from custom_components.bbq_thermometer import DATA

from .conftest import ADDRESS, inject

API = "/api/bbq_thermometer"
DEV = "aabbccddee01"


async def tick(hass: HomeAssistant, freezer, seconds: float = 1.0) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def test_api_needs_login(hass: HomeAssistant, setup, hass_client_no_auth) -> None:
    client = await hass_client_no_auth()
    assert (await client.get(f"{API}/state")).status == HTTPStatus.UNAUTHORIZED
    # The page itself holds no data and loads without the header (an iframe can't send it).
    page = await client.get("/bbq_thermometer/page/")
    assert page.status == HTTPStatus.OK
    html = await page.text()
    assert '/bbq_thermometer/frontend/ha-host.js' in html
    assert '"/static/' not in html and '/bbq_thermometer/static/app.js' in html
    assert (await client.get("/bbq_thermometer/static/ui.js")).status == HTTPStatus.OK
    assert (await client.get("/bbq_thermometer/frontend/panel.js")).status == HTTPStatus.OK


async def test_state_like_the_pi(hass: HomeAssistant, setup, freezer, hass_client) -> None:
    inject(hass, (60.0, None, None, None))
    await tick(hass, freezer)
    client = await hass_client()
    state = await (await client.get(f"{API}/state")).json()
    assert state["source"] == "home_assistant"
    assert {"now", "version", "units", "radio", "devices", "presets", "rules", "notify"} <= set(state)
    device = state["devices"][0]
    assert device["id"] == DEV and device["address"] == ADDRESS and device["removable"] is False
    assert device["probes"][0]["value"] == 60.0
    assert device["cook"]["active"] is True
    assert [p["name"] for p in state["presets"]] == ["Chicken", "Meat", "BBQ smoke"]
    assert "Settings" in state["notify"]["help"] and state["notify"]["phones"] == []


async def test_probe_and_cook_actions(hass: HomeAssistant, setup, freezer, hass_client) -> None:
    client = await hass_client()
    r = await client.post(f"{API}/devices/{DEV}/probes/1", json={"name": "Brisket", "mode": "target",
                                                                 "target": 90, "low": None, "high": None})
    assert r.status == HTTPStatus.OK, await r.text()
    assert hass.states.get("select.smoker_probe_1_mode").state == "target"
    assert float(hass.states.get("number.smoker_probe_1_target").state) == 90.0
    assert setup.runtime_data.device.names[0] == "Brisket"
    # The Pi's own error text.
    r = await client.post(f"{API}/devices/{DEV}/probes/1", json={"mode": "range", "low": 150, "high": 100})
    assert r.status == HTTPStatus.BAD_REQUEST and "error" in await r.json()

    inject(hass, (95.0, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get("binary_sensor.smoker_probe_1_target_reached").state == "on"
    r = await client.post(f"{API}/devices/{DEV}/probes/1/ack", json={})
    assert (await r.json()) == {"ok": True, "changed": True}
    assert hass.states.get("binary_sensor.smoker_probe_1_target_reached").attributes["acknowledged"] is True

    r = await client.post(f"{API}/devices/{DEV}/cook/end", json={})
    assert (await r.json())["changed"] is True
    assert hass.states.get("switch.smoker_cook").state == "off"
    r = await client.post(f"{API}/devices/nosuch/cook/end", json={})
    assert r.status == HTTPStatus.NOT_FOUND


async def test_history_csv_rename_and_delete(hass: HomeAssistant, setup, freezer, hass_client) -> None:
    for i in range(5):
        inject(hass, (50.0 + i, None, None, None))
        await tick(hass, freezer, 5)
    client = await hass_client()
    cook_id = setup.runtime_data.device.cook_id
    cooks = (await (await client.get(f"{API}/cooks")).json())["cooks"]
    assert [c["id"] for c in cooks] == [cook_id]
    assert cooks[0]["device_name"] == "Smoker" and cooks[0]["stats"]["probes"][0]["max"] == 54.0
    samples = (await (await client.get(f"{API}/cooks/{cook_id}/samples")).json())["samples"]
    assert len(samples) == 5 and samples[-1][1] == 54.0
    csv = await client.get(f"{API}/cooks/{cook_id}/csv")
    assert csv.status == HTTPStatus.OK and "attachment" in csv.headers["Content-Disposition"]
    assert (await csv.text()).splitlines()[0].startswith("time_utc,")

    r = await client.post(f"{API}/cooks/{cook_id}", json={"name": "Sunday ribs", "notes": "hickory"})
    assert (await r.json())["cook"]["name"] == "Sunday ribs"
    # A running cook can't be deleted (409, as on the Pi); an ended one can.
    assert (await client.delete(f"{API}/cooks/{cook_id}")).status == HTTPStatus.CONFLICT
    await client.post(f"{API}/devices/{DEV}/cook/end", json={})
    await hass.async_block_till_done()
    assert (await client.delete(f"{API}/cooks/{cook_id}")).status == HTTPStatus.OK
    assert (await (await client.get(f"{API}/cooks")).json())["cooks"] == []
    assert (await client.get(f"{API}/cooks/{cook_id}")).status == HTTPStatus.NOT_FOUND


async def test_settings_and_presets(hass: HomeAssistant, setup, hass_client) -> None:
    client = await hass_client()
    settings = await (await client.get(f"{API}/settings")).json()
    assert settings["values"]["snooze_minutes"] == 5.0
    r = await client.post(f"{API}/settings", json={"snooze_minutes": 12})
    assert (await r.json())["values"]["snooze_minutes"] == 12
    assert hass.data[DATA].cfg.alerts.snooze_minutes == 12
    assert (await client.post(f"{API}/settings", json={"units": "F"})).status == HTTPStatus.BAD_REQUEST

    r = await client.post(f"{API}/presets", json={"name": "Pork", "mode": "target", "target": 63})
    pork = (await r.json())["preset"]
    await hass.async_block_till_done()
    r = await client.post(f"{API}/devices/{DEV}/probes/2/preset", json={"preset_id": pork["id"]})
    assert r.status == HTTPStatus.OK
    assert hass.states.get("select.smoker_probe_2_preset").state == "Pork"
    assert (await client.delete(f"{API}/presets/{pork['id']}")).status == HTTPStatus.OK
    assert (await client.delete(f"{API}/presets/{pork['id']}")).status == HTTPStatus.NOT_FOUND


async def test_rename_thermometer(hass: HomeAssistant, setup, hass_client) -> None:
    client = await hass_client()
    r = await client.post(f"{API}/devices/{DEV}", json={"name": "Big Green Egg"})
    assert r.status == HTTPStatus.OK
    assert setup.title == "Big Green Egg"
    assert setup.runtime_data.device.name == "Big Green Egg"
    from homeassistant.helpers import device_registry as dr
    from custom_components.bbq_thermometer.const import DOMAIN
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), setup.entry_id)
    assert device is not None and device.name == "Big Green Egg"
    # Unique names, as on the Pi.
    r = await client.post(f"{API}/devices/{DEV}", json={"name": "  "})
    assert r.status == HTTPStatus.BAD_REQUEST


async def test_panel_fills_the_window(hass: HomeAssistant, setup) -> None:
    """Regression: a height of 100% left the page 150px high in a real Home Assistant."""
    from custom_components.bbq_thermometer.panel import FRONTEND_DIR

    js = (FRONTEND_DIR / "panel.js").read_text()
    assert "100dvh" in js and "height:100%" not in js


async def test_pi_only_actions_say_where_to_go(hass: HomeAssistant, setup, hass_client) -> None:
    client = await hass_client()
    for path in ("devices", "test-notification", "update/install"):
        r = await client.post(f"{API}/{path}", json={})
        assert r.status == HTTPStatus.CONFLICT and (await r.json())["error"]
    assert (await client.delete(f"{API}/devices/{DEV}")).status == HTTPStatus.CONFLICT


async def test_live_state_over_websocket(hass: HomeAssistant, setup, freezer, hass_ws_client) -> None:
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "bbq_thermometer/subscribe"})
    assert (await ws.receive_json())["success"] is True
    first = await ws.receive_json()
    assert first["event"]["devices"][0]["id"] == DEV
    inject(hass, (70.0, None, None, None))
    await tick(hass, freezer)
    later = await ws.receive_json()
    assert later["event"]["devices"][0]["probes"][0]["value"] == 70.0


async def test_rename_in_home_assistant_reaches_the_page(hass: HomeAssistant, setup, hass_client) -> None:
    """Renaming the entry in Home Assistant renames the thermometer on the page at once, no reload."""
    hass.config_entries.async_update_entry(setup, title="Kamado")
    await hass.async_block_till_done()
    client = await hass_client()
    state = await (await client.get(f"{API}/state")).json()
    assert state["devices"][0]["name"] == "Kamado"
