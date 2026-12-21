"""A cook survives a reload and a restart; removing a thermometer forgets its data."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed

from custom_components.bbq_thermometer import DATA
from custom_components.bbq_thermometer.const import DOMAIN, STORAGE_KEY
from custom_components.bbq_thermometer.runtime import _LOAD_LOCK

from .conftest import ADDRESS, ADDRESS_2, inject

DEVICE_KEY = "device:aabbccddee01:"
DEVICE_KEY_2 = "device:aabbccddee02:"


async def tick(hass: HomeAssistant, freezer, seconds: float = 1.0) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def cook_for(hass: HomeAssistant, freezer, minutes: float, address: str = ADDRESS,
                   temp: float = 60.0) -> None:
    """A reading every 5 s (the sample interval), rising slowly."""
    for i in range(int(minutes * 12)):
        inject(hass, (temp + i * 0.1, None, None, None), address=address)
        await tick(hass, freezer, 5)


async def test_cook_survives_reload(hass: HomeAssistant, setup: MockConfigEntry, freezer) -> None:
    await cook_for(hass, freezer, 3)
    device = setup.runtime_data.device
    cook_id = device.cook_id
    assert cook_id is not None and device.tracker.active
    history = list(device.history)
    assert len(history) >= 30

    assert await hass.config_entries.async_reload(setup.entry_id)
    await hass.async_block_till_done()
    assert setup.state is ConfigEntryState.LOADED

    again = setup.runtime_data.device
    assert again is not device
    assert again.cook_id == cook_id
    assert again.tracker.active
    assert list(again.history) == history  # the trend picks up where it was

    # Readings carry on in the same cook, not a new one.
    await cook_for(hass, freezer, 1, temp=80.0)
    assert again.cook_id == cook_id
    assert len(again.history) > len(history)


async def test_cook_survives_restart(hass: HomeAssistant, setup: MockConfigEntry, freezer,
                                     hass_storage: dict[str, Any]) -> None:
    """Unload, drop everything held in memory, load again from .storage."""
    await cook_for(hass, freezer, 3)
    device = setup.runtime_data.device
    cook_id = device.cook_id
    history = list(device.history)
    device.set_name(1, "Brisket")

    assert await hass.config_entries.async_unload(setup.entry_id)
    await hass.async_block_till_done()
    saved = hass_storage[STORAGE_KEY]["data"]
    assert any(c["id"] == cook_id and c["ended_at"] is None for c in saved["cooks"])
    assert len(saved["samples"][str(cook_id)]) == len(history)

    hass.data.pop(DATA)  # as after a Home Assistant restart
    hass.data.pop(_LOAD_LOCK, None)
    assert await hass.config_entries.async_setup(setup.entry_id)
    await hass.async_block_till_done()

    again = setup.runtime_data.device
    assert again.cook_id == cook_id
    assert again.tracker.active
    assert [ts for ts, _ in again.history] == [ts for ts, _ in history]
    assert [list(p) for _, p in again.history] == [list(p) for _, p in history]
    assert again.names[0] == "Brisket"


async def test_samples_are_saved_while_cooking(hass: HomeAssistant, setup: MockConfigEntry, freezer,
                                               hass_storage: dict[str, Any]) -> None:
    """The delayed save runs on its own: a crash loses at most SAMPLE_SAVE_DELAY of samples."""
    await cook_for(hass, freezer, 2)
    cook_id = setup.runtime_data.device.cook_id
    await tick(hass, freezer, 31)
    saved = hass_storage[STORAGE_KEY]["data"]
    assert len(saved["samples"][str(cook_id)]) >= 20


async def test_remove_forgets_only_that_thermometer(hass: HomeAssistant, setup: MockConfigEntry, freezer,
                                                    hass_storage: dict[str, Any]) -> None:
    second = MockConfigEntry(domain=DOMAIN, title="Oven", unique_id=ADDRESS_2, data={CONF_ADDRESS: ADDRESS_2})
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()

    await cook_for(hass, freezer, 1)
    await cook_for(hass, freezer, 1, address=ADDRESS_2)
    setup.runtime_data.device.set_name(1, "Ribs")
    second.runtime_data.device.set_name(1, "Bread")
    first_cook = setup.runtime_data.device.cook_id
    second_cook = second.runtime_data.device.cook_id
    assert first_cook is not None and second_cook is not None and first_cook != second_cook

    store = hass.data[DATA].store
    assert await hass.config_entries.async_remove(setup.entry_id)
    await hass.async_block_till_done()

    assert store.active_cook(ADDRESS) is None
    assert store.get_cook(first_cook) is None
    assert store.samples(first_cook) == []
    assert not [k for k in store.data()["settings"] if k.startswith(DEVICE_KEY)]
    # The other thermometer and the shared presets are untouched.
    assert store.active_cook(ADDRESS_2)["id"] == second_cook
    assert store.samples(second_cook)
    assert store.get_setting(DEVICE_KEY_2 + "probe_names")[0] == "Bread"

    saved = hass_storage[STORAGE_KEY]["data"]
    assert all(c["device"] != ADDRESS for c in saved["cooks"])
    assert str(first_cook) not in saved["samples"]
    assert not [k for k in saved["settings"] if k.startswith(DEVICE_KEY)]
    assert second.state is ConfigEntryState.LOADED


async def test_add_again_after_remove_starts_fresh(hass: HomeAssistant, setup: MockConfigEntry, freezer) -> None:
    await cook_for(hass, freezer, 1)
    setup.runtime_data.device.set_name(1, "Ribs")
    assert await hass.config_entries.async_remove(setup.entry_id)
    await hass.async_block_till_done()

    entry = MockConfigEntry(domain=DOMAIN, title="Smoker", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    device = entry.runtime_data.device
    assert device.cook_id is None
    assert device.names[0] != "Ribs"
    assert len(device.history) == 0


async def test_cook_is_saved_while_readings_keep_coming(hass: HomeAssistant, setup: MockConfigEntry, freezer,
                                                        hass_storage: dict[str, Any]) -> None:
    """A power cut mid-cook loses at most about SAMPLE_SAVE_DELAY of data, as on the Pi.

    Home Assistant's async_delay_save pushes a pending write back on every new call,
    so a save requested every 5 s with a 30 s delay must still happen.
    """
    await cook_for(hass, freezer, 5)  # readings never stop for 30 s
    cook_id = setup.runtime_data.device.cook_id
    saved = hass_storage.get(STORAGE_KEY, {}).get("data")
    assert saved is not None, "nothing written to .storage after 5 minutes of cooking"
    assert any(c["id"] == cook_id for c in saved["cooks"])
    assert len(saved["samples"].get(str(cook_id), [])) >= 50
