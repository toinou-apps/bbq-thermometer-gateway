"""Acknowledge or snooze a probe's target alert."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .core import PROBE_COUNT
from .entity import BBQEntity


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    thermometer = entry.runtime_data
    async_add_entities(
        button(thermometer, probe) for probe in range(1, PROBE_COUNT + 1) for button in (Acknowledge, Snooze))


class Acknowledge(BBQEntity, ButtonEntity):
    """Stops the repeating "target reached" alert, as the notification's Acknowledge button."""

    _attr_translation_key = "acknowledge"

    def __init__(self, thermometer, probe: int) -> None:
        super().__init__(thermometer, "acknowledge", probe)

    async def async_press(self) -> None:
        self.thermometer.acknowledge(self.probe)


class Snooze(BBQEntity, ButtonEntity):
    _attr_translation_key = "snooze"

    def __init__(self, thermometer, probe: int) -> None:
        super().__init__(thermometer, "snooze", probe)

    async def async_press(self) -> None:
        self.thermometer.snooze(self.probe)
