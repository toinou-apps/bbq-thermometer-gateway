"""Edge cases of the phase 2 probe controls: ProbeSettings vs the engine, events, cooks, translations.

Tests named test_bug_* describe a confirmed problem and fail until it is fixed.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from pathlib import Path

import pytest
import yaml

from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from pytest_homeassistant.common import async_capture_events, async_fire_time_changed

from custom_components.bbq_thermometer import services as services_module
from custom_components.bbq_thermometer.const import DOMAIN, EVENT_ALERT
from custom_components.bbq_thermometer.core.models import Notice
from custom_components.bbq_thermometer.probes import (
    PROBE_EVENT_TYPES,
    THERMOMETER_EVENT_TYPES,
    VALUES_KEY,
    ProbeSettingError,
    ProbeSettings,
    event_type,
)

from .conftest import ADDRESS, inject

PACKAGE = Path(__file__).resolve().parents[1] / "custom_components" / DOMAIN
EN = json.loads((PACKAGE / "translations" / "en.json").read_text())

MODE1 = "select.smoker_probe_1_mode"
TARGET1 = "number.smoker_probe_1_target"
LOW1 = "number.smoker_probe_1_range_minimum"
HIGH1 = "number.smoker_probe_1_range_maximum"
REACHED1 = "binary_sensor.smoker_probe_1_target_reached"
EVENT1 = "event.smoker_probe_1_alert"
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


def _device_id(hass, entry) -> str:
    return dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id).id


async def _reach_target_and_ack(hass, freezer, alerts) -> None:
    await set_number(hass, TARGET1, 70)
    await select(hass, MODE1, "target")
    inject(hass, (60.0, None, None, None))
    await tick(hass, freezer)
    inject(hass, (71.0, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(REACHED1).state == STATE_ON
    await hass.services.async_call("button", "press", {ATTR_ENTITY_ID: ACK1}, blocking=True)
    assert hass.states.get(REACHED1).attributes["acknowledged"] is True
    assert len([e for e in alerts if e.data["type"] == "target_reached"]) == 1


# ProbeSettings vs the alert engine ---------------------------------------------------------------

async def test_same_target_again_keeps_acknowledged_alert(hass: HomeAssistant, setup, freezer) -> None:
    alerts = async_capture_events(hass, EVENT_ALERT)
    await _reach_target_and_ack(hass, freezer, alerts)
    await set_number(hass, TARGET1, 70)  # same value: no re-arm (as the Pi page, which skips unchanged)
    await select(hass, MODE1, "target")  # same mode: no re-arm either
    await hass.services.async_call(DOMAIN, "set_probe", {
        "device_id": _device_id(hass, setup), "probe": 1, "mode": "target", "target": 70}, blocking=True)
    state = setup.runtime_data.device.alerts.probes[0]
    assert state.reached and state.acked
    inject(hass, (71.0, None, None, None))
    await tick(hass, freezer)
    assert len([e for e in alerts if e.data["type"] == "target_reached"]) == 1


async def test_range_numbers_in_target_mode_do_not_rearm(hass: HomeAssistant, setup, freezer) -> None:
    alerts = async_capture_events(hass, EVENT_ALERT)
    await _reach_target_and_ack(hass, freezer, alerts)
    await set_number(hass, LOW1, 100)
    await set_number(hass, HIGH1, 150)
    state = setup.runtime_data.device.alerts.probes[0]
    assert (state.mode, state.low, state.high) == ("target", None, None)  # only remembered
    assert state.reached and state.acked


async def test_new_target_while_reached_rearms_and_alerts_now(hass: HomeAssistant, setup, freezer) -> None:
    alerts = async_capture_events(hass, EVENT_ALERT)
    await _reach_target_and_ack(hass, freezer, alerts)
    await set_number(hass, TARGET1, 65)  # still above it: alerts straight away, as on the Pi
    await hass.async_block_till_done()
    state = setup.runtime_data.device.alerts.probes[0]
    assert state.reached and not state.acked
    assert len([e for e in alerts if e.data["type"] == "target_reached"]) == 2
    await set_number(hass, TARGET1, 90)  # above the probe: re-armed, quiet
    assert not state.reached
    assert hass.states.get(REACHED1).state == STATE_OFF


async def test_off_keeps_values_for_later(hass: HomeAssistant, setup) -> None:
    settings = setup.runtime_data.probe_settings
    await set_number(hass, TARGET1, 70)
    await select(hass, MODE1, "target")
    await select(hass, MODE1, "off")
    engine = setup.runtime_data.device.alerts.probes[0]
    assert (engine.mode, engine.target) == ("off", None)
    assert settings.value(1, "target") == 70.0
    assert hass.states.get(TARGET1).state == "70.0"
    await select(hass, MODE1, "target")  # comes back without typing it again
    assert engine.target == 70.0


async def test_restart_merges_engine_and_saved_values(hass: HomeAssistant, setup) -> None:
    await set_number(hass, LOW1, 100)
    await set_number(hass, HIGH1, 150)
    await set_number(hass, TARGET1, 70)
    await select(hass, MODE1, "target")
    assert await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()
    settings = setup.runtime_data.probe_settings
    assert (settings.value(1, "target"), settings.value(1, "low"), settings.value(1, "high")) == (70, 100, 150)
    assert hass.states.get(MODE1).state == "target"


async def test_engine_value_wins_over_a_stale_saved_one(hass: HomeAssistant, setup) -> None:
    device = setup.runtime_data.device
    await set_number(hass, TARGET1, 70)
    await select(hass, MODE1, "target")
    device._set(VALUES_KEY, [{"target": 50.0, "low": True, "high": 999.0}] + [None] * 3)  # noqa: SLF001
    settings = ProbeSettings(device)
    assert settings.value(1, "target") == 70.0  # what the engine alerts on
    assert settings.value(1, "low") is None  # a bool is not a temperature
    assert settings.value(1, "high") is None  # outside MIN_C..MAX_C


async def test_corrupt_saved_values_are_ignored(hass: HomeAssistant, setup) -> None:
    device = setup.runtime_data.device
    for junk in ("x", [1, 2], [None] * 4, {"target": 70}):
        device._set(VALUES_KEY, junk)  # noqa: SLF001
        settings = ProbeSettings(device)
        assert all(settings.value(p, f) is None for p in range(1, 5) for f in ("target", "low", "high"))


async def test_failed_setting_changes_nothing(hass: HomeAssistant, setup) -> None:
    settings = setup.runtime_data.probe_settings
    await set_number(hass, LOW1, 100)
    await set_number(hass, HIGH1, 150)
    await select(hass, MODE1, "range")
    with pytest.raises(ServiceValidationError) as err:
        await set_number(hass, LOW1, 160)
    assert err.value.translation_key == "range_order"
    assert settings.value(1, "low") == 100.0
    assert setup.runtime_data.device.alerts.probes[0].low == 100.0


async def test_set_probe_service_clears_a_value(hass: HomeAssistant, setup) -> None:
    device_id = _device_id(hass, setup)
    await hass.services.async_call(DOMAIN, "set_probe", {
        "device_id": device_id, "probe": 1, "mode": "range", "low": 100, "high": 150}, blocking=True)
    await hass.services.async_call(DOMAIN, "set_probe", {
        "device_id": device_id, "probe": 1, "low": None}, blocking=True)
    engine = setup.runtime_data.device.alerts.probes[0]
    assert (engine.mode, engine.low, engine.high) == ("range", None, 150.0)
    assert hass.states.get(LOW1).state == "unknown"
    with pytest.raises(ServiceValidationError) as err:
        await hass.services.async_call(DOMAIN, "set_probe", {
            "device_id": device_id, "probe": 1, "high": None}, blocking=True)
    assert err.value.translation_key == "range_missing"


async def test_regression_set_probe_service_stores_crossed_range_outside_range_mode(hass: HomeAssistant, setup) -> None:
    """The number entities refuse a crossed range in any mode; the service only checks it in range mode."""
    settings = setup.runtime_data.probe_settings
    await set_number(hass, TARGET1, 70)
    await select(hass, MODE1, "target")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "set_probe", {
            "device_id": _device_id(hass, setup), "probe": 1, "low": 150, "high": 100}, blocking=True)
    assert (settings.value(1, "low"), settings.value(1, "high")) == (None, None)


async def test_regression_service_target_below_number_minimum(hass: HomeAssistant, setup) -> None:
    """set_probe accepts down to -50 °C, but the number entity's minimum is 0 °C: its state is then
    outside its own min/max and the same value can't be typed back into it."""
    await hass.services.async_call(DOMAIN, "set_probe", {
        "device_id": _device_id(hass, setup), "probe": 1, "mode": "target", "target": -10}, blocking=True)
    state = hass.states.get(TARGET1)
    assert float(state.state) >= state.attributes["min"]


# Events ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("key", "event", "expected"), [
    ("target:1", "target", ("target_reached", 1)),
    ("target:2", "", ("target_reminder", 2)),
    ("heads_up:3", "heads_up", ("heads_up", 3)),
    ("range:4", "range", ("out_of_range", 4)),
    ("range:4", "", ("back_in_range", 4)),
    ("drop:1", "drop", ("dropping", 1)),
    ("lost_contact", "lost_contact", ("lost_contact", None)),
    ("contact_restored", "", ("contact_restored", None)),
])
def test_event_type_for_every_engine_notice(key, event, expected) -> None:
    kind, probe = event_type(Notice(key=key, title="t", message="m", event=event))
    assert (kind, probe) == expected
    assert kind in (PROBE_EVENT_TYPES if probe else THERMOMETER_EVENT_TYPES)


async def test_unknown_event_type_does_not_break_other_listeners(hass: HomeAssistant, setup) -> None:
    from custom_components.bbq_thermometer.runtime import AlertEvent  # noqa: PLC0415
    seen = []
    setup.runtime_data.add_event_listener(seen.append)
    setup.runtime_data._emit(AlertEvent("something_new", 1, "t", "m"))  # noqa: SLF001
    await hass.async_block_till_done()
    assert [e.type for e in seen] == ["something_new"]
    assert hass.states.get(EVENT1).state == "unknown"  # filtered, not a ValueError


async def test_lost_contact_restored_and_auto_end(hass: HomeAssistant, setup, freezer) -> None:
    alerts = async_capture_events(hass, EVENT_ALERT)
    inject(hass, (60.0, None, None, None))
    await tick(hass, freezer)
    await tick(hass, freezer, 5 * 60 + 1)
    assert hass.states.get(THERMO_EVENT).attributes["event_type"] == "lost_contact"
    inject(hass, (60.0, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(THERMO_EVENT).attributes["event_type"] == "contact_restored"
    await tick(hass, freezer, 120 * 60 + 1)
    assert hass.states.get(THERMO_EVENT).attributes["event_type"] == "cook_ended"
    types = [e.data["type"] for e in alerts]
    assert types == ["cook_started", "lost_contact", "contact_restored", "cook_ended"]
    assert all(e.data["probe"] is None for e in alerts)


async def test_restart_during_a_cook_is_not_a_new_cook(hass: HomeAssistant, setup, freezer) -> None:
    inject(hass, (60.0, None, None, None))
    await tick(hass, freezer)
    assert setup.runtime_data.device.tracker.active
    alerts = async_capture_events(hass, EVENT_ALERT)
    assert await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()
    inject(hass, (61.0, None, None, None))
    await tick(hass, freezer)
    assert setup.runtime_data.device.tracker.active
    assert [e.data["type"] for e in alerts] == []


# State writes ------------------------------------------------------------------------------------

async def test_regression_controls_rewrite_state_every_tick(hass: HomeAssistant, setup, freezer) -> None:
    """Numbers, selects, buttons and the alert binary sensors write their (unchanged) state every
    second: one state_reported event each, and a recorder last_reported update."""
    inject(hass, (60.0, None, None, None))
    await tick(hass, freezer)
    ids = (TARGET1, MODE1, ACK1, REACHED1)
    before = {i: hass.states.get(i).last_reported for i in ids}
    for _ in range(3):
        inject(hass, (60.0, None, None, None))
        await tick(hass, freezer)
    assert {i: hass.states.get(i).last_reported for i in ids} == before


# Translations and services.yaml ----------------------------------------------------------------

async def test_every_entity_translation_exists(hass: HomeAssistant, setup) -> None:
    entries = er.async_entries_for_config_entry(er.async_get(hass), setup.entry_id)
    assert len(entries) > 40
    for entry in entries:
        platform = entry.entity_id.split(".")[0]
        assert entry.translation_key in EN["entity"][platform], entry.entity_id
        name = EN["entity"][platform][entry.translation_key]["name"]
        assert set(re.findall(r"{(\w+)}", name)) <= {"probe"}
    for event_types, key in ((PROBE_EVENT_TYPES, "probe_alert"), (THERMOMETER_EVENT_TYPES, "thermometer_alert")):
        states = EN["entity"]["event"][key]["state_attributes"]["event_type"]["state"]
        assert set(states) == set(event_types)


def test_every_exception_translation_exists() -> None:
    source = "\n".join(p.read_text() for p in PACKAGE.glob("*.py"))
    used = {key: set(re.findall(r"(\w+)=", rest)) for key, rest in
            re.findall(r'ProbeSettingError\("(\w+)"((?:, \w+=[^,)]+)*)\)', source)}
    for key, rest in re.findall(r'translation_key="(\w+)"(,\s*translation_placeholders=\{[^}]*\})?', source):
        used[key] = used.get(key, set()) | set(re.findall(r'"(\w+)":', rest))
    assert {"target_missing", "range_missing", "range_order", "temperature_out_of_bounds",
            "invalid_setting", "unknown_device", "not_loaded"} <= set(used)
    for key, placeholders in used.items():
        message = EN["exceptions"][key]["message"]
        assert set(re.findall(r"{(\w+)}", message)) == placeholders, key


def test_services_yaml_matches_schemas_and_translations() -> None:
    described = yaml.safe_load((PACKAGE / "services.yaml").read_text())
    schemas = {"set_probe": services_module.SET_PROBE, "apply_preset": services_module.APPLY_PRESET,
               "acknowledge": None, "snooze": None}
    for service, schema in schemas.items():
        keys = {str(k) for k in (schema.schema if schema else services_module.BASE)}
        assert set(described[service]["fields"]) == keys, service
        assert set(EN["services"][service]["fields"]) == keys, service
    mode = described["set_probe"]["fields"]["mode"]["selector"]["select"]
    assert set(mode["options"]) == set(EN["selector"][mode["translation_key"]]["options"])


async def test_regression_services_use_deprecated_device_config_entries(hass: HomeAssistant, setup, caplog) -> None:
    """services._thermometer reads DeviceEntry.config_entries, deprecated (breaks in HA 2027.10):
    a device now has a single config_entry_id."""
    await hass.services.async_call(DOMAIN, "acknowledge", {
        "device_id": _device_id(hass, setup), "probe": 1}, blocking=True)
    assert "DeviceEntry.config_entries" not in caplog.text


def test_probe_setting_error_placeholders_are_strings() -> None:
    err = ProbeSettingError("temperature_out_of_bounds", min=-50.0, max=500.0)
    assert err.placeholders == {"min": "-50.0", "max": "500.0"}
