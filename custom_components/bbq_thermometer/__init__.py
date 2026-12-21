"""BBQ Thermometer: Inkbird IBT-4XS probes, cooks and alerts in Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN
from .services import async_setup_services
from .page import async_setup_page
from .panel import async_setup_panel
from .runtime import BBQThermometer, DomainData, async_get_domain_data

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.EVENT, Platform.NUMBER,
                             Platform.SELECT, Platform.SENSOR, Platform.SWITCH]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
DATA: HassKey[DomainData] = HassKey(DOMAIN)

type BBQConfigEntry = ConfigEntry[BBQThermometer]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    # The Pi's page in a "BBQ" sidebar panel, with its API (page.py, panel.py).
    gateway = await async_setup_page(hass)
    await async_setup_panel(hass, gateway.version)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry) -> bool:
    domain = await async_get_domain_data(hass, DATA)
    thermometer = BBQThermometer(hass, entry, domain, entry.data[CONF_ADDRESS], domain.cfg)
    entry.runtime_data = thermometer
    domain.thermometers[entry.entry_id] = thermometer
    domain.relabel()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    thermometer.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: BBQConfigEntry) -> bool:
    entry.runtime_data.async_stop()
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    domain = hass.data.get(DATA)
    if domain is not None:
        domain.thermometers.pop(entry.entry_id, None)
        domain.relabel()
        await domain.ha_store.async_save(domain.store.data())
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: BBQConfigEntry) -> None:
    """Forget a removed thermometer's settings and cooks."""
    domain = await async_get_domain_data(hass, DATA)
    address = entry.data[CONF_ADDRESS].upper()
    device_key = "".join(ch for ch in address.lower() if ch.isalnum())
    # Keep its name, so its past cooks stay labelled on the page's History (as on the Pi).
    names = domain.store.get_setting("device_names") or {}
    names[address] = entry.title
    domain.store.set_setting("device_names", names)
    domain.store.delete_settings(f"device:{device_key}:")
    domain.store.forget_device(address)
    await domain.ha_store.async_save(domain.store.data())
