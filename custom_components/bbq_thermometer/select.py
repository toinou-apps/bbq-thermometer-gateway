"""Per-probe alert mode: off, target (meat) or range (grill)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .core import PROBE_COUNT
from .core.alerts import MODES
from .entity import BBQEntity, raise_setting_error
from .probes import ProbeSettingError


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    thermometer = entry.runtime_data
    async_add_entities(ProbeMode(thermometer, probe) for probe in range(1, PROBE_COUNT + 1))


class ProbeMode(BBQEntity, SelectEntity):
    _attr_translation_key = "probe_mode"
    _attr_options = list(MODES)

    def __init__(self, thermometer, probe: int) -> None:
        super().__init__(thermometer, "probe_mode", probe)

    @property
    def current_option(self) -> str:
        return self.thermometer.probe_settings.mode(self.probe)

    async def async_select_option(self, option: str) -> None:
        try:
            self.thermometer.probe_settings.set_mode(self.probe, option)
        except ProbeSettingError as err:
            raise_setting_error(err)
        self.thermometer.async_refresh()
