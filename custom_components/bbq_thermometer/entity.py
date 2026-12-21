"""Base class for the BBQ Thermometer entities."""

from __future__ import annotations

from typing import NoReturn

from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, MANUFACTURER, MODEL
from .probes import ProbeSettingError
from .runtime import BBQThermometer


class BBQEntity(Entity):
    """Refreshed after every tick of its thermometer; never polled."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, thermometer: BBQThermometer, key: str, probe: int | None = None) -> None:
        self.thermometer = thermometer
        self.probe = probe
        self._attr_unique_id = f"{thermometer.address}_{key}" + (f"_{probe}" if probe else "")
        if probe is not None:
            self._attr_translation_placeholders = {"probe": str(probe)}
        self._attr_device_info = DeviceInfo(
            # No Bluetooth connection entry: HA's own INKBIRD integration may also
            # add this thermometer, and the two devices must not be merged.
            identifiers={(DOMAIN, thermometer.address)},
            name=thermometer.entry.title,
            manufacturer=MANUFACTURER,
            model=MODEL,
        )

    @property
    def device(self):
        return self.thermometer.device

    @property
    def link_up(self) -> bool:
        return self.device.tracker.link_up(self.device.clock())

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(
            self.hass, self.thermometer.signal, self._handle_tick))

    @callback
    def _handle_tick(self) -> None:
        # Writing an unchanged state still fires state_reported and updates the
        # recorder, so only write when something shown has changed.
        shown = (self.available, self.state, self.extra_state_attributes)
        if shown == getattr(self, "_last_shown", None):
            return
        self._last_shown = shown
        self.async_write_ha_state()


def raise_setting_error(err: ProbeSettingError) -> NoReturn:
    """A probe setting Home Assistant can't apply, shown to the user in their language."""
    raise ServiceValidationError(translation_domain=DOMAIN, translation_key=err.translation_key,
                                 translation_placeholders=err.placeholders) from err
