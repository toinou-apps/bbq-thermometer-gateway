"""Whether the thermometer is being heard."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .core import PROBE_COUNT
from .entity import BBQEntity


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    thermometer = entry.runtime_data
    entities: list[BinarySensorEntity] = [Connected(thermometer)]
    for probe in range(1, PROBE_COUNT + 1):
        entities += [TargetReached(thermometer, probe), OutOfRange(thermometer, probe),
                     Dropping(thermometer, probe)]
    async_add_entities(entities)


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


class _ProbeAlertState(BBQEntity, BinarySensorEntity):
    key = ""

    def __init__(self, thermometer, probe: int) -> None:
        super().__init__(thermometer, self.key, probe)
        self._attr_translation_key = self.key

    @property
    def state_alert(self):
        return self.device.alerts.probes[self.probe - 1]


class TargetReached(_ProbeAlertState):
    """On from the "target reached" alert until the probe cools 2 °C below the target, or a new cook."""

    key = "target_reached"

    @property
    def is_on(self) -> bool:
        return self.state_alert.reached

    @property
    def extra_state_attributes(self) -> dict:
        state = self.state_alert
        return {"acknowledged": state.acked, "reminders_sent": state.repeats}


class OutOfRange(_ProbeAlertState):
    """On once the probe has stayed outside its range for the grace period (as the alert)."""

    key = "out_of_range"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        return self.state_alert.range_alerted

    @property
    def extra_state_attributes(self) -> dict:
        return {"side": self.state_alert.out_side if self.state_alert.range_alerted else None}


class Dropping(_ProbeAlertState):
    """On after a drop alert (the probe fell well below its recent peak) until it recovers."""

    key = "dropping"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self) -> bool:
        return self.state_alert.drop_alerted
