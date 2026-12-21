"""Whether the thermometer is being heard."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .entity import BBQEntity


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([Connected(entry.runtime_data)])


class Connected(BBQEntity, BinarySensorEntity):
    """On while readings arrive (within 30 s, the Pi's stale_seconds)."""

    _attr_translation_key = "connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, thermometer) -> None:
        super().__init__(thermometer, "connected")

    @property
    def is_on(self) -> bool:
        return self.link_up
