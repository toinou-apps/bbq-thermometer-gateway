"""Probe temperatures and signal strength."""

from __future__ import annotations

import time

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .const import SENSOR_REPORT_SECONDS
from .core import PROBE_COUNT
from .entity import BBQEntity


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    thermometer = entry.runtime_data
    entities: list[SensorEntity] = [ProbeTemperature(thermometer, n) for n in range(1, PROBE_COUNT + 1)]
    entities.append(SignalStrength(thermometer))
    async_add_entities(entities)


class ProbeTemperature(BBQEntity, SensorEntity):
    _attr_translation_key = "probe_temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 1

    def __init__(self, thermometer, probe: int) -> None:
        super().__init__(thermometer, "temperature", probe)
        self._shown: tuple[bool, float | None] | None = None
        self._shown_at = float("-inf")

    def _current(self) -> tuple[bool, float | None]:
        up = self.link_up
        # None while the socket is empty: the sensor shows "unknown".
        return up, (self.device.latest[self.probe - 1] if up else None)

    @property
    def available(self) -> bool:
        return self._shown[0] if self._shown is not None else self._current()[0]

    @property
    def native_value(self) -> float | None:
        return self._shown[1] if self._shown is not None else self._current()[1]

    @callback
    def _handle_tick(self) -> None:
        current = self._current()
        now = time.monotonic()
        changed_kind = self._shown is None or current[0] != self._shown[0] \
            or (current[1] is None) != (self._shown[1] is None)
        if current == self._shown or (not changed_kind and now - self._shown_at < SENSOR_REPORT_SECONDS):
            return
        self._shown = current
        self._shown_at = now
        self.async_write_ha_state()


class SignalStrength(BBQEntity, SensorEntity):
    _attr_translation_key = "signal_strength"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, thermometer) -> None:
        super().__init__(thermometer, "rssi")

    @property
    def available(self) -> bool:
        return self.link_up

    @property
    def native_value(self) -> int | None:
        return self.device.rssi
