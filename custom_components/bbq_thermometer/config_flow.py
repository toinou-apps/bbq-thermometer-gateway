"""Add a thermometer: from Bluetooth discovery, or picked from those heard nearby."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak, async_discovered_service_info
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
)

from .const import DOMAIN, MODEL
from .core.decoder import decode
from .core.settings import SPEC
from .phone import CONF_NOTIFY

# Not a phone: Home Assistant's own notify services that take no actions.
_NOT_PHONES = {"notify", "send_message", "persistent_notification"}

NAME_MAX = 24  # as thermometer names on the Pi


def _default_name(address: str) -> str:
    return f"{MODEL} {address[-5:].replace(':', '')}"


def _clean_name(value: Any) -> str | None:
    name = " ".join(str(value or "").split())
    return name if 1 <= len(name) <= NAME_MAX else None


class BBQThermometerConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> BBQOptionsFlow:
        return BBQOptionsFlow()

    def __init__(self) -> None:
        self._address: str | None = None
        self._nearby: dict[str, str] = {}

    async def async_step_bluetooth(self, discovery_info: BluetoothServiceInfoBleak) -> ConfigFlowResult:
        # The manifest matcher (company id 0, data starting 00 00) also fits
        # other devices: only a real IBT-4XS frame goes further.
        if decode(discovery_info.manufacturer_data) is None:
            return self.async_abort(reason="not_supported")
        address = discovery_info.address.upper()
        await self.async_set_unique_id(address)
        self._abort_if_unique_id_configured()
        self._address = address
        self.context["title_placeholders"] = {"name": _default_name(address)}
        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._address is not None
        errors: dict[str, str] = {}
        if user_input is not None:
            name = _clean_name(user_input.get(CONF_NAME))
            if name is None:
                errors[CONF_NAME] = "invalid_name"
            else:
                return self.async_create_entry(title=name, data={CONF_ADDRESS: self._address})
        return self.async_show_form(
            step_id="bluetooth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_NAME, default=_default_name(self._address)): str}),
            description_placeholders={"address": self._address},
            errors=errors,
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            name = _clean_name(user_input.get(CONF_NAME))
            if name is None:
                errors[CONF_NAME] = "invalid_name"
            else:
                await self.async_set_unique_id(address, raise_on_progress=False)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=name, data={CONF_ADDRESS: address})

        configured = self._async_current_ids(include_ignore=False)
        for info in async_discovered_service_info(self.hass, connectable=False):
            address = info.address.upper()
            if address in configured or address in self._nearby:
                continue
            if decode(info.manufacturer_data) is not None:
                self._nearby[address] = f"{_default_name(address)} ({address})"
        if not self._nearby:
            return self.async_abort(reason="no_devices_found")
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({
                vol.Required(CONF_ADDRESS): vol.In(self._nearby),
                vol.Required(CONF_NAME, default="Thermometer"): str,
            }),
            errors=errors,
        )


class BBQOptionsFlow(OptionsFlow):
    """Phone notifications for this thermometer, and the alert timings (shared by all, as on the Pi)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["notifications", "timings"])

    async def async_step_notifications(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(
                data={**self.config_entry.options, CONF_NOTIFY: list(user_input.get(CONF_NOTIFY, []))})
        current = list(self.config_entry.options.get(CONF_NOTIFY, []))
        available = sorted(set(self.hass.services.async_services_for_domain("notify")) - _NOT_PHONES)
        options = sorted(set(available) | set(current))  # keep a phone that is gone, so it can be removed
        schema = vol.Schema({
            # suggested, not default: a default would bring the phones back when the list is emptied.
            vol.Optional(CONF_NOTIFY, description={"suggested_value": current}): SelectSelector(
                SelectSelectorConfig(options=options, multiple=True, sort=True)),
        })
        return self.async_show_form(step_id="notifications", data_schema=schema)

    async def async_step_timings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        from . import DATA  # noqa: PLC0415 - avoids an import cycle

        domain = self.hass.data.get(DATA)
        if domain is None:
            return self.async_abort(reason="not_loaded")
        settings = domain.settings
        values = settings.values()
        errors: dict[str, str] = {}
        if user_input is not None:
            changes = {name: user_input[name] for name in SPEC
                       if name in user_input and user_input[name] != values[name]}
            try:
                settings.update(changes)
            except ValueError:
                errors["base"] = "invalid_setting"
            else:
                return self.async_create_entry(data=dict(self.config_entry.options))
        fields = {}
        for name, (_section, _attr, low, high, integer) in SPEC.items():
            fields[vol.Required(name, default=values[name])] = NumberSelector(NumberSelectorConfig(
                min=low, max=high, step=1 if integer else 0.5, mode=NumberSelectorMode.BOX))
        return self.async_show_form(step_id="timings", data_schema=vol.Schema(fields), errors=errors)
