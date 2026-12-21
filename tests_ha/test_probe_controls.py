"""Probe mode / target / range from Home Assistant, the alert entities, buttons and services."""

from __future__ import annotations

from datetime import timedelta

import pytest

from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from pytest_homeassistant.common import async_capture_events, async_fire_time_changed

from custom_components.bbq_thermometer.const import DOMAIN, EVENT_ALERT

from .conftest import ADDRESS, inject

MODE1 = "select.smoker_probe_1_mode"
TARGET1 = "number.smoker_probe_1_target"
LOW2 = "number.smoker_probe_2_range_minimum"
HIGH2 = "number.smoker_probe_2_range_maximum"
MODE2 = "select.smoker_probe_2_mode"
REACHED1 = "binary_sensor.smoker_probe_1_target_reached"
OUT2 = "binary_sensor.smoker_probe_2_out_of_range"
EVENT1 = "event.smoker_probe_1_alert"
EVENT2 = "event.smoker_probe_2_alert"
THERMO_EVENT = "event.smoker_thermometer_alert"
ACK1 = "button.smoker_probe_1_acknowledge"


async def tick(hass: HomeAssistant, freezer, seconds: float = 1.0) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def set_number(hass, entity_id, value):
    await hass.services.async_call("number", "set_value", {ATTR_ENTITY_ID: entity_id, "value": value},
                                   blocking=True)


async def select(hass, entity_id, option):
    await hass.services.async_call("select", "select_option", {ATTR_ENTITY_ID: entity_id, "option": option},
                                   blocking=True)


async def test_target_alert_flow(hass: HomeAssistant, setup, freezer) -> None:
    alerts = async_capture_events(hass, EVENT_ALERT)
    assert hass.states.get(MODE1).state == "off"
    await set_number(hass, TARGET1, 70)
    assert hass.states.get(MODE1).state == "off"  # remembered, not applied yet
    assert hass.states.get(TARGET1).state == "70.0"
    await select(hass, MODE1, "target")
    assert hass.states.get(MODE1).state == "target"

    inject(hass, (60.0, None, None, None))  # first reading with a probe: the cook starts
    await tick(hass, freezer)
    assert hass.states.get(THERMO_EVENT).attributes["event_type"] == "cook_started"
    assert hass.states.get(REACHED1).state == STATE_OFF

    inject(hass, (70.5, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(REACHED1).state == STATE_ON
    event = hass.states.get(EVENT1)
    assert event.attributes["event_type"] == "target_reached"
    assert event.attributes["temperature"] == 70.5
    reached = [e for e in alerts if e.data["type"] == "target_reached"]
    assert len(reached) == 1
    assert reached[0].data["probe"] == 1 and reached[0].data["thermometer"] == "Smoker"

    # Reminders repeat until acknowledged (repeat_minutes = 2).
    for _ in range(5):
        inject(hass, (71.0, None, None, None))
        await tick(hass, freezer, 30)
    assert hass.states.get(EVENT1).attributes["event_type"] == "target_reminder"
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: ACK1}, blocking=True)
    assert hass.states.get(REACHED1).attributes["acknowledged"] is True
    before = len([e for e in alerts if e.data["type"] == "target_reminder"])
    for _ in range(10):
        inject(hass, (71.0, None, None, None))
        await tick(hass, freezer, 30)
    assert len([e for e in alerts if e.data["type"] == "target_reminder"]) == before


async def test_mode_needs_its_values(hass: HomeAssistant, setup) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await select(hass, MODE1, "target")
    assert err.value.translation_key == "target_missing"
    with pytest.raises(ServiceValidationError) as err:
        await select(hass, MODE2, "range")
    assert err.value.translation_key == "range_missing"
    assert hass.states.get(MODE1).state == "off"


async def test_range_order_enforced(hass: HomeAssistant, setup) -> None:
    await set_number(hass, LOW2, 150)
    with pytest.raises(ServiceValidationError) as err:
        await set_number(hass, HIGH2, 100)
    assert err.value.translation_key == "range_order"
    assert hass.states.get(HIGH2).state == "unknown"


async def test_range_alert_flow(hass: HomeAssistant, setup, freezer) -> None:
    await set_number(hass, LOW2, 100)
    await set_number(hass, HIGH2, 150)
    await select(hass, MODE2, "range")
    inject(hass, (None, 120.0, None, None))  # in range: arms the "too low" side
    await tick(hass, freezer)
    for _ in range(15):  # above the maximum for 150 s > 120 s grace
        inject(hass, (None, 160.0, None, None))
        await tick(hass, freezer, 10)
    assert hass.states.get(OUT2).state == STATE_ON
    assert hass.states.get(OUT2).attributes["side"] == "high"
    assert hass.states.get(EVENT2).attributes["event_type"] == "out_of_range"
    inject(hass, (None, 130.0, None, None))
    await tick(hass, freezer)
    assert hass.states.get(OUT2).state == STATE_OFF
    assert hass.states.get(EVENT2).attributes["event_type"] == "back_in_range"


async def test_set_probe_service_and_reload(hass: HomeAssistant, setup) -> None:
    device = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), setup.entry_id)
    await hass.services.async_call(DOMAIN, "set_probe", {
        "device_id": device.id, "probe": 2, "mode": "range", "high": 140}, blocking=True)
    assert hass.states.get(MODE2).state == "range"
    assert hass.states.get(HIGH2).state == "140.0"
    assert setup.runtime_data.device.alerts.probes[1].low is None

    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "set_probe", {
            "device_id": device.id, "probe": 1, "mode": "target"}, blocking=True)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "acknowledge", {"device_id": "nope", "probe": 1}, blocking=True)

    await set_number(hass, TARGET1, 63)
    assert await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(MODE2).state == "range"
    assert hass.states.get(HIGH2).state == "140.0"
    assert hass.states.get(TARGET1).state == "63.0"  # remembered even though mode is off
    assert hass.states.get(MODE1).state == "off"


async def test_fahrenheit_numbers(hass: HomeAssistant, entry) -> None:
    from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM  # noqa: PLC0415
    hass.config.units = US_CUSTOMARY_SYSTEM
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await set_number(hass, TARGET1, 165)  # °F
    assert entry.runtime_data.probe_settings.value(1, "target") == pytest.approx(73.89, abs=0.01)
    assert hass.states.get(TARGET1).attributes["unit_of_measurement"] == "°F"
