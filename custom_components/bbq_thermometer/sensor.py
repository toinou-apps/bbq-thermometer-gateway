"""Probe temperatures and signal strength."""

from __future__ import annotations

import time

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import (
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.util import dt as dt_util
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
    for n in range(1, PROBE_COUNT + 1):
        entities += [ReadyAt(thermometer, n), TimeToGo(thermometer, n), RiseRate(thermometer, n)]
    entities += [SignalStrength(thermometer), CookStarted(thermometer)]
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


READY_AT_HYSTERESIS = 90.0  # seconds


class _Trend(BBQEntity, SensorEntity):
    """From the probe's trend (core/device.py _compute_trends), recomputed every tick."""

    key = ""

    def __init__(self, thermometer, probe: int) -> None:
        super().__init__(thermometer, self.key, probe)
        self._attr_translation_key = self.key

    @property
    def trend(self) -> dict | None:
        return self.device.trends[self.probe - 1]


class ReadyAt(_Trend):
    """When the probe should reach its target, at its recent rate of rise ("ready at" on the Pi)."""

    key = "ready_at"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    _shown_ready: float | None = None

    @property
    def native_value(self) -> datetime | None:
        eta = self.trend and self.trend.get("eta_seconds")
        if eta is None:
            self._shown_ready = None
            return None
        # Whole minutes, and only moved once the estimate is more than a
        # minute and a half away from what is shown: the estimate wobbles by
        # a few seconds at each reading, and rounding alone would flip
        # between two minutes when it sits near a half minute.
        ready = dt_util.utcnow().timestamp() + eta
        if self._shown_ready is None or abs(ready - self._shown_ready) > READY_AT_HYSTERESIS:
            self._shown_ready = round(ready / 60) * 60
        return dt_util.utc_from_timestamp(self._shown_ready)


class TimeToGo(_Trend):
    key = "time_to_go"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES
    _attr_suggested_display_precision = 0

    _shown_minutes: int | None = None

    @property
    def native_value(self) -> int | None:
        eta = self.trend and self.trend.get("eta_seconds")
        if eta is None:
            self._shown_minutes = None
            return None
        minutes = eta / 60
        # As Ready at: move only when the estimate is clearly a different minute.
        if self._shown_minutes is None or abs(minutes - self._shown_minutes) > 0.75:
            self._shown_minutes = max(0, round(minutes))
        return self._shown_minutes


class RiseRate(_Trend):
    """Degrees per minute over the trend window, in Home Assistant's temperature unit."""

    key = "rise_rate"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_entity_registry_enabled_default = False

    @property
    def native_unit_of_measurement(self) -> str:
        # HA has no unit conversion for a rate, so convert here.
        return f"{self.hass.config.units.temperature_unit}/min"

    @property
    def native_value(self) -> float | None:
        rate = self.trend and self.trend.get("rate")
        if rate is None:
            return None
        if self.hass.config.units.temperature_unit == UnitOfTemperature.FAHRENHEIT:
            rate *= 1.8
        return round(rate, 1)


class CookStarted(BBQEntity, SensorEntity):
    _attr_translation_key = "cook_started"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, thermometer) -> None:
        super().__init__(thermometer, "cook_started")

    @property
    def native_value(self) -> datetime | None:
        started = self.device.cook_started_at
        return dt_util.utc_from_timestamp(started) if started is not None else None
