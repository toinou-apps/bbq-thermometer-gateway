import pytest

from bbq.presets import DEFAULT_PRESETS, Presets
from bbq.store import Store
from bbq.web import make_app
from conftest import ADDR, DEV, dev, frame

H = {"X-BBQ": "1"}


@pytest.fixture
def presets():
    return Presets(Store(":memory:"))


def names(p):
    return [x["name"] for x in p.list()]


def test_defaults_seeded_once(tmp_path):
    store = Store(str(tmp_path / "db"))
    p = Presets(store)
    assert names(p) == ["Chicken", "Meat", "BBQ smoke"]
    chicken = p.list()[0]
    assert chicken["mode"] == "target" and chicken["target"] == 75.0
    smoke = p.list()[2]
    assert (smoke["mode"], smoke["low"], smoke["high"]) == ("range", 100.0, 150.0)
    p.delete(chicken["id"])
    # Deleting everything must not bring the defaults back on restart.
    for item in p.list():
        p.delete(item["id"])
    assert Presets(store).list() == []
    assert len(DEFAULT_PRESETS) == 3


def test_create_edit_rename_duplicate_delete(presets):
    pork = presets.create("Pulled pork", "target", 95)
    assert pork["id"] and pork["target"] == 95 and pork["low"] is None

    renamed = presets.update(pork["id"], name="  Pork   shoulder ")
    assert renamed["name"] == "Pork shoulder" and renamed["target"] == 95

    edited = presets.update(pork["id"], values=("range", None, 90, 96))
    assert (edited["mode"], edited["target"], edited["low"], edited["high"]) == ("range", None, 90, 96)

    copy = presets.duplicate(pork["id"])
    assert copy["name"] == "Pork shoulder (copy)" and copy["id"] != pork["id"]
    assert copy["low"] == 90
    copy2 = presets.duplicate(pork["id"])
    assert copy2["name"] == "Pork shoulder (copy 2)"
    # Copy sits right after its original.
    assert names(presets)[3:6] == ["Pork shoulder", "Pork shoulder (copy 2)",
                                   "Pork shoulder (copy)"]

    presets.delete(copy["id"])
    assert "Pork shoulder (copy)" not in names(presets)
    with pytest.raises(KeyError):
        presets.delete(copy["id"])


def test_long_name_duplicate_fits(presets):
    long = presets.create("x" * 24, "target", 60)
    assert len(presets.duplicate(long["id"])["name"]) <= 24


@pytest.mark.parametrize("args, message", [
    (("", "target", 70), "1 to 24"),
    (("y" * 25, "target", 70), "1 to 24"),
    (("Chicken", "target", 70), "already exists"),
    (("chicken", "target", 70), "already exists"),
    (("Empty", "off"), "either a target or a range"),
    (("No target", "target"), "needs a target"),
    (("Bad range", "range", None, 150, 100), "minimum must be below"),
    (("Hot", "target", 900), "between"),
    ((5, "target", 70), "must be text"),
])
def test_validation(presets, args, message):
    with pytest.raises(ValueError, match=message):
        presets.create(*args)


def test_rename_to_existing_name_rejected(presets):
    meat = [p for p in presets.list() if p["name"] == "Meat"][0]
    with pytest.raises(ValueError, match="already exists"):
        presets.update(meat["id"], name="CHICKEN")
    presets.update(meat["id"], name="meat")  # changing only its own case is fine


# --- through the gateway / API -------------------------------------------------

@pytest.fixture
async def client(aiohttp_client, make_gateway):
    gw = make_gateway()
    c = await aiohttp_client(make_app(gw))
    c.gw = gw
    return c


async def test_api_crud_and_apply(client):
    gw = client.gw
    state = await (await client.get("/api/state")).json()
    assert [p["name"] for p in state["presets"]] == ["Chicken", "Meat", "BBQ smoke"]

    resp = await client.post("/api/presets", json={"name": "Brisket", "mode": "target", "target": 93}, headers=H)
    brisket = (await resp.json())["preset"]
    resp = await client.post(f"/api/presets/{brisket['id']}/duplicate", headers=H)
    copy = (await resp.json())["preset"]
    resp = await client.post(f"/api/presets/{copy['id']}", json={"name": "Brisket flat", "mode": "target",
                                                                  "target": 90}, headers=H)
    assert (await resp.json())["preset"]["target"] == 90
    resp = await client.delete(f"/api/presets/{copy['id']}", headers=H)
    assert resp.status == 200
    listed = (await (await client.get("/api/presets")).json())["presets"]
    assert [p["name"] for p in listed] == ["Chicken", "Meat", "BBQ smoke", "Brisket"]

    smoke = listed[2]
    resp = await client.post(f"/api/devices/{DEV}/probes/1/preset", json={"preset_id": smoke["id"]}, headers=H)
    assert resp.status == 200
    resp = await client.post(f"/api/devices/{DEV}/probes/2/preset", json={"preset_id": brisket["id"], "rename": False},
                             headers=H)
    assert resp.status == 200
    state = await (await client.get("/api/state")).json()
    p1, p2 = state["devices"][0]["probes"][0], state["devices"][0]["probes"][1]
    assert (p1["name"], p1["mode"], p1["low"], p1["high"], p1["preset_id"]) == \
        ("BBQ smoke", "range", 100.0, 150.0, smoke["id"])
    assert (p2["name"], p2["mode"], p2["target"], p2["preset_id"]) == ("Probe 2", "target", 93.0, brisket["id"])

    # Editing the preset afterwards does not change the probe (copy semantics).
    await client.post(f"/api/presets/{brisket['id']}", json={"mode": "target", "target": 96}, headers=H)
    assert dev(gw).alerts.probes[1].target == 93.0
    # Manual edit of the probe detaches it from the preset.
    await client.post(f"/api/devices/{DEV}/probes/2", json={"mode": "target", "target": 94}, headers=H)
    assert dev(gw).alerts.probes[1].preset_id is None

    # Applying a preset during a cook alerts straight away if already past it.
    gw.on_frame(ADDR, frame(120.0, 80.0), -60)
    chicken = listed[0]
    await client.post(f"/api/devices/{DEV}/probes/2/preset", json={"preset_id": chicken["id"]}, headers=H)
    gw.on_frame(ADDR, frame(120.0, 76.0), -60)
    assert gw.notifier.sent[-1].title == "Chicken reached 75 °C"


async def test_api_errors(client):
    assert (await client.delete("/api/presets/abc")).status == 403  # no X-BBQ header
    assert (await client.delete("/api/presets/nope", headers=H)).status == 404
    assert (await client.post("/api/presets/nope", json={"name": "x"}, headers=H)).status == 404
    assert (await client.post("/api/presets/nope/duplicate", headers=H)).status == 404
    assert (await client.post(f"/api/devices/{DEV}/probes/1/preset", json={"preset_id": "nope"}, headers=H)).status == 404
    assert (await client.post(f"/api/devices/{DEV}/probes/1/preset", json={}, headers=H)).status == 400
    preset_id = client.gw.presets.list()[0]["id"]
    assert (await client.post(f"/api/devices/{DEV}/probes/1/preset", json={"preset_id": preset_id, "rename": "yes"},
                              headers=H)).status == 400
    assert (await client.post(f"/api/devices/{DEV}/probes/9/preset", json={"preset_id": preset_id}, headers=H)).status == 400
    resp = await client.post("/api/presets", json={"name": "Chicken", "mode": "target", "target": 70}, headers=H)
    assert resp.status == 400 and "already exists" in (await resp.json())["error"]


async def test_presets_persist(make_gateway, tmp_path):
    path = str(tmp_path / "p.db")
    gw = make_gateway(path=path)
    gw.presets.create("Lamb", "target", 63)
    gw.store.close()
    assert "Lamb" in [p["name"] for p in make_gateway(path=path).presets.list()]
