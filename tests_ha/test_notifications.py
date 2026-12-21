"""Ready-made phone notifications and the options flow (phones, alert timings)."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from pytest_homeassistant.common import async_fire_time_changed, async_mock_service

from custom_components.bbq_thermometer import DATA
from custom_components.bbq_thermometer.phone import CONF_NOTIFY

from .conftest import inject

REACHED1 = "binary_sensor.smoker_probe_1_target_reached"
COOK = "switch.smoker_cook"


async def tick(hass: HomeAssistant, freezer, seconds: float = 1.0) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def choose_phones(hass: HomeAssistant, entry, phones: list[str]):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "notifications"})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.options.async_configure(result["flow_id"], {CONF_NOTIFY: phones})


async def set_target(hass: HomeAssistant, value: float) -> None:
    await hass.services.async_call("number", "set_value",
                                   {ATTR_ENTITY_ID: "number.smoker_probe_1_target", "value": value}, blocking=True)
    await hass.services.async_call("select", "select_option",
                                   {ATTR_ENTITY_ID: "select.smoker_probe_1_mode", "option": "target"}, blocking=True)


async def test_no_phone_chosen_sends_nothing(hass: HomeAssistant, setup, freezer) -> None:
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    await set_target(hass, 60)
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    assert calls == []


async def test_target_reached_notification_and_acknowledge_button(hass: HomeAssistant, setup, freezer) -> None:
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    result = await choose_phones(hass, setup, ["mobile_app_phone"])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup.options[CONF_NOTIFY] == ["mobile_app_phone"]

    await set_target(hass, 60)
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    await hass.async_block_till_done()
    assert len(calls) == 1
    data = calls[0].data
    ack = next(a["action"] for a in data["data"]["actions"] if a["title"] == "Acknowledge")
    assert ack == f"BBQ_ACK_{setup.entry_id}_1"

    hass.bus.async_fire("mobile_app_notification_action", {"action": ack})
    await hass.async_block_till_done()
    assert hass.states.get(REACHED1).attributes["acknowledged"] is True

    # Another thermometer's button does nothing here.
    hass.bus.async_fire("mobile_app_notification_action", {"action": "BBQ_SNOOZE_otherentry_1"})
    await hass.async_block_till_done()


async def test_missing_phone_is_skipped(hass: HomeAssistant, setup, freezer, caplog) -> None:
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    await choose_phones(hass, setup, ["mobile_app_phone"])
    hass.services.async_remove("notify", "mobile_app_phone")
    await set_target(hass, 60)
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    assert calls == []
    assert "notify.mobile_app_phone not found" in caplog.text


async def test_end_cook_button(hass: HomeAssistant, setup, freezer) -> None:
    async_mock_service(hass, "notify", "mobile_app_phone")
    await choose_phones(hass, setup, ["mobile_app_phone"])
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(COOK).state == "on"
    hass.bus.async_fire("mobile_app_notification_action", {"action": f"BBQ_END_COOK_{setup.entry_id}"})
    await hass.async_block_till_done()
    assert hass.states.get(COOK).state == "off"


async def test_timings_are_shared_and_kept(hass: HomeAssistant, setup) -> None:
    result = await hass.config_entries.options.async_init(setup.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "timings"})
    assert result["type"] is FlowResultType.FORM
    values = {key.schema: key.default() for key in result["data_schema"].schema}
    assert values["snooze_minutes"] == 5.0  # the Pi's default
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**values, "snooze_minutes": 15, "max_repeats": 2})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    device = setup.runtime_data.device
    assert device.alerts.cfg.snooze_minutes == 15

    # Kept across a reload, and only the changed values are saved.
    assert await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()
    assert setup.runtime_data.device.alerts.cfg.snooze_minutes == 15
    assert set(hass.data[DATA].settings.overrides) == {"snooze_minutes", "max_repeats"}


async def test_acknowledged_notification_is_cleared_from_the_phone(hass: HomeAssistant, setup, freezer) -> None:
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    await choose_phones(hass, setup, ["mobile_app_phone"])
    await set_target(hass, 60)
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    tag = calls[0].data["data"]["tag"]
    await hass.services.async_call("button", "press",
                                   {ATTR_ENTITY_ID: "button.smoker_probe_1_acknowledge"}, blocking=True)
    await hass.async_block_till_done()
    assert calls[-1].data == {"message": "clear_notification", "data": {"tag": tag}}
    n = len(calls)
    # Ending the cook has nothing left to clear for that probe.
    await hass.services.async_call("switch", "turn_off", {ATTR_ENTITY_ID: COOK}, blocking=True)
    await hass.async_block_till_done()
    assert len(calls) == n


async def test_phone_list_can_be_emptied(hass: HomeAssistant, setup) -> None:
    async_mock_service(hass, "notify", "mobile_app_phone")
    await choose_phones(hass, setup, ["mobile_app_phone"])
    result = await hass.config_entries.options.async_init(setup.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "notifications"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert setup.options[CONF_NOTIFY] == []
