"""Fixtures for the Home Assistant integration tests.

Run in the Home Assistant test venv (requirements_ha_test.txt), not the Pi's:
    pytest tests_ha
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant

from pytest_homeassistant.common import MockConfigEntry
from pytest_homeassistant.components.bluetooth import (
    generate_advertisement_data,
    generate_ble_device,
    inject_advertisement_with_time_and_source_connectable,
)

# Home Assistant imports custom integrations from the custom_components package.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from custom_components.bbq_thermometer.const import DOMAIN  # noqa: E402
from custom_components.bbq_thermometer.core.decoder import encode  # noqa: E402

ADDRESS = "AA:BB:CC:DD:EE:01"
ADDRESS_2 = "AA:BB:CC:DD:EE:02"


@pytest.fixture(autouse=True)
def auto_enable(enable_custom_integrations, enable_bluetooth):
    yield


@pytest.fixture(autouse=True)
def archive_in_tmp(tmp_path, monkeypatch):
    """Each test gets its own history database (not the shared testing config folder)."""
    from custom_components.bbq_thermometer import runtime  # noqa: PLC0415
    monkeypatch.setattr(runtime, "ARCHIVE_FILE", str(tmp_path / "bbq_thermometer.db"))


def inject_from(hass: HomeAssistant, source: str, probes: tuple, address: str = ADDRESS, rssi: int = -60) -> None:
    """Send one advert as heard by a given receiver (adapter or proxy)."""
    adv = generate_advertisement_data(manufacturer_data=encode(probes, mac=address), rssi=rssi)
    device = generate_ble_device(address=address, name=None, details={})
    inject_advertisement_with_time_and_source_connectable(
        hass, device, adv, time.monotonic(), source, connectable=False)


def inject(hass: HomeAssistant, probes: tuple, address: str = ADDRESS, rssi: int = -60,
           manufacturer_data: dict[int, bytes] | None = None) -> None:
    """Send one advert from a thermometer, as the Bluetooth stack would."""
    data = manufacturer_data if manufacturer_data is not None else encode(probes, mac=address)
    adv = generate_advertisement_data(manufacturer_data=data, rssi=rssi)
    device = generate_ble_device(address=address, name=None, details={})
    inject_advertisement_with_time_and_source_connectable(
        hass, device, adv, time.monotonic(), "local", connectable=False)


@pytest.fixture
def entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="Smoker", unique_id=ADDRESS, data={CONF_ADDRESS: ADDRESS})
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
