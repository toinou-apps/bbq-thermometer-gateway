"""Setup, readings, and the link staying up on identical adverts."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from pytest_homeassistant.common import async_fire_time_changed

from .conftest import ADDRESS, inject

PROBE1 = "sensor.smoker_probe_1_temperature"
PROBE2 = "sensor.smoker_probe_2_temperature"
CONNECTED = "binary_sensor.smoker_connected"


async def tick(hass: HomeAssistant, freezer, seconds: float = 1.0) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def test_setup_and_readings(hass: HomeAssistant, setup, freezer) -> None:
    assert setup.state is ConfigEntryState.LOADED
    await tick(hass, freezer)
    assert hass.states.get(PROBE1).state == STATE_UNAVAILABLE
    assert hass.states.get(CONNECTED).state == STATE_OFF

    inject(hass, (21.5, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(PROBE1).state == "21.5"
    assert hass.states.get(PROBE1).attributes["unit_of_measurement"] == "°C"
    assert hass.states.get(PROBE2).state == STATE_UNKNOWN  # empty socket
    assert hass.states.get(CONNECTED).state == STATE_ON


async def test_identical_adverts_keep_the_link_up(hass: HomeAssistant, setup, freezer) -> None:
    """A steady temperature repeats the same bytes; that must not look like a lost thermometer."""
    for _ in range(10):
        inject(hass, (60.0, None, None, None))
        await tick(hass, freezer, 10)
    assert hass.states.get(CONNECTED).state == STATE_ON
    assert hass.states.get(PROBE1).state == "60.0"


async def test_silence_marks_unavailable(hass: HomeAssistant, setup, freezer) -> None:
    inject(hass, (60.0, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(CONNECTED).state == STATE_ON
    await tick(hass, freezer, 31)
    assert hass.states.get(CONNECTED).state == STATE_OFF
    assert hass.states.get(PROBE1).state == STATE_UNAVAILABLE


async def test_other_thermometer_ignored(hass: HomeAssistant, setup, freezer) -> None:
    inject(hass, (99.0, None, None, None), address="11:22:33:44:55:66")
    await tick(hass, freezer)
    assert hass.states.get(PROBE1).state == STATE_UNAVAILABLE


async def test_fahrenheit_system_converts(hass: HomeAssistant, entry, freezer) -> None:
    from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM  # noqa: PLC0415
    hass.config.units = US_CUSTOMARY_SYSTEM
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inject(hass, (100.0, None, None, None))
    await tick(hass, freezer)
    state = hass.states.get(PROBE1)
    assert state.attributes["unit_of_measurement"] == "°F"
    assert float(state.state) == 212.0


async def test_unload(hass: HomeAssistant, setup) -> None:
    assert await hass.config_entries.async_unload(setup.entry_id)
    await hass.async_block_till_done()
    assert setup.state is ConfigEntryState.NOT_LOADED
    assert ADDRESS  # entry data kept


async def test_second_receiver_ignored_while_first_hears(hass: HomeAssistant, setup, freezer) -> None:
    """Several adapters or proxies: readings stay with one receiver while it keeps hearing."""
    from .conftest import inject_from  # noqa: PLC0415
    inject_from(hass, "proxy-a", (50.0, None, None, None), rssi=-70)
    inject_from(hass, "proxy-b", (40.0, None, None, None), rssi=-50)  # a late, older copy
    await tick(hass, freezer)
    assert hass.states.get(PROBE1).state == "50.0"
    # proxy-a goes quiet: after 10 s the other receiver takes over.
    await tick(hass, freezer, 11)
    inject_from(hass, "proxy-b", (55.0, None, None, None), rssi=-50)
    await tick(hass, freezer, 5)
    assert hass.states.get(PROBE1).state == "55.0"


async def test_temperature_reported_at_most_every_5_seconds(hass: HomeAssistant, setup, freezer) -> None:
    inject(hass, (50.0, None, None, None))
    await tick(hass, freezer)
    inject(hass, (50.1, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(PROBE1).state == "50.0"
    await tick(hass, freezer, 4)
    assert hass.states.get(PROBE1).state == "50.1"
    # Unplugging the probe shows at once.
    inject(hass, (None, None, None, None))
    await tick(hass, freezer)
    assert hass.states.get(PROBE1).state == STATE_UNKNOWN


async def test_alert_label_follows_number_of_thermometers(hass: HomeAssistant, setup) -> None:
    from pytest_homeassistant.common import MockConfigEntry  # noqa: PLC0415
    from homeassistant.const import CONF_ADDRESS  # noqa: PLC0415
    from custom_components.bbq_thermometer.const import DOMAIN  # noqa: PLC0415
    from .conftest import ADDRESS_2  # noqa: PLC0415
    assert setup.runtime_data.device.alerts.label == ""
    second = MockConfigEntry(domain=DOMAIN, title="Kettle", unique_id=ADDRESS_2, data={CONF_ADDRESS: ADDRESS_2})
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    assert setup.runtime_data.device.alerts.label == "Smoker"
    assert second.runtime_data.device.alerts.label == "Kettle"
    assert await hass.config_entries.async_unload(second.entry_id)
    await hass.async_block_till_done()
    assert setup.runtime_data.device.alerts.label == ""
