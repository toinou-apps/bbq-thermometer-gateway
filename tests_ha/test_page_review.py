"""Review of the page API (commit 064ec33): behaviours that differ from the Pi or from Home Assistant's rules."""

from __future__ import annotations

from http import HTTPStatus

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from pytest_homeassistant.common import MockConfigEntry

from custom_components.bbq_thermometer.const import DOMAIN

from .conftest import ADDRESS, ADDRESS_2

API = "/api/bbq_thermometer"
DEV = "aabbccddee01"


async def test_regression_huge_cook_id_is_500(hass: HomeAssistant, setup, hass_client) -> None:
    """A cook id SQLite can't hold raises OverflowError on the archive thread: a 500, not the JSON 404."""
    client = await hass_client()
    for bad in ("99999999999999999999", "5_0", "-1", "0"):
        r = await client.get(f"{API}/cooks/{bad}")
        assert r.status == HTTPStatus.NOT_FOUND, (bad, r.status)
        assert (await r.json()) == {"error": "not found"}


async def test_regression_non_admin_can_change_configuration(hass: HomeAssistant, setup, hass_client,
                                                      hass_read_only_access_token) -> None:
    """A non-admin user can rename the config entry/device and change the options-flow settings,
    which Home Assistant only lets admins do (the options flow and device registry are admin-only)."""
    client = await hass_client(hass_read_only_access_token)
    r = await client.post(f"{API}/devices/{DEV}", json={"name": "Hijacked"})
    # 403 with the page's error, not 401: a 401 would count as a failed login (and could ban the IP).
    assert r.status == HTTPStatus.FORBIDDEN, (r.status, setup.title)
    assert "administrator" in (await r.json())["error"] and setup.title == "Smoker"
    for method, path, body in (("post", "settings", {"snooze_minutes": 9}), ("post", "presets", {"name": "X"}),
                               ("delete", "cooks/1", None), ("post", "presets/abc/duplicate", {})):
        r = await getattr(client, method)(f"{API}/{path}", json=body)
        assert r.status == HTTPStatus.FORBIDDEN, (path, r.status)
    # Running a cook stays open to every user, as the entities are.
    assert (await client.get(f"{API}/state")).status == HTTPStatus.OK
    r = await client.post(f"{API}/devices/{DEV}/probes/1", json={"mode": "target", "target": 70})
    assert r.status == HTTPStatus.OK


async def test_regression_rename_hidden_by_name_by_user(hass: HomeAssistant, setup, hass_client) -> None:
    """Renamed in Home Assistant's UI first (name_by_user), a rename from the page never shows in HA."""
    registry = dr.async_get(hass)
    device = registry.async_get_device_by_identifier((DOMAIN, ADDRESS), setup.entry_id)
    registry.async_update_device(device.id, name_by_user="Old name")
    client = await hass_client()
    assert (await client.post(f"{API}/devices/{DEV}", json={"name": "New name"})).status == HTTPStatus.OK
    device = registry.async_get(device.id)
    assert (device.name_by_user or device.name) == "New name", (device.name_by_user, device.name)


async def test_regression_duplicate_name_message_differs_from_pi(hass: HomeAssistant, setup, hass_client) -> None:
    """The Pi says: a thermometer called "X" already exists."""
    other = MockConfigEntry(domain=DOMAIN, title="Grill", unique_id=ADDRESS_2, data={"address": ADDRESS_2})
    other.add_to_hass(hass)
    assert await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()
    client = await hass_client()
    r = await client.post(f"{API}/devices/{DEV}", json={"name": "grill"})
    assert r.status == HTTPStatus.BAD_REQUEST
    assert (await r.json())["error"] == 'a thermometer called "Grill" already exists'


async def test_regression_page_scripts_not_revalidated(hass: HomeAssistant, setup, hass_client_no_auth) -> None:
    """Every script and the stylesheet carry the integration's version, so an update through HACS
    makes the browser fetch them all again (the Pi sends no-cache instead)."""
    from homeassistant.loader import async_get_integration

    version = (await async_get_integration(hass, DOMAIN)).version
    client = await hass_client_no_auth()
    html = await (await client.get("/bbq_thermometer/page/")).text()
    for name in ("style.css", "app.js", "chart.js", "ui.js", "pages.js"):
        assert f"/bbq_thermometer/static/{name}?v=6-{version}\"" in html, name
    assert f"/bbq_thermometer/frontend/ha-host.js?v={version}\"" in html
    # Only the URLs change: the rest of the page is the Pi's, untouched (a stylesheet link broke once).
    assert f'<link rel="stylesheet" href="/bbq_thermometer/static/style.css?v=6-{version}">' in html
    assert html.count(f"-{version}") == 5
