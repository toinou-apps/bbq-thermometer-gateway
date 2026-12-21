"""Phone notifications: the Pi's notices as companion app messages, and their buttons."""

from __future__ import annotations

from custom_components.bbq_thermometer.core.alerts import AlertEngine
from custom_components.bbq_thermometer.core.config import Config
from custom_components.bbq_thermometer.core.models import Action, Notice
from custom_components.bbq_thermometer.phone import action_id, build_message, parse_action

ENTRY = "01JABCDEF"


def _target_notice() -> Notice:
    """A real 'target reached' notice from the copied engine, with the buttons it builds."""
    cfg = Config()
    engine = AlertEngine(cfg.alerts, cfg.cook, ["Brisket", "Ribs", "Probe 3", "Probe 4"], "", device_path="/devices/AA")
    engine.configure(2, mode="target", target=60.0)
    notices = engine.on_reading(1000.0, (None, 65.0, None, None), True)
    return next(n for n in notices if n.key == "target:2")


def test_target_reached_buttons() -> None:
    msg = build_message(_target_notice(), ENTRY)
    actions = msg["data"]["actions"]
    assert [a["action"] for a in actions] == [f"BBQ_ACK_{ENTRY}_2", f"BBQ_SNOOZE_{ENTRY}_2", "URI"]
    assert actions[1]["title"].startswith("Snooze")
    assert msg["data"]["tag"] == f"bbq_{ENTRY}_target:2"
    assert msg["data"]["push"] == {"interruption-level": "time-sensitive"}
    assert msg["title"] == "Ribs reached 60 °C"


def test_lost_contact_end_cook_button() -> None:
    notice = Notice(key="lost_contact", title="Lost contact", message="m", priority=5,
                    actions=(Action("http", "End cook", "/api/devices/AA/cook/end"),
                             Action("view", "Open", "/", clear=False)))
    actions = build_message(notice, ENTRY)["data"]["actions"]
    assert actions[0] == {"action": f"BBQ_END_COOK_{ENTRY}", "title": "End cook"}


def test_quiet_notice_has_no_actions_or_priority() -> None:
    data = build_message(Notice(key="contact_restored", title="t", message="m", priority=3), ENTRY)["data"]
    assert "actions" not in data and "push" not in data and "priority" not in data


def test_parse_action() -> None:
    assert parse_action(action_id("ACK", ENTRY, 3), ENTRY) == ("ACK", 3)
    assert parse_action(action_id("SNOOZE", ENTRY, 1), ENTRY) == ("SNOOZE", 1)
    assert parse_action(action_id("END_COOK", ENTRY, None), ENTRY) == ("END_COOK", None)
    assert parse_action(action_id("ACK", "OTHER", 3), ENTRY) is None
    assert parse_action(f"BBQ_ACK_{ENTRY}_x", ENTRY) is None
    assert parse_action("SOMETHING_ELSE", ENTRY) is None
