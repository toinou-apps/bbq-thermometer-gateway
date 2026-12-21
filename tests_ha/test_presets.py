"""Presets: a select per probe and the apply_preset service (the Pi's defaults are there from the start)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from pytest_homeassistant.common import async_fire_time_changed

from custom_components.bbq_thermometer import DATA
from custom_components.bbq_thermometer.const import DOMAIN

from .conftest import ADDRESS, inject

PRESET1 = "select.smoker_probe_1_preset"
MODE1 = "select.smoker_probe_1_mode"
TARGET1 = "number.smoker_probe_1_target"
LOW1, HIGH1 = "number.smoker_probe_1_range_minimum", "number.smoker_probe_1_range_maximum"


def _device_id(hass: HomeAssistant, entry) -> str:
    return dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id).id


async def tick(hass: HomeAssistant, freezer) -> None:
    freezer.tick(timedelta(seconds=1))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def pick(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call("select", "select_option", {ATTR_ENTITY_ID: PRESET1, "option": option},
                                   blocking=True)


async def test_default_presets_and_applying_one(hass: HomeAssistant, setup) -> None:
    state = hass.states.get(PRESET1)
    assert state.attributes["options"] == ["Chicken", "Meat", "BBQ smoke"]
    assert state.state == "unknown"
    await pick(hass, "Chicken")
    assert hass.states.get(PRESET1).state == "Chicken"
    assert hass.states.get(MODE1).state == "target"
    assert float(hass.states.get(TARGET1).state) == 75.0
    assert setup.runtime_data.device.names[0] == "Chicken"  # renamed, as on the Pi

    await pick(hass, "BBQ smoke")
    assert hass.states.get(MODE1).state == "range"
    assert (float(hass.states.get(LOW1).state), float(hass.states.get(HIGH1).state)) == (100.0, 150.0)
    assert float(hass.states.get(TARGET1).state) == 75.0  # remembered for target mode


async def test_changing_a_value_by_hand_leaves_the_preset(hass: HomeAssistant, setup) -> None:
    await pick(hass, "Chicken")
    # The same value again changes nothing (as on the Pi page)...
    await hass.services.async_call("number", "set_value", {ATTR_ENTITY_ID: TARGET1, "value": 75}, blocking=True)
    assert hass.states.get(PRESET1).state == "Chicken"
    # ...another one is no longer the preset.
    await hass.services.async_call("number", "set_value", {ATTR_ENTITY_ID: TARGET1, "value": 80}, blocking=True)
    assert hass.states.get(PRESET1).state == "unknown"


async def test_preset_keeps_a_reached_alert_rules(hass: HomeAssistant, setup, freezer) -> None:
    await pick(hass, "Meat")
    inject(hass, (72.0, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get("binary_sensor.smoker_probe_1_target_reached").state == "on"


async def test_apply_preset_service(hass: HomeAssistant, setup) -> None:
    await hass.services.async_call(DOMAIN, "apply_preset", {
        "device_id": _device_id(hass, setup), "probe": 1, "preset": "meat", "rename": False}, blocking=True)
    assert hass.states.get(PRESET1).state == "Meat"
    assert setup.runtime_data.device.names[0] != "Meat"
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "apply_preset", {
            "device_id": _device_id(hass, setup), "probe": 1, "preset": "Pizza"}, blocking=True)


async def test_presets_edited_elsewhere_show_up(hass: HomeAssistant, setup, freezer) -> None:
    presets = hass.data[DATA].presets
    presets.create("Pork", "target", 63.0)
    await tick(hass, freezer)
    assert "Pork" in hass.states.get(PRESET1).attributes["options"]
    await pick(hass, "Pork")
    pork = next(p for p in presets.list() if p["name"] == "Pork")
    presets.delete(pork["id"])
    await tick(hass, freezer)
    state = hass.states.get(PRESET1)
    assert "Pork" not in state.attributes["options"] and state.state == "unknown"
    # The probe keeps the values it was given.
    assert float(hass.states.get(TARGET1).state) == 63.0


async def test_presets_kept_across_reload(hass: HomeAssistant, setup) -> None:
    hass.data[DATA].presets.create("Fish", "target", 60.0)
    await pick(hass, "Chicken")
    assert await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()
    assert "Fish" in hass.states.get(PRESET1).attributes["options"]
    assert hass.states.get(PRESET1).state == "Chicken"
