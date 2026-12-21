"""Edge cases for presets: the select, the apply_preset service and the skip-if-unchanged in ProbeSettings.

Tests named test_bug_* describe confirmed bugs and fail until they are fixed.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
import voluptuous as vol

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
REACHED1 = "binary_sensor.smoker_probe_1_target_reached"


def _device_id(hass: HomeAssistant, entry) -> str:
    return dr.async_get(hass).async_get_device_by_identifier((DOMAIN, ADDRESS), entry.entry_id).id


async def tick(hass: HomeAssistant, freezer) -> None:
    freezer.tick(timedelta(seconds=1))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def pick(hass: HomeAssistant, option: str) -> None:
    await hass.services.async_call("select", "select_option", {ATTR_ENTITY_ID: PRESET1, "option": option},
                                   blocking=True)


async def apply(hass: HomeAssistant, entry, preset: str, probe: int = 1, **extra) -> None:
    await hass.services.async_call(DOMAIN, "apply_preset", {
        "device_id": _device_id(hass, entry), "probe": probe, "preset": preset, **extra}, blocking=True)


def _preset(hass: HomeAssistant, name: str) -> dict:
    return next(p for p in hass.data[DATA].presets.list() if p["name"] == name)


def _alert(entry):
    return entry.runtime_data.device.alerts.probes[0]


# --- semantics against the Pi (bbq/gateway.py apply_preset) -------------------------------------


async def test_range_preset_keeps_the_target_for_target_mode(hass: HomeAssistant, setup) -> None:
    settings = setup.runtime_data.probe_settings
    settings.set_probe(1, "range", low=90.0, high=200.0)
    await pick(hass, "Chicken")
    # The engine only uses the target (as on the Pi)...
    assert (_alert(setup).mode, _alert(setup).target, _alert(setup).low, _alert(setup).high) == (
        "target", 75.0, None, None)
    # ...the range typed before is still there for range mode.
    assert (settings.value(1, "low"), settings.value(1, "high")) == (90.0, 200.0)


async def test_one_sided_range_preset_clears_the_other_side(hass: HomeAssistant, setup, freezer) -> None:
    hass.data[DATA].presets.create("Hot grill", "range", low=200.0)
    await tick(hass, freezer)
    setup.runtime_data.probe_settings.set_probe(1, "range", low=90.0, high=150.0)
    await pick(hass, "Hot grill")
    # As the Pi: a preset with only a minimum gives an alert with only a minimum.
    assert (_alert(setup).low, _alert(setup).high) == (200.0, None)
    assert float(hass.states.get(LOW1).state) == 200.0
    assert hass.states.get(HIGH1).state == "unknown"
    assert hass.states.get(PRESET1).state == "Hot grill"


async def test_longest_preset_name_fits_the_probe_name(hass: HomeAssistant, setup, freezer) -> None:
    name = "x" * 24  # presets.MAX_NAME and Device.set_name's limit are both 24
    hass.data[DATA].presets.create(name, "target", 60.0)
    await tick(hass, freezer)
    await pick(hass, name)
    assert setup.runtime_data.device.names[0] == name


async def test_reapplying_the_preset_keeps_an_acknowledged_alert(hass: HomeAssistant, setup, freezer) -> None:
    await pick(hass, "Meat")
    inject(hass, (72.0, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(REACHED1).state == "on"
    assert setup.runtime_data.acknowledge(1)
    assert _alert(setup).acked
    # Same values: as the Pi's configure(), nothing re-arms.
    await apply(hass, setup, "Meat")
    assert _alert(setup).acked and _alert(setup).reached
    # Different values re-arm (and the probe, already past 70, alerts again).
    await pick(hass, "Chicken")
    assert not _alert(setup).acked


async def test_preset_renamed_after_applying_shows_new_name(hass: HomeAssistant, setup, freezer) -> None:
    await pick(hass, "Chicken")
    presets = hass.data[DATA].presets
    presets.update(_preset(hass, "Chicken")["id"], name="Poultry")
    await tick(hass, freezer)
    assert hass.states.get(PRESET1).state == "Poultry"  # the Pi's note says "Preset: Poultry" too
    assert setup.runtime_data.device.names[0] == "Chicken"  # the probe is not renamed again


async def test_editing_the_preset_does_not_change_the_probe(hass: HomeAssistant, setup, freezer) -> None:
    await pick(hass, "Chicken")
    hass.data[DATA].presets.update(_preset(hass, "Chicken")["id"], values=("target", 80.0, None, None))
    await tick(hass, freezer)
    assert float(hass.states.get(TARGET1).state) == 75.0
    assert _alert(setup).target == 75.0


async def test_regression_edited_preset_still_shown_as_current(hass: HomeAssistant, setup, freezer) -> None:
    """The Pi page shows a preset as "In use" only while the probe's values still match it
    (ui.js renderPresetPicker: p.preset_id === pr.id && B.sameAlert(p, pr)); otherwise
    "From preset Chicken (preset changed since)". The select keeps showing "Chicken"
    for a 75 °C alert when Chicken is now 80 °C, and picking "Chicken" again from the
    dropdown is then not a change of option."""
    await pick(hass, "Chicken")
    hass.data[DATA].presets.update(_preset(hass, "Chicken")["id"], values=("target", 80.0, None, None))
    await tick(hass, freezer)
    assert hass.states.get(PRESET1).state != "Chicken"


async def test_edited_preset_can_be_applied_again(hass: HomeAssistant, setup, freezer) -> None:
    await pick(hass, "Chicken")
    hass.data[DATA].presets.update(_preset(hass, "Chicken")["id"], values=("target", 80.0, None, None))
    await tick(hass, freezer)
    await pick(hass, "Chicken")
    assert _alert(setup).target == 80.0


async def test_preset_shown_after_reload_and_forgotten_once_deleted(hass: HomeAssistant, setup, freezer) -> None:
    await pick(hass, "BBQ smoke")
    assert await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(PRESET1).state == "BBQ smoke"
    hass.data[DATA].presets.delete(_preset(hass, "BBQ smoke")["id"])
    await tick(hass, freezer)
    assert hass.states.get(PRESET1).state == "unknown"
    assert hass.states.get(MODE1).state == "range"


# --- skip-if-unchanged in ProbeSettings._apply --------------------------------------------------


async def test_mode_change_with_same_values_is_applied(hass: HomeAssistant, setup) -> None:
    settings = setup.runtime_data.probe_settings
    settings.set_probe(1, "range", target=75.0, low=100.0, high=150.0)
    await pick(hass, "Chicken")
    await hass.services.async_call("select", "select_option", {ATTR_ENTITY_ID: MODE1, "option": "range"},
                                   blocking=True)
    assert (_alert(setup).mode, _alert(setup).low, _alert(setup).high) == ("range", 100.0, 150.0)
    assert hass.states.get(PRESET1).state == "unknown"


async def test_same_mode_again_keeps_preset(hass: HomeAssistant, setup) -> None:
    await pick(hass, "Chicken")
    await hass.services.async_call("select", "select_option", {ATTR_ENTITY_ID: MODE1, "option": "target"},
                                   blocking=True)
    assert hass.states.get(PRESET1).state == "Chicken"


async def test_off_then_off_and_off_clears_preset(hass: HomeAssistant, setup) -> None:
    settings = setup.runtime_data.probe_settings
    settings.set_mode(1, "off")
    settings.set_mode(1, "off")
    assert _alert(setup).mode == "off"
    await pick(hass, "Chicken")
    await hass.services.async_call("select", "select_option", {ATTR_ENTITY_ID: MODE1, "option": "off"},
                                   blocking=True)
    assert _alert(setup).preset_id is None
    assert hass.states.get(PRESET1).state == "unknown"


async def test_inactive_mode_value_keeps_preset(hass: HomeAssistant, setup) -> None:
    await pick(hass, "Chicken")
    await hass.services.async_call("number", "set_value", {ATTR_ENTITY_ID: LOW1, "value": 110}, blocking=True)
    assert hass.states.get(PRESET1).state == "Chicken"
    assert setup.runtime_data.probe_settings.value(1, "low") == 110.0


async def test_set_drop_keeps_preset(hass: HomeAssistant, setup) -> None:
    await pick(hass, "Chicken")
    setup.runtime_data.device.set_drop(1, True, 5.0, 10.0)
    assert _alert(setup).preset_id == _preset(hass, "Chicken")["id"]


async def test_set_probe_same_values_keeps_ack(hass: HomeAssistant, setup, freezer) -> None:
    settings = setup.runtime_data.probe_settings
    settings.set_probe(1, "target", target=70.0)
    inject(hass, (72.0, None, None, None))
    await tick(hass, freezer)
    assert setup.runtime_data.acknowledge(1)
    settings.set_probe(1, "target", target=70)  # int, same value
    assert _alert(setup).acked


# --- the select ---------------------------------------------------------------------------------


async def test_no_presets_left(hass: HomeAssistant, setup, freezer) -> None:
    presets = hass.data[DATA].presets
    await pick(hass, "Chicken")
    for p in presets.list():
        presets.delete(p["id"])
    await tick(hass, freezer)
    state = hass.states.get(PRESET1)
    assert state.attributes["options"] == [] and state.state == "unknown"
    with pytest.raises(ServiceValidationError):
        await pick(hass, "Chicken")
    with pytest.raises(ServiceValidationError):
        await apply(hass, setup, "Chicken")
    assert _alert(setup).target == 75.0


async def test_option_not_in_options_refused_by_ha(hass: HomeAssistant, setup) -> None:
    with pytest.raises(ServiceValidationError):
        await pick(hass, "Pizza")
    assert _alert(setup).mode == "off"


async def test_preset_names_are_unique_so_options_are(hass: HomeAssistant, setup) -> None:
    with pytest.raises(ValueError):
        hass.data[DATA].presets.create("chicken", "target", 74.0)
    with pytest.raises(ValueError):
        hass.data[DATA].presets.create("  Chicken ", "target", 74.0)
    options = hass.states.get(PRESET1).attributes["options"]
    assert len(options) == len(set(options))


async def test_select_next_applies_the_next_preset(hass: HomeAssistant, setup) -> None:
    await pick(hass, "Chicken")
    await hass.services.async_call("select", "select_next", {ATTR_ENTITY_ID: PRESET1}, blocking=True)
    assert hass.states.get(PRESET1).state == "Meat"


async def test_other_probes_and_thermometers_share_options(hass: HomeAssistant, setup, freezer) -> None:
    hass.data[DATA].presets.create("Fish", "target", 60.0)
    await tick(hass, freezer)
    assert "Fish" in hass.states.get("select.smoker_probe_4_preset").attributes["options"]
    await pick(hass, "Fish")
    assert hass.states.get("select.smoker_probe_2_preset").state == "unknown"


# --- the service --------------------------------------------------------------------------------


async def test_service_by_id(hass: HomeAssistant, setup) -> None:
    await apply(hass, setup, _preset(hass, "Meat")["id"])
    assert hass.states.get(PRESET1).state == "Meat"
    assert setup.runtime_data.device.names[0] == "Meat"


async def test_service_name_trimmed_and_case_free(hass: HomeAssistant, setup) -> None:
    await apply(hass, setup, "  bbq SMOKE ")
    assert hass.states.get(PRESET1).state == "BBQ smoke"


async def test_service_other_probe_and_rename_false(hass: HomeAssistant, setup) -> None:
    before = list(setup.runtime_data.device.names)
    await apply(hass, setup, "Chicken", probe=3, rename=False)
    assert hass.states.get("select.smoker_probe_3_preset").state == "Chicken"
    assert setup.runtime_data.device.names == before
    assert hass.states.get(PRESET1).state == "unknown"


async def test_service_probe_out_of_range(hass: HomeAssistant, setup) -> None:
    with pytest.raises(vol.Invalid):
        await apply(hass, setup, "Chicken", probe=5)
    with pytest.raises(vol.Invalid):
        await apply(hass, setup, "Chicken", probe=0)


async def test_service_unknown_and_empty_preset(hass: HomeAssistant, setup) -> None:
    for name in ("Pizza", "", "   "):
        with pytest.raises((ServiceValidationError, vol.Invalid)):
            await apply(hass, setup, name)
    assert _alert(setup).mode == "off"


async def test_regression_service_name_with_inner_spaces(hass: HomeAssistant, setup) -> None:
    """Preset names are stored with runs of spaces collapsed (presets.clean_name); the
    service only strips the ends, so "BBQ  smoke" (two spaces) is "no preset called"."""
    await apply(hass, setup, "BBQ  smoke")
    assert hass.states.get(PRESET1).state == "BBQ smoke"


async def test_regression_service_name_wins_over_another_presets_id(hass: HomeAssistant, setup, freezer) -> None:
    """The service matches id OR name in list order, so a preset whose name is another
    preset's id loses to that earlier preset, though the field is documented as the name."""
    chicken_id = _preset(hass, "Chicken")["id"]
    hass.data[DATA].presets.create(chicken_id, "target", 60.0)
    await tick(hass, freezer)
    await apply(hass, setup, chicken_id)
    assert _alert(setup).target == 60.0
