"""Services for scripts and automations: set_probe, apply_preset, acknowledge, snooze."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr

from .const import DOMAIN
from .core import PROBE_COUNT
from .core.alerts import MAX_C, MIN_C, MODES
from .entity import raise_setting_error
from .probes import ProbeSettingError
from .runtime import BBQThermometer

ATTR_DEVICE_ID = "device_id"
ATTR_PROBE = "probe"
TEMPERATURE = vol.All(vol.Coerce(float), vol.Range(min=MIN_C, max=MAX_C))

BASE = {
    vol.Required(ATTR_DEVICE_ID): cv.string,
    vol.Required(ATTR_PROBE): vol.All(vol.Coerce(int), vol.Range(min=1, max=PROBE_COUNT)),
}
SET_PROBE = vol.Schema({
    **BASE,
    vol.Optional("mode"): vol.In(MODES),
    vol.Optional("target"): vol.Any(None, TEMPERATURE),
    vol.Optional("low"): vol.Any(None, TEMPERATURE),
    vol.Optional("high"): vol.Any(None, TEMPERATURE),
})


APPLY_PRESET = vol.Schema({
    **BASE,
    vol.Required("preset"): cv.string,
    vol.Optional("rename", default=True): cv.boolean,
})


def _thermometer(hass: HomeAssistant, device_id: str) -> BBQThermometer:
    device = dr.async_get(hass).async_get(device_id)
    if device is not None:
        # config_entry_id replaced config_entries during 2026; keep working on both.
        entry_ids = ({device.config_entry_id} if hasattr(device, "config_entry_id")
                     else set(device.config_entries))
        for entry_id in entry_ids:
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is not None and entry.domain == DOMAIN:
                if entry.state is not ConfigEntryState.LOADED:
                    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_loaded")
                return entry.runtime_data
    raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_device")


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    async def set_probe(call: ServiceCall) -> None:
        thermometer = _thermometer(hass, call.data[ATTR_DEVICE_ID])
        fields = {f: call.data[f] for f in ("target", "low", "high") if f in call.data}
        try:
            thermometer.probe_settings.set_probe(call.data[ATTR_PROBE], call.data.get("mode"), **fields)
        except ProbeSettingError as err:
            raise_setting_error(err)
        thermometer.async_refresh()

    async def acknowledge(call: ServiceCall) -> None:
        _thermometer(hass, call.data[ATTR_DEVICE_ID]).acknowledge(call.data[ATTR_PROBE])

    async def snooze(call: ServiceCall) -> None:
        _thermometer(hass, call.data[ATTR_DEVICE_ID]).snooze(call.data[ATTR_PROBE])

    async def apply_preset(call: ServiceCall) -> None:
        thermometer = _thermometer(hass, call.data[ATTR_DEVICE_ID])
        wanted = " ".join(call.data["preset"].split()).casefold()  # as names are stored
        presets = thermometer.domain.presets.list()
        # By name (what people type), else by id.
        preset = (next((p for p in presets if p["name"].casefold() == wanted), None)
                  or next((p for p in presets if p["id"] == call.data["preset"].strip()), None))
        if preset is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_preset",
                                         translation_placeholders={"preset": call.data["preset"]})
        try:
            thermometer.apply_preset(call.data[ATTR_PROBE], preset["id"], rename=call.data["rename"])
        except ProbeSettingError as err:
            raise_setting_error(err)

    hass.services.async_register(DOMAIN, "set_probe", set_probe, schema=SET_PROBE)
    hass.services.async_register(DOMAIN, "apply_preset", apply_preset, schema=APPLY_PRESET)
    hass.services.async_register(DOMAIN, "acknowledge", acknowledge, schema=vol.Schema(BASE))
    hass.services.async_register(DOMAIN, "snooze", snooze, schema=vol.Schema(BASE))
