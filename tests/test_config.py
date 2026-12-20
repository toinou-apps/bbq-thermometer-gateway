import pytest

from bbq.config import Config, ConfigError, load, parse


def test_defaults():
    cfg = Config()
    assert cfg.web.port == 8080
    assert cfg.cook.lost_contact_minutes == 5
    assert not cfg.ntfy.enabled
    assert not cfg.healthchecks.enabled
    assert cfg.probe_names == ["Probe 1", "Probe 2", "Probe 3", "Probe 4"]


def test_parse_full(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text(
        """
[thermometer]
address = "aa:bb:cc:dd:ee:ff"
[web]
public_url = "http://bbq-pi.tail1234.ts.net:8080/"
port = 9000
[cook]
lost_contact_minutes = 3
[ntfy]
topic = "bbq-abcDEF123_-"
[healthchecks]
ping_url = "https://hc-ping.com/7918b17b-a745-4db1-8575-9d2e07c97f79"
api_key = "k"
[probes]
names = ["Pit", "Brisket", "P3", "P4"]
"""
    )
    cfg = load(path)
    assert cfg.thermometer.address == "AA:BB:CC:DD:EE:FF"
    assert cfg.web.public_url == "http://bbq-pi.tail1234.ts.net:8080"
    assert cfg.web.port == 9000
    assert cfg.cook.lost_contact_minutes == 3.0 and isinstance(cfg.cook.lost_contact_minutes, float)
    assert cfg.ntfy.enabled
    assert cfg.healthchecks.check_uuid == "7918b17b-a745-4db1-8575-9d2e07c97f79"
    assert cfg.probe_names[0] == "Pit"


@pytest.mark.parametrize(
    "data, message",
    [
        ({"bogus": {}}, "unknown section"),
        ({"web": {"nope": 1}}, "unknown key"),
        ({"web": {"port": "8080"}}, "must be int"),
        ({"web": {"port": 80.5}}, "must be int"),
        ({"web": {"port": True}}, "must be int"),
        ({"cook": {"lost_contact_minutes": "5"}}, "must be float"),
        ({"ntfy": {"topic": "has space"}}, "topic"),
        ({"healthchecks": {"ping_url": "https://hc-ping.com/slug-only", "api_key": "k"}}, "UUID"),
        ({"probes": {"names": ["a"]}}, "4 strings"),
        ({"storage": {"sample_seconds": 0}}, "sample_seconds"),
        ({"web": 1}, "must be a table"),
        ({"probes": 1}, "must be a table"),
        ({"web": {"allowed_hosts": "grill.lan"}}, "must be list"),
        ({"web": {"allowed_hosts": [1]}}, "must be list"),
        ({"thermometers": [{"name": "A"}]}, "address is required"),
        ({"thermometers": [{"address": "AA"}]}, "name must be"),
        ({"thermometers": [{"name": "x" * 25, "address": "AA"}]}, "name must be"),
        ({"thermometers": [{"name": "A", "address": "aa"}, {"name": "B", "address": "AA"}]}, "listed twice"),
        ({"thermometers": [{"name": "Smoker", "address": "1"}, {"name": "smoker", "address": "2"}]}, "used twice"),
        ({"thermometers": [{"name": "A", "address": "1", "colour": "red"}]}, "unknown key"),
        ({"thermometers": {"name": "A"}}, "must be tables"),
        ({"thermometer": {"address": "AA"}, "thermometers": [{"name": "A", "address": "BB"}]}, "not both"),
        ({"thermometers": [{"name": f"T{i}", "address": str(i)} for i in range(9)]}, "at most 8"),
    ],
)
def test_invalid(data, message):
    with pytest.raises(ConfigError, match=message):
        parse(data)


def test_thermometers(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("""
[[thermometers]]
name = "Smoker"
address = "aa:bb:cc:dd:ee:ff"

[[thermometers]]
name = "  Kettle   grill "
address = "11:22:33:44:55:66"
""")
    cfg = load(path)
    assert [(d.name, d.address) for d in cfg.devices] == [("Smoker", "AA:BB:CC:DD:EE:FF"),
                                                          ("Kettle grill", "11:22:33:44:55:66")]


def test_legacy_single_address_becomes_one_thermometer():
    cfg = parse({"thermometer": {"address": "aa:bb:cc:dd:ee:ff"}})
    assert [(d.name, d.address) for d in cfg.devices] == [("Thermometer", "AA:BB:CC:DD:EE:FF")]


def test_allowed_hosts():
    assert parse({"web": {"allowed_hosts": ["grill.lan"]}}).web.allowed_hosts == ["grill.lan"]


def test_fractional_minutes_accepted():
    assert parse({"alerts": {"snooze_minutes": 2.5}}).alerts.snooze_minutes == 2.5


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load(tmp_path / "missing.toml")


def test_bad_toml(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("[web\n")
    with pytest.raises(ConfigError):
        load(path)


@pytest.mark.parametrize("alerts", [
    {"drop_c": 0.0}, {"drop_c": -1.0}, {"drop_minutes": 0.0}, {"drop_grace_seconds": -5},
    {"trend_window_minutes": 0.0}, {"trend_min_minutes": 0.0}, {"trend_window_minutes": 6.0},
    {"heads_up_minutes": -1.0}, {"pit_grace_seconds": -1}, {"drop_c": float("inf")},
])
def test_invalid_alert_timings_in_config(alerts):
    # Review H2: these were silently accepted and caused false or missing alerts.
    with pytest.raises(ConfigError):
        parse({"alerts": alerts})


def test_units_from_config():
    from bbq.config import ConfigError, parse
    assert parse({}).alerts.units == "C"
    assert parse({"alerts": {"units": "f"}}).alerts.units == "F"
    with pytest.raises(ConfigError, match="units"):
        parse({"alerts": {"units": "K"}})
