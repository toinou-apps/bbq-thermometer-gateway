"""Alerts as events, for automations: one event entity per probe and one per thermometer."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .core import PROBE_COUNT
from .entity import BBQEntity
from .probes import PROBE_EVENT_TYPES, THERMOMETER_EVENT_TYPES
from .runtime import AlertEvent


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    thermometer = entry.runtime_data
    entities: list[EventEntity] = [ProbeEvent(thermometer, n) for n in range(1, PROBE_COUNT + 1)]
    entities.append(ThermometerEvent(thermometer))
    async_add_entities(entities)


class _AlertEventEntity(BBQEntity, EventEntity):
    async def async_added_to_hass(self) -> None:
        # Not refreshed on every tick: the state of an event entity is the time
        # of its last event, so it only writes when one happens.
        self.async_on_remove(self.thermometer.add_event_listener(self._on_event))

    @callback
    def _on_event(self, event: AlertEvent) -> None:
        if event.probe != self.probe or event.type not in self.event_types:
            return
        attributes: dict[str, Any] = {"title": event.title, "message": event.message}
        if event.value is not None:
            attributes["temperature"] = event.value
        self._trigger_event(event.type, attributes)
        self.async_write_ha_state()


class ProbeEvent(_AlertEventEntity):
    _attr_translation_key = "probe_alert"
    _attr_event_types = PROBE_EVENT_TYPES

    def __init__(self, thermometer, probe: int) -> None:
        super().__init__(thermometer, "probe_alert", probe)


class ThermometerEvent(_AlertEventEntity):
    _attr_translation_key = "thermometer_alert"
    _attr_event_types = THERMOMETER_EVENT_TYPES

    def __init__(self, thermometer) -> None:
        super().__init__(thermometer, "thermometer_alert")
