"""The cook switch, ready-at estimate, resume, and the full history archive."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from pytest_homeassistant.common import async_fire_time_changed

from custom_components.bbq_thermometer import DATA

from .conftest import ADDRESS, inject

COOK = "switch.smoker_cook"
READY1 = "sensor.smoker_probe_1_ready_at"
TOGO1 = "sensor.smoker_probe_1_time_to_go"
STARTED = "sensor.smoker_cook_started"
RESUME = "button.smoker_resume_last_cook"
THERMO_EVENT = "event.smoker_thermometer_alert"


async def tick(hass: HomeAssistant, freezer, seconds: float = 1.0) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def switch(hass, service):
    await hass.services.async_call("switch", service, {ATTR_ENTITY_ID: COOK}, blocking=True)


async def archive(hass, fn):
    return await hass.data[DATA].archive.async_run(fn)


async def test_cook_switch_and_auto_start(hass: HomeAssistant, setup, freezer) -> None:
    await tick(hass, freezer)
    assert hass.states.get(COOK).state == STATE_OFF
    assert hass.states.get(STARTED).state == STATE_UNKNOWN
    inject(hass, (25.0, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(COOK).state == STATE_ON
    assert hass.states.get(STARTED).state != STATE_UNKNOWN

    await switch(hass, "turn_off")
    assert hass.states.get(COOK).state == STATE_OFF
    assert hass.states.get(COOK).attributes["auto_start_blocked"] is True
    assert hass.states.get(THERMO_EVENT).attributes["event_type"] == "cook_ended"
    # Still on: no new cook until the thermometer has been off for a while.
    inject(hass, (25.0, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(COOK).state == STATE_OFF

    await switch(hass, "turn_on")
    assert hass.states.get(COOK).state == STATE_ON
    assert hass.states.get(THERMO_EVENT).attributes["event_type"] == "cook_started"


async def test_ready_at_estimate(hass: HomeAssistant, setup, freezer) -> None:
    await hass.services.async_call("number", "set_value",
                                   {ATTR_ENTITY_ID: "number.smoker_probe_1_target", "value": 70}, blocking=True)
    await hass.services.async_call("select", "select_option",
                                   {ATTR_ENTITY_ID: "select.smoker_probe_1_mode", "option": "target"}, blocking=True)
    # Rising 0.5 °C a minute from 40 °C, sampled every 5 s for 10 minutes.
    for i in range(121):
        inject(hass, (40.0 + i * 5 / 60 * 0.5, None, None, None))
        await tick(hass, freezer, 5)
    togo = hass.states.get(TOGO1)
    assert togo.state not in (STATE_UNKNOWN, STATE_UNAVAILABLE)
    # 45 °C now, 25 °C to go at 0.5 °C/min: about 50 minutes.
    assert 45 <= int(togo.state) <= 55
    ready = dt_util.parse_datetime(hass.states.get(READY1).state)
    minutes = (ready - dt_util.utcnow()).total_seconds() / 60
    assert 44 <= minutes <= 56


async def test_resume_last_cook(hass: HomeAssistant, setup, freezer) -> None:
    inject(hass, (25.0, None, None, None))
    await tick(hass, freezer)
    first = setup.runtime_data.device.cook_id
    assert hass.states.get(RESUME).state == STATE_UNAVAILABLE  # nothing to go back to yet
    await switch(hass, "turn_off")
    await tick(hass, freezer)
    assert hass.states.get(RESUME).state != STATE_UNAVAILABLE
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: RESUME}, blocking=True)
    assert hass.states.get(COOK).state == STATE_ON
    assert setup.runtime_data.device.cook_id == first


async def test_history_archive(hass: HomeAssistant, setup, freezer) -> None:
    for i in range(30):
        inject(hass, (50.0 + i, None, 100.0, None))
        await tick(hass, freezer, 5)
    cook_id = setup.runtime_data.device.cook_id
    await switch(hass, "turn_off")
    await hass.async_block_till_done()

    cooks = await archive(hass, lambda s: s.list_cooks())
    assert [c["id"] for c in cooks] == [cook_id]
    assert cooks[0]["device"] == ADDRESS and cooks[0]["end_reason"] == "manual"
    samples = await archive(hass, lambda s: s.samples(cook_id))
    assert len(samples) == 30  # one per 5 s slot, like the Pi
    assert samples[-1][1] == (79.0, None, 100.0, None)
    stats = await archive(hass, lambda s: s.cook_stats(cook_id, 0))
    assert stats["probes"][0]["max"] == 79.0


async def test_archive_keeps_ids_and_survives_restart(hass: HomeAssistant, setup, freezer, hass_storage) -> None:
    inject(hass, (50.0, None, None, None))
    await tick(hass, freezer)
    await switch(hass, "turn_off")
    await tick(hass, freezer)
    first = (await archive(hass, lambda s: s.list_cooks()))[0]["id"]

    # The JSON document is lost (e.g. deleted): ids must not restart under the archive's.
    domain = hass.data[DATA]
    assert await hass.config_entries.async_unload(setup.entry_id)
    await domain.archive.async_close()
    hass.data.pop(DATA)
    hass_storage.clear()
    assert await hass.config_entries.async_setup(setup.entry_id)
    await hass.async_block_till_done()
    await switch(hass, "turn_on")
    second = setup.runtime_data.device.cook_id
    assert second > first
    ids = [c["id"] for c in await archive(hass, lambda s: s.list_cooks())]
    assert sorted(ids) == [first, second]


async def test_removing_thermometer_keeps_its_history(hass: HomeAssistant, setup, freezer) -> None:
    """As on the Pi: the cooks stay in the History tab, a running one is ended."""
    inject(hass, (50.0, None, None, None))
    await tick(hass, freezer)
    archive_ref = hass.data[DATA].archive
    assert await hass.config_entries.async_remove(setup.entry_id)
    await hass.async_block_till_done()
    cooks = await archive_ref.async_run(lambda s: s.list_cooks())
    assert len(cooks) == 1
    assert cooks[0]["end_reason"] == "removed" and cooks[0]["ended_at"] is not None
