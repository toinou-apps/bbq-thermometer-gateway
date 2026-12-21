"""Per-probe alert mode: off, target (meat) or range (grill)."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import BBQConfigEntry
from .const import DOMAIN
from .core import PROBE_COUNT
from .core.alerts import MODES
from .entity import BBQEntity, raise_setting_error
from .probes import ProbeSettingError


async def async_setup_entry(hass: HomeAssistant, entry: BBQConfigEntry,
                            async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    thermometer = entry.runtime_data
    async_add_entities([
        *(ProbeMode(thermometer, probe) for probe in range(1, PROBE_COUNT + 1)),
        *(ProbePreset(thermometer, probe) for probe in range(1, PROBE_COUNT + 1)),
    ])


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


class ProbePreset(BBQEntity, SelectEntity):
    """Apply a preset ("Chicken 75 °C") to the probe; shows the preset its values came from.

    The options are the presets' names, so they follow the presets edited on
    the page. Unknown once the probe's values are changed by hand, as the Pi
    page stops showing the preset then.
    """

    _attr_translation_key = "probe_preset"

    def __init__(self, thermometer, probe: int) -> None:
        super().__init__(thermometer, "probe_preset", probe)

    @property
    def _presets(self) -> list[dict]:
        return self.thermometer.domain.presets.list()

    @property
    def options(self) -> list[str]:
        return [p["name"] for p in self._presets]

    @property
    def current_option(self) -> str | None:
        """The preset, while the probe still has its values: as the Pi page's "In use",
        which a preset edited since it was applied no longer is (so it can be applied again)."""
        settings = self.thermometer.probe_settings
        preset_id = settings.preset_id(self.probe)
        preset = next((p for p in self._presets if p["id"] == preset_id), None)
        if preset is None or preset["mode"] != settings.mode(self.probe):
            return None
        fields = ("target",) if preset["mode"] == "target" else ("low", "high")
        if any(preset[f] != settings.value(self.probe, f) for f in fields):
            return None
        return preset["name"]

    @callback
    def _handle_tick(self) -> None:
        # The options are not in the state's attributes: compare them too.
        shown = (self.available, self.state, tuple(self.options))
        if shown == getattr(self, "_last_options", None):
            return
        self._last_options = shown
        self.async_write_ha_state()

    async def async_select_option(self, option: str) -> None:
        preset = next((p for p in self._presets if p["name"] == option), None)
        if preset is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_preset",
                                         translation_placeholders={"preset": option})
        try:
            self.thermometer.apply_preset(self.probe, preset["id"])
        except ProbeSettingError as err:
            raise_setting_error(err)
