"""Adding a thermometer."""

from __future__ import annotations

from homeassistant import config_entries
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bbq_thermometer.const import DOMAIN
from custom_components.bbq_thermometer.core.decoder import encode

from pytest_homeassistant.components.bluetooth import generate_advertisement_data, generate_ble_device
from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

from .conftest import ADDRESS, inject


def service_info(address: str = ADDRESS, data: dict[int, bytes] | None = None) -> BluetoothServiceInfoBleak:
    data = data if data is not None else encode((20.0, None, None, None), mac=address)
    adv = generate_advertisement_data(manufacturer_data=data, rssi=-60)
    device = generate_ble_device(address=address, name=None, details={})
    return BluetoothServiceInfoBleak(
        name=address, address=address, rssi=-60, manufacturer_data=data, service_data={}, service_uuids=[],
        source="local", device=device, advertisement=adv, connectable=False, time=0, tx_power=None)


async def test_discovery_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=service_info())
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "bluetooth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_NAME: "  Smoker  "})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Smoker"
    assert result["data"] == {CONF_ADDRESS: ADDRESS}
    assert result["result"].unique_id == ADDRESS


async def test_discovery_rejects_bad_name(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=service_info())
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_NAME: "x" * 25})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {CONF_NAME: "invalid_name"}


async def test_discovery_ignores_other_devices(hass: HomeAssistant) -> None:
    # Company id 0 and 00 00 at the start, but not an 18-byte IBT-4XS frame.
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH},
        data=service_info(data={0: b"\x00\x00\x01\x02"}))
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


async def test_discovery_already_configured(hass: HomeAssistant, entry) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_BLUETOOTH}, data=service_info())
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_user_no_devices(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_devices_found"


async def test_user_picks_nearby(hass: HomeAssistant) -> None:
    inject(hass, (20.0, None, None, None))
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ADDRESS: ADDRESS, CONF_NAME: "Kettle"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Kettle"
