"""Acknowledge or snooze a probe's target alert."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .const import DOMAIN
from .core import PROBE_COUNT
from .entity import BBQEntity


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    thermometer = entry.runtime_data
    entities: list[ButtonEntity] = [
        button(thermometer, probe) for probe in range(1, PROBE_COUNT + 1) for button in (Acknowledge, Snooze)]
    entities.append(ResumeCook(thermometer))
    async_add_entities(entities)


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


class ResumeCook(BBQEntity, ButtonEntity):
    """Go back to the last cook (ended by mistake, or after the thermometer was off): as on the Pi page.

    Available only while there is a cook to go back to: the last one, up to
    12 hours after it ended; or, during a cook that started by itself, the one
    before it, for that cook's first hour (the two are then merged).
    """

    _attr_translation_key = "resume_cook"

    def __init__(self, thermometer) -> None:
        super().__init__(thermometer, "resume_cook")

    @property
    def available(self) -> bool:
        return self.device.resumable() is not None

    async def async_press(self) -> None:
        offer = self.device.resumable()
        if offer is None:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="nothing_to_resume")
        self.device.resume_cook(offer["cook_id"])
        self.thermometer.async_refresh()
