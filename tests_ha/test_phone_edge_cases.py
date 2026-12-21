"""Edge cases of the ready-made phone notifications (phone.py) and the options flow.

Tests named test_bug_* fail on purpose: each shows a confirmed defect.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import Event, HomeAssistant, ServiceCall
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from homeassistant.util.ulid import ulid_now

from pytest_homeassistant.common import MockConfigEntry, async_fire_time_changed, async_mock_service

from custom_components.bbq_thermometer import DATA
from custom_components.bbq_thermometer.const import DOMAIN
from custom_components.bbq_thermometer.core.alerts import P_HIGH, P_MAX, AlertEngine
from custom_components.bbq_thermometer.core.config import Config
from custom_components.bbq_thermometer.core.models import Notice
from custom_components.bbq_thermometer.phone import (
    ACTION_EVENT,
    CONF_NOTIFY,
    action_id,
    build_message,
    parse_action,
)

from .conftest import ADDRESS, ADDRESS_2, inject

ENTRY = ulid_now()  # what Home Assistant gives a config entry: 26 upper-case base32 characters
NAMES = ["Brisket", "Ribs", "Probe 3", "Probe 4"]


# --- every notice the engine can produce -----------------------------------------------------


def _engine(label: str = "") -> AlertEngine:
    # As the integration builds it: public_url "" (runtime.build_config), a per-device API path.
    cfg = Config()
    cfg.web.public_url = ""
    return AlertEngine(cfg.alerts, cfg.cook, list(NAMES), cfg.web.public_url,
                       label=label, device_path="/devices/aabbccddee01")


def _all_notices() -> dict[str, Notice]:
    """One of each notice kind, produced by the real (copied) engine."""
    out: dict[str, Notice] = {}
    e = _engine()
    e.configure(1, "target", 60.0)
    e.configure(2, "range", None, 100.0, 120.0)
    e.configure(3, "target", 90.0)

    def keep(notices: list[Notice], tag: str = "") -> None:
        for n in notices:
            out[tag or (n.key + ("" if n.event or not n.key.startswith("target") else "#reminder"))] = n

    keep(e.on_reading(0.0, (65.0, 110.0, None, None), True))  # target:1
    keep(e.tick(e.cfg.repeat_minutes * 60 + 1, cook_active=True, lost_contact=False))  # reminder
    # range: too high for the grace period, then back in range
    t = 200.0
    while t <= 200.0 + e.cfg.pit_grace_seconds + 10:  # continuous readings, as the grace period needs
        keep(e.on_reading(t, (65.0, 130.0, None, None), True), "range:2#high")
        t += 5
    keep(e.on_reading(600.0, (65.0, 110.0, None, None), True), "range:2#back")
    # heads-up and drop on probe 3
    keep(e.on_trends(700.0, [None, None, {"value": 80.0, "eta_seconds": 300, "rate": 2.0, "recent_rate": 2.0,
                                          "drop_peak": 80.0}, None], True))
    e.on_trends(800.0, [None, None, {"value": 70.0, "eta_seconds": None, "rate": -1.0, "recent_rate": -1.0,
                                     "drop_peak": 80.0}, None], True)
    keep(e.on_trends(800.0 + e.cfg.drop_grace_seconds + 1,
                     [None, None, {"value": 70.0, "eta_seconds": None, "rate": -1.0, "recent_rate": -1.0,
                                   "drop_peak": 80.0}, None], True))
    keep(e.tick(2000.0, cook_active=True, lost_contact=True))
    keep(e.on_reading(2001.0, (None,) * 4, True))
    return out


def test_engine_produces_every_kind() -> None:
    assert set(_all_notices()) == {"target:1", "target:1#reminder", "range:2#high", "range:2#back",
                                   "heads_up:3", "drop:3", "lost_contact", "contact_restored"}


def test_no_button_is_lost() -> None:
    """Every ntfy button becomes a companion-app action (none dropped, at most Android's 3)."""
    for name, notice in _all_notices().items():
        actions = build_message(notice, ENTRY)["data"].get("actions", [])
        assert len(actions) == len(notice.actions), name
        assert len(actions) <= 3, name
        assert [a["title"] for a in actions] == [b.label for b in notice.actions], name


def test_target_and_reminder_buttons_and_tag() -> None:
    notices = _all_notices()
    first, reminder = build_message(notices["target:1"], ENTRY), build_message(notices["target:1#reminder"], ENTRY)
    for msg in (first, reminder):
        assert [a["action"] for a in msg["data"]["actions"]] == [
            f"BBQ_ACK_{ENTRY}_1", f"BBQ_SNOOZE_{ENTRY}_1", "URI"]
        assert msg["data"]["actions"][1]["title"] == "Snooze 5 min"
        assert msg["data"]["push"] == {"interruption-level": "time-sensitive"}
        assert msg["data"]["priority"] == "high" and msg["data"]["ttl"] == 0
    # The reminder replaces the first notification on the phone.
    assert reminder["data"]["tag"] == first["data"]["tag"]
    assert reminder["title"].startswith("Reminder 1/")


def test_snooze_label_follows_the_setting() -> None:
    e = _engine()
    e.cfg.snooze_minutes = 12.5
    e.configure(1, "target", 60.0)
    notice = e.on_reading(0.0, (65.0, None, None, None), True)[0]
    assert build_message(notice, ENTRY)["data"]["actions"][1]["title"] == "Snooze 12.5 min"


def test_lost_contact_keeps_end_cook_and_restored_is_quiet() -> None:
    notices = _all_notices()
    lost = build_message(notices["lost_contact"], ENTRY)["data"]
    assert lost["actions"][0] == {"action": f"BBQ_END_COOK_{ENTRY}", "title": "End cook"}
    assert lost["actions"][1]["action"] == "URI"
    assert lost["push"] == {"interruption-level": "time-sensitive"}
    restored = build_message(notices["contact_restored"], ENTRY)["data"]
    assert "actions" not in restored and "push" not in restored and "priority" not in restored


def test_open_only_notices_are_high_but_not_time_sensitive() -> None:
    notices = _all_notices()
    for name in ("heads_up:3", "drop:3", "range:2#high"):
        assert notices[name].priority == P_HIGH
        data = build_message(notices[name], ENTRY)["data"]
        assert [a["action"] for a in data["actions"]] == ["URI"], name
        assert data["actions"][0]["uri"] == "/"
        assert "push" not in data and data["priority"] == "high", name


def test_back_in_range_replaces_the_too_high_notification() -> None:
    notices = _all_notices()
    high = build_message(notices["range:2#high"], ENTRY)["data"]
    back = build_message(notices["range:2#back"], ENTRY)["data"]
    assert high["tag"] == back["tag"]
    assert "actions" not in back


def test_tag_fits_ios_collapse_id_limit() -> None:
    """apns-collapse-id is limited to 64 bytes; also with an old uuid4-hex entry id."""
    for entry_id in (ENTRY, "0123456789abcdef0123456789abcdef"):
        for notice in _all_notices().values():
            assert len(build_message(notice, entry_id)["data"]["tag"].encode()) <= 64


def test_priorities_match_the_pi() -> None:
    notices = _all_notices()
    assert notices["target:1"].priority == notices["lost_contact"].priority == P_MAX


# --- parsing the action that comes back --------------------------------------------------------


def test_entry_ids_have_no_underscore() -> None:
    for _ in range(50):
        assert "_" not in ulid_now()


def test_entry_ids_never_cross_match() -> None:
    a, b = ulid_now(), ulid_now()
    for kind, probe in (("ACK", 1), ("SNOOZE", 4), ("END_COOK", None)):
        assert parse_action(action_id(kind, a, probe), a) == (kind, probe)
        assert parse_action(action_id(kind, a, probe), b) is None
    # Even ids with "_" (not made by Home Assistant) stay apart.
    assert parse_action(action_id("ACK", "x_y", 2), "x") is None
    assert parse_action(action_id("ACK", "x", 2), "x_y") is None
    assert parse_action(f"BBQ_END_COOK_{a}_1", a) is None  # END_COOK takes no probe


def test_foreign_actions_are_ignored() -> None:
    for action in ("", "OPEN_DOOR", "BBQ", f"BBQ_ACK_{ENTRY}", f"BBQ_ACK_{ENTRY}_", f"BBQ_ACK_{ENTRY}_-1",
                   f"BBQ_FOO_{ENTRY}_1", f"bbq_ack_{ENTRY}_1"):
        assert parse_action(action, ENTRY) is None, action


async def test_regression_out_of_range_probe_in_action_raises(hass: HomeAssistant, setup) -> None:
    """phone.py:44-46 accepts any digits: probe 9 reaches AlertEngine._index (via Device.ack) and
    raises ValueError inside the event-bus callback. Should be ignored like any unknown action."""
    setup.runtime_data.phone._on_action(Event(ACTION_EVENT, {"action": f"BBQ_ACK_{setup.entry_id}_9"}))


def test_regression_unicode_digit_probe_raises() -> None:
    """phone.py:46: "²".isdigit() is True but int("²") raises ValueError."""
    assert parse_action(f"BBQ_ACK_{ENTRY}_²", ENTRY) is None


# --- in Home Assistant ----------------------------------------------------------------------


async def tick(hass: HomeAssistant, freezer, seconds: float = 1.0) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def set_options(hass: HomeAssistant, entry, phones: list[str]) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "notifications"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_NOTIFY: phones})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def open_timings(hass: HomeAssistant, entry):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    return await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "timings"})


def _defaults(result) -> dict:
    return {key.schema: key.default() for key in result["data_schema"].schema}


@pytest.fixture
async def two(hass: HomeAssistant, setup):
    second = MockConfigEntry(domain=DOMAIN, title="Grill", unique_id=ADDRESS_2, data={CONF_ADDRESS: ADDRESS_2})
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    return setup, second


async def test_two_thermometers_buttons_stay_apart(hass: HomeAssistant, two, freezer) -> None:
    first, second = two
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    await set_options(hass, first, ["mobile_app_phone"])
    await set_options(hass, second, ["mobile_app_phone"])
    for entry in (first, second):
        entry.runtime_data.device.set_probe_alert(1, "target", 60.0)
    inject(hass, (65.0, None, None, None), address=ADDRESS)
    inject(hass, (65.0, None, None, None), address=ADDRESS_2)
    await tick(hass, freezer)
    assert len(calls) == 2
    titles = sorted(c.data["title"] for c in calls)
    assert titles[0].startswith("Grill · ") and titles[1].startswith("Smoker · ")  # labelled when several
    tags = {c.data["data"]["tag"] for c in calls}
    assert tags == {f"bbq_{first.entry_id}_target:1", f"bbq_{second.entry_id}_target:1"}

    hass.bus.async_fire(ACTION_EVENT, {"action": action_id("ACK", second.entry_id, 1)})
    await hass.async_block_till_done()
    assert second.runtime_data.device.alerts.probes[0].acked is True
    assert first.runtime_data.device.alerts.probes[0].acked is False


async def test_ack_and_end_cook_with_nothing_to_do(hass: HomeAssistant, setup, freezer) -> None:
    device = setup.runtime_data.device
    assert not device.tracker.active
    for action in (action_id("ACK", setup.entry_id, 1), action_id("SNOOZE", setup.entry_id, 2),
                   action_id("END_COOK", setup.entry_id, None)):
        hass.bus.async_fire(ACTION_EVENT, {"action": action})
        await hass.async_block_till_done()
    assert not device.tracker.active
    assert device.alerts.probes[0].acked is False


async def test_actions_from_elsewhere_are_ignored(hass: HomeAssistant, setup, freezer) -> None:
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    device = setup.runtime_data.device
    assert device.tracker.active
    for data in ({}, {"action": None}, {"action": 42}, {"action": "OPEN_GARAGE"},
                 {"action": action_id("END_COOK", ulid_now(), None)}):
        hass.bus.async_fire(ACTION_EVENT, data)
        await hass.async_block_till_done()
    assert device.tracker.active


async def test_failing_phone_does_not_stop_the_others(hass: HomeAssistant, setup, freezer, caplog) -> None:
    async def broken(call: ServiceCall) -> None:
        raise HomeAssistantError("not connected to local push notifications")

    hass.services.async_register("notify", "mobile_app_broken", broken)
    calls = async_mock_service(hass, "notify", "mobile_app_ok")
    await set_options(hass, setup, ["mobile_app_broken", "mobile_app_ok"])
    setup.runtime_data.device.set_probe_alert(1, "target", 60.0)
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    assert len(calls) == 1
    assert "Could not send a notification through notify.mobile_app_broken" in caplog.text


async def test_phone_change_applies_without_reload(hass: HomeAssistant, setup, freezer) -> None:
    thermometer = setup.runtime_data
    old = async_mock_service(hass, "notify", "mobile_app_old")
    new = async_mock_service(hass, "notify", "mobile_app_new")
    await set_options(hass, setup, ["mobile_app_old"])
    await set_options(hass, setup, ["mobile_app_new"])
    assert setup.runtime_data is thermometer  # not reloaded
    thermometer.device.set_probe_alert(1, "target", 60.0)
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    assert old == [] and len(new) == 1


async def test_unloaded_thermometer_ignores_buttons(hass: HomeAssistant, setup, freezer) -> None:
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    device = setup.runtime_data.device
    assert await hass.config_entries.async_unload(setup.entry_id)
    await hass.async_block_till_done()
    hass.bus.async_fire(ACTION_EVENT, {"action": action_id("END_COOK", setup.entry_id, None)})
    await hass.async_block_till_done()
    assert device.tracker.active  # the stopped thermometer's listener is gone


async def test_fahrenheit_text_for_every_thermometer(hass: HomeAssistant, two, freezer) -> None:
    from homeassistant.util.unit_system import METRIC_SYSTEM, US_CUSTOMARY_SYSTEM  # noqa: PLC0415

    first, second = two
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    await set_options(hass, first, ["mobile_app_phone"])
    await set_options(hass, second, ["mobile_app_phone"])
    hass.config.units = US_CUSTOMARY_SYSTEM
    await tick(hass, freezer)  # units are picked up on the next tick
    for entry in (first, second):
        entry.runtime_data.device.set_probe_alert(1, "target", 60.0)
    inject(hass, (65.0, None, None, None), address=ADDRESS)
    inject(hass, (65.0, None, None, None), address=ADDRESS_2)
    await tick(hass, freezer)
    assert len(calls) == 2 and all("°F" in c.data["title"] for c in calls)
    assert first.runtime_data.cfg is second.runtime_data.cfg is hass.data[DATA].cfg

    hass.config.units = METRIC_SYSTEM
    await tick(hass, freezer)
    assert hass.data[DATA].cfg.alerts.units == "C"


async def test_heads_up_drop_and_lost_contact_reach_the_phone(hass: HomeAssistant, setup, freezer) -> None:
    calls = async_mock_service(hass, "notify", "mobile_app_phone")
    await set_options(hass, setup, ["mobile_app_phone"])
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    # Nothing heard for longer than lost_contact_minutes: lost contact, with End cook.
    for _ in range(int(hass.data[DATA].cfg.cook.lost_contact_minutes * 60 / 30) + 2):
        await tick(hass, freezer, 30)
    lost = [c for c in calls if c.data["data"]["tag"].endswith("_lost_contact")]
    assert len(lost) == 1
    assert lost[0].data["data"]["actions"][0]["action"] == f"BBQ_END_COOK_{setup.entry_id}"
    inject(hass, (65.0, None, None, None))
    await tick(hass, freezer)
    # "Contact restored" replaces the "Lost contact" notification (same tag).
    restored = [c for c in calls if c.data["title"].startswith("Contact with")]
    assert restored and restored[-1].data["data"]["tag"].endswith("_lost_contact")


# --- options flow -----------------------------------------------------------------------------


async def test_timings_unchanged_submit_saves_nothing(hass: HomeAssistant, setup) -> None:
    hass.config_entries.async_update_entry(setup, options={CONF_NOTIFY: ["mobile_app_phone"]})
    result = await open_timings(hass, setup)
    result = await hass.config_entries.options.async_configure(result["flow_id"], _defaults(result))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.data[DATA].settings.overrides == {}
    assert setup.options == {CONF_NOTIFY: ["mobile_app_phone"]}  # phones kept


async def test_timings_whole_numbers_stay_int(hass: HomeAssistant, setup) -> None:
    result = await open_timings(hass, setup)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_defaults(result), "max_repeats": 3, "range_grace_seconds": 60})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    cfg = hass.data[DATA].cfg
    assert cfg.alerts.max_repeats == 3 and type(cfg.alerts.max_repeats) is int
    assert type(cfg.alerts.pit_grace_seconds) is int
    assert type(hass.data[DATA].store.get_setting("settings")["max_repeats"]) is int


async def test_timings_fraction_for_whole_number_is_an_error(hass: HomeAssistant, setup) -> None:
    result = await open_timings(hass, setup)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**_defaults(result), "max_repeats": 2.5})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_setting"}
    assert hass.data[DATA].cfg.alerts.max_repeats == 15  # nothing applied


async def test_timings_out_of_limits_rejected_by_schema(hass: HomeAssistant, setup) -> None:
    result = await open_timings(hass, setup)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**_defaults(result), "snooze_minutes": 500})


async def test_timings_apply_to_every_thermometer(hass: HomeAssistant, two) -> None:
    first, second = two
    result = await open_timings(hass, second)
    await hass.config_entries.options.async_configure(result["flow_id"], {**_defaults(result), "snooze_minutes": 9})
    assert first.runtime_data.device.alerts.cfg.snooze_minutes == 9
    assert second.runtime_data.device.alerts.cfg.snooze_minutes == 9


async def test_timings_without_a_loaded_thermometer_abort(hass: HomeAssistant, entry) -> None:
    assert DATA not in hass.data
    result = await open_timings(hass, entry)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "not_loaded"


async def test_phone_that_disappeared_can_still_be_removed(hass: HomeAssistant, setup) -> None:
    async_mock_service(hass, "notify", "mobile_app_new")
    hass.config_entries.async_update_entry(setup, options={CONF_NOTIFY: ["mobile_app_gone"]})
    result = await hass.config_entries.options.async_init(setup.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "notifications"})
    selector = result["data_schema"].schema[CONF_NOTIFY]
    assert selector.config["options"] == ["mobile_app_gone", "mobile_app_new"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_NOTIFY: []})
    assert setup.options[CONF_NOTIFY] == []


async def test_regression_omitted_phone_field_clears_the_phones(hass: HomeAssistant, setup) -> None:
    """The field uses a suggested value, not a default: a submission without the key (what HA's
    frontend may send for an emptied optional field) clears the phones instead of keeping them."""
    async_mock_service(hass, "notify", "mobile_app_phone")
    hass.config_entries.async_update_entry(setup, options={CONF_NOTIFY: ["mobile_app_phone"]})
    result = await hass.config_entries.options.async_init(setup.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "notifications"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert setup.options[CONF_NOTIFY] == []
