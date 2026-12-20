"""Alert rules. Pure logic: feed it readings and ticks, it returns Notices.

Each probe has one mode:
- "target": alert when it reaches a temperature (meat), repeating until
  acknowledged.
- "range": alert when it stays outside low..high (grill/pit) for a grace
  period, once per excursion, and say when it is back in range.
- "off".

Times are time.monotonic(). Probe numbers in the public API are 1-based to
match the thermometer and the URLs; lists are indexed from 0 internally.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from . import PROBE_COUNT
from .config import AlertConfig, CookConfig
from .models import Action, Notice
from .trend import MIN_RISE_PER_MINUTE
from .units import fmt as _fmt
from .units import fmt_delta as _fmt_delta

P_LOW, P_DEFAULT, P_HIGH, P_MAX = 2, 3, 4, 5
MODES = ("off", "target", "range")
MIN_C, MAX_C = -50.0, 500.0
DROP_C_LIMITS = (1.0, 100.0)
DROP_MIN_LIMITS = (1.0, 120.0)


@dataclass
class ProbeAlert:
    mode: str = "off"
    target: float | None = None
    low: float | None = None
    high: float | None = None
    preset_id: str | None = None  # which preset these values came from (display only)
    # drop alert overrides; None means "use the default from Settings"
    drop_enabled: bool | None = None
    drop_c: float | None = None
    drop_minutes: float | None = None
    # target state
    reached: bool = False
    acked: bool = False
    snoozed_until: float | None = None
    repeats: int = 0
    next_repeat_at: float | None = None
    # range state
    out_side: str | None = None  # "low" / "high" while outside the range
    out_since: float | None = None
    range_last: float | None = None  # when this probe was last in-hand for the range timer
    range_alerted: bool = False
    # The "too low" side arms only once the probe has reached its minimum in
    # this cook, so a grill that is still heating up doesn't page you.
    range_low_armed: bool = False
    # heads-up / drop state. target_hit survives the 2 °C re-arm, so resting
    # meat cooling below its target is not mistaken for a problem.
    target_hit: bool = False
    heads_up_sent: bool = False
    drop_since: float | None = None
    drop_alerted: bool = False

    def rearm_target(self) -> None:
        """Re-arm the target alert only (the probe cooled past the hysteresis)."""
        self.reached = False
        self.acked = False
        self.snoozed_until = None
        self.repeats = 0
        self.next_repeat_at = None

    def rearm(self) -> None:
        self.target_hit = False
        self.reached = False
        self.acked = False
        self.snoozed_until = None
        self.repeats = 0
        self.next_repeat_at = None
        self.out_side = None
        self.out_since = None
        self.range_last = None
        self.range_alerted = False
        self.range_low_armed = False
        self.heads_up_sent = False
        self.drop_since = None
        self.drop_alerted = False

    def config(self) -> dict[str, Any]:
        return {"mode": self.mode, "target": self.target, "low": self.low, "high": self.high,
                "preset_id": self.preset_id,
                "drop": {"enabled": self.drop_enabled, "c": self.drop_c, "minutes": self.drop_minutes}}


def validate(mode: str, target: float | None, low: float | None, high: float | None) -> None:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}")
    for label, value in (("target", target), ("low", low), ("high", high)):
        if value is not None and not (math.isfinite(value) and MIN_C <= value <= MAX_C):
            raise ValueError(f"{label} must be between {MIN_C:g} and {MAX_C:g} °C")
    if mode == "target" and target is None:
        raise ValueError("target mode needs a target temperature")
    if mode == "range":
        if low is None and high is None:
            raise ValueError("range mode needs a minimum, a maximum or both")
        if low is not None and high is not None and low >= high:
            raise ValueError("the minimum must be below the maximum")


def validate_drop(enabled: Any, c: Any, minutes: Any) -> None:
    if enabled is not None and not isinstance(enabled, bool):
        raise ValueError("drop enabled must be true, false or null")
    for label, value, low, high in (("drop °C", c, *DROP_C_LIMITS), ("drop minutes", minutes, *DROP_MIN_LIMITS)):
        if value is not None and not (isinstance(value, (int, float)) and not isinstance(value, bool)
                                      and math.isfinite(value) and low <= value <= high):
            raise ValueError(f"{label} must be between {low:g} and {high:g}")


class AlertEngine:
    def __init__(self, cfg: AlertConfig, cook_cfg: CookConfig, names: list[str], public_url: str,
                 *, label: str = "", device_path: str = ""):
        self.cfg = cfg
        self.cook_cfg = cook_cfg
        self.names = names
        self.url = public_url.rstrip("/")
        # With several thermometers, titles say which one ("Smoker: ...") and
        # the buttons call that thermometer's API.
        self.label = label
        self.api = f"{self.url}/api{device_path}"
        self.probes = [ProbeAlert() for _ in range(PROBE_COUNT)]
        self.latest: tuple[float | None, ...] = (None,) * PROBE_COUNT
        self.lost_contact_sent = False

    # settings ------------------------------------------------------------

    def settings(self) -> dict[str, Any]:
        return {"version": 2, "probes": [p.config() for p in self.probes]}

    def load_settings(self, data: dict[str, Any] | None) -> None:
        if not data:
            return
        if "probes" in data:
            items = data["probes"]
        else:
            # Version 1: per-probe targets plus a single pit band.
            items = [{"mode": "target" if t is not None else "off", "target": t}
                     for t in data.get("targets", [])]
            pit = data.get("pit") or {}
            if pit.get("probe") and (pit.get("low") is not None or pit.get("high") is not None):
                while len(items) < pit["probe"]:
                    items.append({"mode": "off"})
                items[pit["probe"] - 1] = {"mode": "range", "low": pit.get("low"), "high": pit.get("high")}
        for number, item in enumerate(items[:PROBE_COUNT], start=1):
            try:
                self.configure(number, item.get("mode", "off"), item.get("target"),
                               item.get("low"), item.get("high"), preset_id=item.get("preset_id"))
            except ValueError:
                self.configure(number, "off", None, None, None)
            drop = item.get("drop") or {}
            try:
                self.set_drop(number, drop.get("enabled"), drop.get("c"), drop.get("minutes"))
            except ValueError:
                self.set_drop(number, None, None, None)

    def configure(self, probe: int, mode: str, target: float | None = None,
                  low: float | None = None, high: float | None = None, *, preset_id: str | None = None) -> None:
        validate(mode, target, low, high)
        state = self.probes[_index(probe)]
        unchanged = (state.mode, state.target, state.low, state.high) == (
            mode, target if mode == "target" else None,
            low if mode == "range" else None, high if mode == "range" else None)
        if unchanged:
            # Re-saving the same values must not re-arm an acknowledged alert.
            state.preset_id = preset_id if mode != "off" else None
            return
        state.mode = mode
        state.preset_id = preset_id if mode != "off" else None
        state.target = target if mode == "target" else None
        state.low = low if mode == "range" else None
        state.high = high if mode == "range" else None
        state.rearm()

    def set_drop(self, probe: int, enabled: bool | None, c: float | None, minutes: float | None) -> None:
        """Per-probe drop alert. None for any field means "use the default"."""
        validate_drop(enabled, c, minutes)
        state = self.probes[_index(probe)]
        state.drop_enabled = enabled
        state.drop_c = float(c) if c is not None else None
        state.drop_minutes = float(minutes) if minutes is not None else None
        state.drop_since = None
        state.drop_alerted = False

    def drop_rule(self, number: int) -> dict[str, Any]:
        """The drop alert that applies to a probe, defaults filled in."""
        state = self.probes[number - 1]
        enabled = (state.drop_enabled if state.drop_enabled is not None else True) and state.mode != "off"
        return {
            "enabled": enabled,
            "c": state.drop_c if state.drop_c is not None else self.cfg.drop_c,
            "minutes": state.drop_minutes if state.drop_minutes is not None else self.cfg.drop_minutes,
            "custom": any(v is not None for v in (state.drop_enabled, state.drop_c, state.drop_minutes)),
        }

    def runtime(self) -> list[dict[str, Any]]:
        """Alert state worth keeping across a restart within the same cook."""
        return [{"reached": p.reached, "acked": p.acked, "repeats": p.repeats,
                 "range_alerted": p.range_alerted, "out_side": p.out_side if p.range_alerted else None,
                 "range_low_armed": p.range_low_armed,
                 "heads_up_sent": p.heads_up_sent, "drop_alerted": p.drop_alerted, "target_hit": p.target_hit}
                for p in self.probes]

    def restore_runtime(self, data: list[dict[str, Any]] | None, now: float) -> None:
        for state, item in zip(self.probes, data or []):
            if state.mode == "target" and item.get("reached"):
                state.reached = True
                state.acked = bool(item.get("acked"))
                state.repeats = int(item.get("repeats", 0))
                # Resume reminders on the normal schedule, not immediately.
                state.next_repeat_at = None if state.acked else now + self.cfg.repeat_minutes * 60
            if state.mode == "range" and item.get("range_alerted") and item.get("out_side") in ("low", "high"):
                state.range_alerted = True
                state.out_side = item["out_side"]
                state.out_since = now
            if state.mode == "range":
                state.range_low_armed = bool(item.get("range_low_armed")) or state.range_alerted
            if state.mode == "target":
                state.heads_up_sent = bool(item.get("heads_up_sent"))
                state.target_hit = bool(item.get("target_hit")) or state.reached
            if state.mode != "off":
                state.drop_alerted = bool(item.get("drop_alerted"))

    # actions from the phone / UI -------------------------------------------

    def ack(self, probe: int) -> bool:
        state = self.probes[_index(probe)]
        if not state.reached:
            return False
        state.acked = True
        state.next_repeat_at = None
        return True

    def snooze(self, probe: int, now: float) -> bool:
        state = self.probes[_index(probe)]
        if not state.reached:
            return False
        state.acked = False
        state.snoozed_until = now + self.cfg.snooze_minutes * 60
        state.next_repeat_at = state.snoozed_until
        state.repeats = 0
        return True

    def reset(self) -> None:
        """Called when a cook starts or ends: re-arm everything, keep settings."""
        for state in self.probes:
            state.rearm()
        self.lost_contact_sent = False

    # inputs ---------------------------------------------------------------

    def on_reading(self, now: float, probes: tuple[float | None, ...], cook_active: bool) -> list[Notice]:
        self.latest = probes
        notices: list[Notice] = []
        if self.lost_contact_sent:
            self.lost_contact_sent = False
            notices.append(Notice(
                key="contact_restored", title=f"Contact with {self.label or 'the thermometer'} restored",
                message="Probe data is arriving again.", priority=P_DEFAULT,
                tags=("white_check_mark",), click=self.url + "/",
            ))
        if not cook_active:
            return notices

        for number, (state, value) in enumerate(zip(self.probes, probes), start=1):
            if value is None:
                if not state.range_alerted:
                    state.out_side = None  # unplugged: the out-of-range timer starts again
                    state.out_since = None
                continue
            if state.mode == "target":
                notices.extend(self._check_target(number, state, value, now))
            elif state.mode == "range":
                notices.extend(self._check_range(number, state, value, now))
        return notices

    def tick(self, now: float, *, cook_active: bool, lost_contact: bool) -> list[Notice]:
        notices: list[Notice] = []
        if not cook_active:
            return notices

        if lost_contact and not self.lost_contact_sent:
            self.lost_contact_sent = True
            notices.append(Notice(
                key="lost_contact", event="lost_contact",
                title=f"Lost contact with {self.label or 'the thermometer'}",
                message=(f"No probe data for {self.cook_cfg.lost_contact_minutes:g} minutes. Check the "
                         "thermometer is on and BBQ Go is closed. Finished cooking? Tap End cook."),
                priority=P_MAX, tags=("warning",), click=self.url + "/",
                actions=(Action("http", "End cook", f"{self.api}/cook/end"),
                         Action("view", "Open", self.url + "/", clear=False)),
            ))
        if lost_contact:
            return notices  # latest values are stale; the lost-contact alert covers this

        for number, state in enumerate(self.probes, start=1):
            value = self.latest[number - 1]
            if state.mode != "target" or not state.reached or state.acked or state.next_repeat_at is None:
                continue
            if now < state.next_repeat_at:
                continue
            if state.snoozed_until is not None and now >= state.snoozed_until:
                state.snoozed_until = None
            # Only remind while the probe is still at target. An unplugged probe
            # or one cooling (but not yet past the hysteresis) stays quiet.
            if value is None or state.target is None or value < state.target:
                state.next_repeat_at = now + self.cfg.repeat_minutes * 60
                continue
            if state.repeats >= self.cfg.max_repeats:
                state.next_repeat_at = None
                continue
            state.repeats += 1
            state.next_repeat_at = now + self.cfg.repeat_minutes * 60
            notices.append(self._target_notice(number, value, reminder=True))
        return notices

    def on_trends(self, now: float, trends: list[dict[str, Any] | None], cook_active: bool) -> list[Notice]:
        """Heads-up and drop alerts, from the device's per-probe trend figures.

        Each item: {"value", "eta_seconds", "rate", "drop_peak"} or None when
        the probe has no current reading. drop_peak is the highest reading in
        the probe's drop window.
        """
        notices: list[Notice] = []
        if not cook_active:
            return notices
        for number, (state, info) in enumerate(zip(self.probes, trends), start=1):
            if info is None or info.get("value") is None:
                if not state.drop_alerted:
                    state.drop_since = None
                continue
            notices.extend(self._check_heads_up(number, state, info))
            notices.extend(self._check_drop(number, state, info, now))
        return notices

    def _check_heads_up(self, number: int, state: ProbeAlert, info: dict[str, Any]) -> list[Notice]:
        eta = info.get("eta_seconds")
        lead = self.cfg.heads_up_minutes * 60
        recent = info.get("recent_rate")
        # The estimate averages the whole window; also require the probe to be
        # rising right now, so a stall or a cool-down does not trigger it.
        if (state.mode != "target" or state.target_hit or state.heads_up_sent or lead <= 0
                or eta is None or eta > lead or recent is None or recent < MIN_RISE_PER_MINUTE):
            return []
        state.heads_up_sent = True
        who = self._who(number)
        minutes = max(1, round(eta / 60))
        return [Notice(
            key=f"heads_up:{number}", event="heads_up",
            title=f"{who} about {minutes} min from {self._t(state.target)}",
            message=f"{who} is at {self._t(info['value'], 1)}, rising {self._d(info['rate'], 1)}/min. "
                    "This is an estimate: big cuts can stall on the way.",
            priority=P_HIGH, tags=("hourglass_flowing_sand",), click=self.url + "/",
            actions=(Action("view", "Open", self.url + "/", clear=False),),
        )]

    def _check_drop(self, number: int, state: ProbeAlert, info: dict[str, Any], now: float) -> list[Notice]:
        rule = self.drop_rule(number)
        value, top = info["value"], info.get("drop_peak")
        # Resting meat cools on purpose: no drop alert once the target was hit.
        # Outside its range a range probe already has the range alert.
        outside = state.mode == "range" and (
            (state.low is not None and value < state.low) or (state.high is not None and value > state.high))
        if not rule["enabled"] or top is None or (state.mode == "target" and state.target_hit) or outside:
            state.drop_since = None
            return []
        fallen = top - value
        if fallen < rule["c"]:
            if state.drop_alerted and fallen < rule["c"] / 2:
                state.drop_alerted = False  # recovered: the next drop alerts again
            state.drop_since = None
            return []
        if state.drop_alerted:
            return []
        if state.drop_since is None:
            state.drop_since = now
        if now - state.drop_since < self.cfg.drop_grace_seconds:
            return []
        state.drop_alerted = True
        who = self._who(number)
        return [Notice(
            key=f"drop:{number}", event="drop",
            title=f"{who} dropping: {self._t(value, 0)}",
            message=f"{who} fell {self._d(fallen, 1)} in the last {rule['minutes']:g} min (from {self._t(top, 0)}). "
                    "Check the fire, the lid and that the probe is still in place.",
            priority=P_HIGH, tags=("chart_with_downwards_trend",), click=self.url + "/",
            actions=(Action("view", "Open", self.url + "/", clear=False),),
        )]

    # rules ----------------------------------------------------------------

    def _check_target(self, number: int, state: ProbeAlert, value: float, now: float) -> list[Notice]:
        assert state.target is not None
        if not state.reached and value >= state.target:
            state.rearm_target()
            state.reached = True
            state.target_hit = True
            state.next_repeat_at = now + self.cfg.repeat_minutes * 60
            return [self._target_notice(number, value, reminder=False)]
        if state.reached and value < state.target - self.cfg.rearm_hysteresis_c:
            state.rearm_target()
        return []

    def _check_range(self, number: int, state: ProbeAlert, value: float, now: float) -> list[Notice]:
        if state.low is None or value >= state.low:
            state.range_low_armed = True
        side = ("low" if state.low is not None and value < state.low
                else "high" if state.high is not None and value > state.high else None)
        if side == "low" and not state.range_low_armed:
            state.out_side = None  # still heating up
            state.out_since = None
            return []
        name = self._who(number)
        if side is None:
            if not state.range_alerted:
                state.out_side = None
                state.out_since = None
                return []
            # After an alert, require the value to come back past the
            # hysteresis margin so a pit hovering on the edge does not flap.
            margin = self.cfg.rearm_hysteresis_c
            if (state.low is not None and value < state.low + margin) or \
               (state.high is not None and value > state.high - margin):
                return []
            state.out_side = None
            state.out_since = None
            state.range_alerted = False
            return [Notice(
                key=f"range:{number}", title=f"{name} back in range: {self._t(value, 0)}",
                message=f"{name} is back within {self._range_text(state)}.",
                priority=P_DEFAULT, tags=("white_check_mark",), click=self.url + "/",
            )]

        # The grace period must be continuous readings: a gap in the data
        # (lost link) restarts it.
        gap = state.range_last is not None and now - state.range_last > self.cook_cfg.stale_seconds
        state.range_last = now
        if state.out_side != side or (gap and not state.range_alerted):
            state.out_side = side
            state.out_since = now
            state.range_alerted = False
        if state.range_alerted or now - state.out_since < self.cfg.pit_grace_seconds:
            return []
        state.range_alerted = True
        limit = state.low if side == "low" else state.high
        minutes = self.cfg.pit_grace_seconds / 60
        return [Notice(
            key=f"range:{number}", event="range",
            title=f"{name} too {side}: {self._t(value, 0)}",
            message=f"{name} has been {'below' if side == 'low' else 'above'} {self._t(limit)} for "
                    f"{minutes:g}+ minute{'s' if minutes != 1 else ''} (range {self._range_text(state)}).",
            priority=P_HIGH, tags=("thermometer",), click=self.url + "/",
            actions=(Action("view", "Open", self.url + "/", clear=False),),
        )]

    def _target_notice(self, number: int, value: float, *, reminder: bool) -> Notice:
        state = self.probes[number - 1]
        name = self._who(number)
        prefix = f"Reminder {state.repeats}/{self.cfg.max_repeats}: " if reminder else ""
        return Notice(
            key=f"target:{number}", event="" if reminder else "target",
            title=f"{prefix}{name} reached {self._t(state.target)}",
            message=f"{name} is at {self._t(value, 1)} (target {self._t(state.target)}).",
            priority=P_MAX, tags=("meat_on_bone",), click=self.url + "/",
            actions=(
                Action("http", "Acknowledge", f"{self.api}/probes/{number}/ack"),
                Action("http", f"Snooze {self.cfg.snooze_minutes:g} min", f"{self.api}/probes/{number}/snooze"),
                Action("view", "Open", self.url + "/", clear=False),
            ),
        )

    def _t(self, celsius: float, digits: int | None = None) -> str:
        return _fmt(celsius, self.cfg.units, digits)

    def _d(self, celsius: float, digits: int | None = None) -> str:
        return _fmt_delta(celsius, self.cfg.units, digits)

    def _range_text(self, state: ProbeAlert) -> str:
        units = self.cfg.units
        if state.low is not None and state.high is not None:
            low, high = _fmt(state.low, units).split()[0], _fmt(state.high, units)
            return f"{low}–{high}"
        if state.low is not None:
            return f"at least {self._t(state.low)}"
        return f"at most {self._t(state.high)}"

    def _who(self, number: int) -> str:
        name = self.names[number - 1]
        return f"{self.label} · {name}" if self.label else name

    def snapshot(self, now: float) -> dict[str, Any]:
        probes = []
        for number, (state, value) in enumerate(zip(self.probes, self.latest), start=1):
            status = None
            if state.mode == "range" and value is not None:
                status = ("low" if state.low is not None and value < state.low
                          else "high" if state.high is not None and value > state.high else "ok")
                if status == "low" and not state.range_low_armed:
                    status = "heating"
            probes.append({
                **state.config(),
                "reached": state.reached,
                "acked": state.acked,
                "snoozed_for": max(0.0, state.snoozed_until - now) if state.snoozed_until else 0.0,
                "repeats": state.repeats,
                "range_status": status,
                "range_alerted": state.range_alerted,
                "heads_up_sent": state.heads_up_sent,
                "drop": {**self.drop_rule(number), "alerted": state.drop_alerted},
            })
        return {"probes": probes, "lost_contact": self.lost_contact_sent}


def _index(probe: int) -> int:
    if isinstance(probe, bool) or not isinstance(probe, int) or not 1 <= probe <= PROBE_COUNT:
        raise ValueError(f"probe must be 1..{PROBE_COUNT}")
    return probe - 1
