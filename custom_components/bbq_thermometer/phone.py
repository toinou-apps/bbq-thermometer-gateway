"""Ready-made phone notifications: the Pi's ntfy alerts, sent through Home Assistant's notify services.

The alert engine's notices carry ntfy buttons whose URLs point at the Pi's
API. Here each button becomes a Home Assistant companion app action, matched
by what the URL asks for (".../ack", ".../snooze", ".../cook/end"); pressing
it on the phone comes back as a ``mobile_app_notification_action`` event and
calls the same method the Pi's API would. "Open" buttons open Home Assistant.

Only the notify services chosen in the integration's options are used (none
by default): people who build their own automations from the event entities
get no second notification.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from homeassistant.core import Event, HomeAssistant, callback

from homeassistant.exceptions import HomeAssistantError

from .core import PROBE_COUNT
from .core.alerts import P_HIGH, P_MAX
from .core.models import Notice

if TYPE_CHECKING:
    from .runtime import BBQThermometer

_LOGGER = logging.getLogger(__name__)

CONF_NOTIFY = "notify_services"
ACTION_EVENT = "mobile_app_notification_action"
ACTION_PREFIX = "BBQ"
OPEN_URI = "/"  # the panel's path once it exists; Home Assistant's start page until then

# What the Pi's API URL ends with -> action kind (and whether it is per probe).
_KINDS = (("/ack", "ACK", True), ("/snooze", "SNOOZE", True), ("/cook/end", "END_COOK", False))


def action_id(kind: str, entry_id: str, probe: int | None) -> str:
    return f"{ACTION_PREFIX}_{kind}_{entry_id}" + (f"_{probe}" if probe else "")


def parse_action(action: str, entry_id: str) -> tuple[str, int | None] | None:
    """"BBQ_ACK_<entry>_2" -> ("ACK", 2) when it is for this entry, else None."""
    for _, kind, per_probe in _KINDS:
        base = f"{ACTION_PREFIX}_{kind}_{entry_id}"
        if per_probe and action.startswith(base + "_"):
            probe = action[len(base) + 1:]
            ok = probe.isascii() and probe.isdigit() and 1 <= int(probe) <= PROBE_COUNT
            return (kind, int(probe)) if ok else None
        if not per_probe and action == base:
            return kind, None
    return None


def _probe_of(notice: Notice) -> int | None:
    _, _, rest = notice.key.partition(":")
    return int(rest) if rest.isdigit() else None


def notice_tag(entry_id: str, key: str) -> str:
    # "Contact restored" replaces the "Lost contact" notification instead of adding one.
    if key == "contact_restored":
        key = "lost_contact"
    return f"bbq_{entry_id}_{key}"


def build_message(notice: Notice, entry_id: str) -> dict[str, Any]:
    """The notify service data for one notice (companion app format, iOS and Android)."""
    probe = _probe_of(notice)
    actions: list[dict[str, str]] = []
    for button in notice.actions:
        if button.kind == "view":
            actions.append({"action": "URI", "title": button.label, "uri": OPEN_URI})
            continue
        for suffix, kind, per_probe in _KINDS:
            if button.url.endswith(suffix):
                actions.append({"action": action_id(kind, entry_id, probe if per_probe else None),
                                "title": button.label})
                break
    data: dict[str, Any] = {
        # A reminder replaces the notification it repeats instead of piling up.
        "tag": notice_tag(entry_id, notice.key),
        "group": "bbq_thermometer",
        "url": OPEN_URI,  # iOS: tapping the notification
        "clickAction": OPEN_URI,  # Android
    }
    if actions:
        data["actions"] = actions
    if notice.priority >= P_MAX:
        data["push"] = {"interruption-level": "time-sensitive"}
        data["ttl"] = 0
        data["priority"] = "high"
    elif notice.priority >= P_HIGH:
        data["ttl"] = 0
        data["priority"] = "high"
    return {"title": notice.title, "message": notice.message, "data": data}


class PhoneNotifier:
    """Sends one thermometer's notices to the chosen notify services, and handles the buttons."""

    def __init__(self, hass: HomeAssistant, thermometer: BBQThermometer) -> None:
        self.hass = hass
        self.thermometer = thermometer
        self._unsub = None
        self._shown: set[str] = set()  # tags sent and not cleared yet

    @property
    def services(self) -> list[str]:
        return list(self.thermometer.entry.options.get(CONF_NOTIFY, []))

    @callback
    def async_start(self) -> None:
        self._unsub = self.hass.bus.async_listen(ACTION_EVENT, self._on_action)

    @callback
    def async_stop(self) -> None:
        if self._unsub:
            self._unsub()
            self._unsub = None
        self._shown: set[str] = set()  # tags sent and not cleared yet

    @callback
    def send(self, notice: Notice) -> None:
        services = self.services
        if not services:
            return
        message = build_message(notice, self.thermometer.entry.entry_id)
        self._shown.add(message["data"]["tag"])
        self._send_all(services, message)

    @callback
    def clear(self, key: str | None = None) -> None:
        """Take a notification off the phones once it is dealt with (acknowledged,
        snoozed, the cook ended), wherever that was done: HA, the page or another phone.
        key None clears every notification of this thermometer."""
        entry_id = self.thermometer.entry.entry_id
        tags = set(self._shown) if key is None else {notice_tag(entry_id, key)} & self._shown
        services = self.services
        for tag in tags:
            self._shown.discard(tag)
            if services:
                self._send_all(services, {"message": "clear_notification", "data": {"tag": tag}})

    @callback
    def clear_all_but(self, key: str) -> None:
        keep = notice_tag(self.thermometer.entry.entry_id, key)
        for tag in list(self._shown - {keep}):
            self._shown.discard(tag)
            if self.services:
                self._send_all(self.services, {"message": "clear_notification", "data": {"tag": tag}})

    @callback
    def _send_all(self, services: list[str], message: dict[str, Any]) -> None:
        for service in services:
            if not self.hass.services.has_service("notify", service):
                _LOGGER.warning("Notify service notify.%s not found: notification not sent", service)
                continue
            self.hass.async_create_task(self._call(service, message), eager_start=True)

    async def _call(self, service: str, message: dict[str, Any]) -> None:
        try:
            await self.hass.services.async_call("notify", service, message, blocking=True)
        except HomeAssistantError as err:  # a phone not connected, rate limited...
            _LOGGER.warning("Could not send a notification through notify.%s: %s", service, err)
        except Exception:  # a phone that can't be reached must not stop the others
            _LOGGER.exception("Could not send a notification through notify.%s", service)

    @callback
    def _on_action(self, event: Event) -> None:
        parsed = parse_action(str(event.data.get("action", "")), self.thermometer.entry.entry_id)
        if parsed is None:
            return
        kind, probe = parsed
        device = self.thermometer.device
        if kind == "ACK" and probe:
            self.thermometer.acknowledge(probe)
        elif kind == "SNOOZE" and probe:
            self.thermometer.snooze(probe)
        elif kind == "END_COOK" and device.tracker.active:
            device.end_cook("manual")
            self.thermometer.async_refresh()
