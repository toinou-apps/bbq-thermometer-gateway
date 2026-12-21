"""The cook: on while a cook is running. Turn on to start one, off to end it (as Start / End cook on the Pi)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .entity import BBQEntity


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([Cook(entry.runtime_data)])


class Cook(BBQEntity, SwitchEntity):
    _attr_translation_key = "cook"

    def __init__(self, thermometer) -> None:
        super().__init__(thermometer, "cook")

    @property
    def is_on(self) -> bool:
        return self.device.tracker.active

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        # True after End cook while the thermometer is still on: a new cook only
        # starts by itself once it has been off (new_cook_gap_minutes).
        return {"auto_start_blocked": self.device.tracker.blocked}

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.device.start_cook()
        self.thermometer.async_refresh()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.device.end_cook("manual")
        self.thermometer.async_refresh()
