import pytest

from bbq.gateway import Conflict
from bbq.store import Store
from bbq.web import make_app
from conftest import ADDR, ADDR2, DEV, DEV2, Clock, dev, frame

H = {"X-BBQ": "1"}
NEIGHBOUR = "DE:AD:BE:EF:00:99"


async def test_unregistered_thermometers_are_ignored(make_gateway):
    gw = make_gateway(devices=(("Smoker", ADDR),))
    gw.on_frame(NEIGHBOUR, frame(200.0, 75.0), -85)
    assert list(gw.devices) == [DEV]
    assert gw.state()["unknown_devices"][0]["address"] == NEIGHBOUR
    assert not gw.notifier.sent and gw.store.list_cooks() == []  # no cook, no alert, nothing stored


async def test_register_rename_remove(make_gateway):
    mono = Clock()
    gw = make_gateway(mono=mono, devices=(("Smoker", ADDR),))
    gw.on_frame(ADDR2, frame(150.0), -70)
    assert gw.state()["unknown_devices"]
    kettle = gw.register(ADDR2.lower(), "  Kettle ")
    assert kettle.name == "Kettle" and gw.state()["unknown_devices"] == []
    s = {d["name"]: d for d in gw.state()["devices"]}
    assert (s["Kettle"]["source"], s["Kettle"]["removable"]) == ("page", True)
    assert (s["Smoker"]["source"], s["Smoker"]["removable"]) == ("config", False)
    gw.on_frame(ADDR2, frame(150.0), -70)
    assert dev(gw, DEV2).tracker.active  # now used

    # Two thermometers: notifications now name them.
    dev(gw, DEV2).set_probe_alert(1, "target", 100)
    assert gw.notifier.sent[-1].title == "Kettle · Probe 1 reached 100 °C"

    gw.rename_device(DEV2, "Weber")
    gw.rename_device(DEV, "Big Green Egg")  # config ones can be renamed on the page too
    assert {d.name for d in gw.devices.values()} == {"Weber", "Big Green Egg"}
    with pytest.raises(ValueError, match="already exists"):
        gw.rename_device(DEV2, "big green egg")

    with pytest.raises(Conflict, match="End the cook on Weber first"):
        gw.unregister(DEV2)
    cook = dev(gw, DEV2).cook_id
    dev(gw, DEV2).end_cook("manual")
    gw.unregister(DEV2)
    assert list(gw.devices) == [DEV]
    with pytest.raises(Conflict, match="config.toml"):
        gw.unregister(DEV)
    # Its history keeps its name.
    assert gw.cook_summary(gw.store.get_cook(cook))["device_name"] == "Weber"
    # One thermometer left: titles no longer carry a thermometer name.
    dev(gw).set_probe_alert(1, "target", 10)
    gw.on_frame(ADDR, frame(20.0), -60)
    assert gw.notifier.sent[-1].title == "Probe 1 reached 10 °C"
    # Removed thermometer is ignored again.
    gw.on_frame(ADDR2, frame(150.0), -70)
    assert DEV2 not in gw.devices and gw.unknown


@pytest.mark.parametrize("address, name, message", [
    ("nonsense", "X", "address"), (123, "X", "address"), (ADDR, "X", "already registered"),
    (ADDR2, "", "1 to 24"), (ADDR2, "smoker", "already exists"), (ADDR2, 5, "text"),
])
async def test_register_validation(make_gateway, address, name, message):
    gw = make_gateway(devices=(("Smoker", ADDR),))
    with pytest.raises(ValueError, match=message):
        gw.register(address, name)


async def test_registration_persists_and_blocks_auto_adopt(make_gateway, tmp_path):
    path = str(tmp_path / "reg.db")
    gw = make_gateway(path=path, devices=())
    gw.on_frame(ADDR, frame(50.0), -60)  # fresh install: first one heard is adopted
    assert gw.state()["auto_lock"] is False
    gw.on_frame(ADDR2, frame(50.0), -60)  # a second one is NOT adopted
    assert list(gw.devices) == [DEV]
    gw.rename_device(DEV, "Smoker")
    gw.store.close()
    gw2 = make_gateway(path=path, devices=())
    assert [(d.name, d.address) for d in gw2.devices.values()] == [("Smoker", ADDR)]
    gw2.on_frame(ADDR2, frame(50.0), -60)
    assert list(gw2.devices) == [DEV]


async def test_old_locked_thermometer_becomes_registered(make_gateway, tmp_path):
    path = str(tmp_path / "old.db")
    store = Store(path)
    store.set_setting("locked_address", ADDR)
    store.set_setting("device:aabbccddeeff:probe_names", ["Pit", "Meat", "P3", "P4"])
    store.close()
    gw = make_gateway(path=path, devices=())
    assert gw.state()["auto_lock"] is False
    [d] = gw.state()["devices"]
    assert (d["name"], d["address"], d["source"]) == ("Thermometer", ADDR, "page")
    assert d["probes"][0]["name"] == "Pit"
    gw.on_frame(ADDR2, frame(50.0), -60)
    assert len(gw.devices) == 1  # a neighbour can no longer be adopted


async def test_cook_of_a_thermometer_no_longer_registered_is_ended(make_gateway, tmp_path):
    path = str(tmp_path / "orphan.db")
    gw = make_gateway(path=path, devices=(("Smoker", ADDR), ("Kettle", ADDR2)))
    gw.on_frame(ADDR2, frame(50.0), -60)
    cook = dev(gw, DEV2).cook_id
    gw.store.close()
    gw2 = make_gateway(path=path, devices=(("Smoker", ADDR),))  # Kettle taken out of config.toml
    assert gw2.store.get_cook(cook)["end_reason"] == "removed"


async def test_registration_api(aiohttp_client, make_gateway):
    gw = make_gateway(devices=(("Smoker", ADDR),))
    client = await aiohttp_client(make_app(gw))
    gw.on_frame(NEIGHBOUR, frame(50.0), -80)
    resp = await client.post("/api/devices", json={"address": NEIGHBOUR, "name": "Kettle"}, headers=H)
    body = await resp.json()
    assert resp.status == 200 and body["device"] == {"id": "deadbeef0099", "name": "Kettle", "address": NEIGHBOUR}
    assert (await client.post("/api/devices", json={"address": NEIGHBOUR, "name": "X"}, headers=H)).status == 400
    assert (await client.post("/api/devices", json={"address": NEIGHBOUR, "name": "X"})).status == 403
    resp = await client.post("/api/devices/deadbeef0099", json={"name": "Weber"}, headers=H)
    assert resp.status == 200
    assert (await client.post("/api/devices/deadbeef0099", json={"name": ""}, headers=H)).status == 400
    assert (await client.delete(f"/api/devices/{DEV}", headers=H)).status == 409
    assert (await client.delete("/api/devices/nope", headers=H)).status == 404
    assert (await client.delete("/api/devices/deadbeef0099", headers=H)).status == 200
    state = await (await client.get("/api/state")).json()
    assert [d["name"] for d in state["devices"]] == ["Smoker"]
