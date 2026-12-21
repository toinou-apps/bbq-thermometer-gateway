"""Per-probe target, range minimum and range maximum (°C; Home Assistant shows °F if you use it)."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .core import PROBE_COUNT
from .core.alerts import MAX_C, MIN_C
from .entity import BBQEntity, raise_setting_error
from .probes import ProbeSettingError



async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    thermometer = entry.runtime_data
    async_add_entities(
        ProbeTemperatureSetting(thermometer, probe, field)
        for probe in range(1, PROBE_COUNT + 1) for field in ("target", "low", "high"))


class ProbeTemperatureSetting(BBQEntity, NumberEntity):
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_native_min_value = MIN_C  # the same limits as the set_probe service and the Pi
    _attr_native_max_value = MAX_C
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX

    def __init__(self, thermometer, probe: int, field: str) -> None:
        super().__init__(thermometer, f"probe_{field}", probe)
        self.field = field
        self._attr_translation_key = f"probe_{field}"

    @property
    def native_value(self) -> float | None:
        return self.thermometer.probe_settings.value(self.probe, self.field)

    async def async_set_native_value(self, value: float) -> None:
        try:
            self.thermometer.probe_settings.set_value(self.probe, self.field, value)
        except ProbeSettingError as err:
            raise_setting_error(err)
        self.thermometer.async_refresh()
