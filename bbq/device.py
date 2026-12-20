"""One thermometer: its cook, alerts, probe names and latest readings."""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from . import PROBE_COUNT
from .alerts import AlertEngine
from .config import Config
from .cook import CookTracker
from .decoder import Frame
from .models import Notice
from .store import Store
from .trend import eta_seconds, peak, rate_per_minute, series

log = logging.getLogger(__name__)

# Recorded on a real IBT-4XS when switched on: about 1 s of frames with all four
# sockets at exactly 0.0, then about 2.5 s of 301.0 on socket 1 (no probe in it)
# before real readings. 301.0 is the "above range" value: the IBT-4XS measures
# 0-300 C. It is only discarded right after the thermometer appears, so a probe
# genuinely over 300 C later in a cook is still reported.
STARTUP_SECONDS = 10.0
OVER_RANGE_C = 301.0

# An ended cook can be resumed for this long after it ended.
RESUME_WINDOW_SECONDS = 12 * 3600
# A cook that started by itself offers to fold back into the last one for this long.
RESUME_OFFER_SECONDS = 3600


def device_id(address: str) -> str:
    """Stable id for URLs and settings: the address without separators."""
    return "".join(ch for ch in address.lower() if ch.isalnum())


class Device:
    def __init__(
        self,
        cfg: Config,
        store: Store,
        *,
        name: str,
        address: str,
        multi: bool,
        legacy: bool,
        clock: Callable[[], float],
        wall: Callable[[], float],
        notify: Callable[[list[Notice]], None],
        cook_changed: Callable[[], None],
        boot_id: str | None = None,
    ):
        self.cfg = cfg
        self.store = store
        self.name = name
        self.address = address.upper()
        self.id = device_id(self.address)
        self.clock = clock
        self.wall = wall
        self._notify = notify
        self._cook_changed = cook_changed
        # Settings saved before multi-thermometer support used global keys.
        self._legacy = legacy

        active = store.active_cook(self.address)
        self.cook_id: int | None = active["id"] if active else None
        self.cook_started_at: float | None = active["started_at"] if active else None
        self.tracker = CookTracker(cfg.cook, clock(), active=active is not None)
        # After End cook, a new cook waits until the thermometer has been off. That hold
        # survives a restart of the service (an update) but not a reboot (a power cut),
        # where the silence can't be measured and missing a cook's alerts would be worse.
        self.boot_id = boot_id
        hold = self._get("end_hold")
        if not active and boot_id and isinstance(hold, dict) and hold.get("boot") == boot_id:
            self.tracker.blocked = True
        # The cook that started by itself, which may be folded into the last one.
        self._auto_cook: int | None = None
        self._resume_dismissed: int | None = None

        saved_names = self._get("probe_names")
        self.names: list[str] = (list(saved_names) if isinstance(saved_names, list)
                                 and len(saved_names) == PROBE_COUNT else list(cfg.probe_names))
        # Shared list: renaming a probe also renames it in notifications.
        self.alerts = AlertEngine(cfg.alerts, cfg.cook, self.names, cfg.web.public_url,
                                  label=name if multi else "", device_path=f"/devices/{self.id}")
        self.alerts.load_settings(self._get("alert_settings"))
        runtime = self._get("alert_runtime") or {}
        if active and runtime.get("cook_id") == active["id"]:
            self.alerts.restore_runtime(runtime.get("probes"), clock())
        self._saved_runtime = self.alerts.runtime()
        # A resumed cook whose last sample is older than auto_end is stale
        # (e.g. a power cut). Checked on every tick by wall clock, so it also
        # works once NTP corrects a Pi that booted with the wrong time.
        self._resumed_last_wall: float | None = None
        if active:
            self._resumed_last_wall = store.last_sample_ts(active["id"]) or active["started_at"]

        self.latest: tuple[float | None, ...] = (None,) * PROBE_COUNT
        self.rssi: int | None = None
        self._last_heard: float | None = None  # any frame, including start-up noise
        self._appeared_at: float | None = None
        self._last_sample_slot: int | None = None
        # Recent samples of the current cook for the rise rate and drop alerts.
        self.history: deque[tuple[float, tuple[float | None, ...]]] = deque()
        self.trends: list[dict[str, Any] | None] = [None] * PROBE_COUNT
        if active:
            since = self.wall() - self._history_seconds()
            for ts, probes, _ in store.samples(active["id"], since=since):
                self.history.append((ts, probes))

    # settings ------------------------------------------------------------

    def _key(self, key: str) -> str:
        return f"device:{self.id}:{key}"

    def _get(self, key: str) -> Any:
        value = self.store.get_setting(self._key(key))
        if value is None and self._legacy:
            value = self.store.get_setting(key)
        return value

    def _set(self, key: str, value: Any) -> None:
        self.store.set_setting(self._key(key), value)

    def save_settings(self) -> None:
        self._set("alert_settings", self.alerts.settings())

    def save_runtime(self) -> None:
        runtime = self.alerts.runtime()
        if runtime != self._saved_runtime:
            self._saved_runtime = runtime
            self._set("alert_runtime", {"cook_id": self.cook_id, "probes": runtime})

    # radio input ---------------------------------------------------------

    def _drop_startup_noise(self, frame: Frame, now: float) -> Frame | None:
        """Remove the readings an IBT-4XS sends while it switches on."""
        if self._last_heard is None or now - self._last_heard > self.cfg.cook.stale_seconds:
            self._appeared_at = now
        self._last_heard = now
        if all(p == 0.0 for p in frame.probes):
            return None
        if self._appeared_at is not None and now - self._appeared_at < STARTUP_SECONDS \
                and OVER_RANGE_C in frame.probes:
            frame = replace(frame, probes=tuple(None if p == OVER_RANGE_C else p for p in frame.probes))
        return frame

    def on_frame(self, frame: Frame, rssi: int | None) -> None:
        now = self.clock()
        cleaned = self._drop_startup_noise(frame, now)
        if cleaned is None:
            return
        frame = cleaned
        self._resumed_last_wall = None
        if self.tracker.on_frame(now, frame.has_probe):
            self._start_cook("auto")
        self.latest = frame.probes
        self.rssi = rssi
        self._emit(self.alerts.on_reading(now, frame.probes, self.tracker.active))
        # One sample per fixed time slot. Comparing against the previous
        # sample's time instead would skip readings that arrive a hair early
        # and stop recording altogether if the clock stepped backwards.
        wall = self.wall()
        slot = int(wall // self.cfg.storage.sample_seconds)
        if self.cook_id is not None and slot != self._last_sample_slot:
            self._last_sample_slot = slot
            self.store.add_sample(wall, self.cook_id, frame.probes, rssi)
            if self.history and wall < self.history[-1][0]:
                self.history.clear()  # the clock stepped back: older times are now meaningless
            self.history.append((wall, frame.probes))
            keep = wall - self._history_seconds()
            while self.history and self.history[0][0] < keep:
                self.history.popleft()

    def _emit(self, notices: list[Notice]) -> None:
        """Send notices, recording the noteworthy ones in the cook's history."""
        for notice in notices:
            if notice.event and self.cook_id is not None:
                probe = _probe_of(notice.key)
                value = self.latest[probe - 1] if probe else None
                detail = None
                if notice.event == "target" and probe:
                    detail = f"{self.alerts.probes[probe - 1].target:g}"
                try:
                    self.store.add_event(self.cook_id, self.wall(), notice.event, probe, value, detail)
                except Exception:
                    log.exception("%s: could not record %s event", self.name, notice.event)
        self._notify(notices)

    # trends --------------------------------------------------------------

    def _history_seconds(self) -> float:
        a = self.cfg.alerts
        longest_drop = max([a.drop_minutes] + [p.drop_minutes for p in self.alerts.probes if p.drop_minutes])
        return (max(a.trend_window_minutes, longest_drop) + 1) * 60

    def _compute_trends(self, now: float) -> list[dict[str, Any] | None]:
        a = self.cfg.alerts
        wall = self.wall()
        live = self.tracker.link_up(now)
        out: list[dict[str, Any] | None] = []
        for i in range(PROBE_COUNT):
            value = self.latest[i] if live else None
            if value is None:
                out.append(None)
                continue
            state = self.alerts.probes[i]
            window = series(self.history, i, since=wall - a.trend_window_minutes * 60)
            # One sample interval of slack: a 5-min window rarely spans a full 300.0 s.
            min_span = max(0.0, a.trend_min_minutes * 60 - self.cfg.storage.sample_seconds)
            rate = rate_per_minute(window, min_span)
            recent = rate_per_minute(series(self.history, i, since=wall - a.trend_min_minutes * 60),
                                     max(0.0, a.trend_min_minutes * 60 / 2))
            eta = None
            if state.mode == "target" and not state.reached and state.target is not None:
                eta = eta_seconds(value, state.target, rate)
            rule = self.alerts.drop_rule(i + 1)
            drop_window = series(self.history, i, since=wall - rule["minutes"] * 60)
            top = peak(drop_window)
            out.append({
                "value": value,
                "rate": rate,
                "recent_rate": recent,
                "eta_seconds": eta,
                "basis_minutes": (window[-1][0] - window[0][0]) / 60 if len(window) > 1 else 0.0,
                "drop_peak": max(top, value) if top is not None else value,
            })
        return out

    # periodic ------------------------------------------------------------

    def tick(self) -> None:
        now = self.clock()
        if (self._resumed_last_wall is not None and self.tracker.active
                and self.wall() - self._resumed_last_wall >= self.cfg.cook.auto_end_minutes * 60):
            log.info("%s: resumed cook %s has had no data for over %s min, ending it",
                     self.name, self.cook_id, self.cfg.cook.auto_end_minutes)
            self._resumed_last_wall = None
            self.end_cook("stale")
        if self.tracker.should_auto_end(now):
            log.info("%s: no data for %s min, ending cook", self.name, self.cfg.cook.auto_end_minutes)
            self.end_cook("auto")
        self._emit(self.alerts.tick(now, cook_active=self.tracker.active,
                                    lost_contact=self.tracker.lost_contact(now)))
        self.trends = self._compute_trends(now)
        self._emit(self.alerts.on_trends(now, self.trends, self.tracker.active))
        self.save_runtime()

    # cook control --------------------------------------------------------

    def _start_cook(self, reason: str) -> None:
        wall = self.wall()
        self.cook_id = self.store.start_cook(wall, self.address, probe_names=list(self.names))
        self.cook_started_at = wall
        self.history.clear()
        self.tracker.started(self.clock())
        self.alerts.reset()
        self.save_runtime()
        self._auto_cook = self.cook_id if reason == "auto" else None
        self._set("end_hold", None)
        log.info("%s: cook %s started (%s)", self.name, self.cook_id, reason)
        self._cook_changed()

    def start_cook(self) -> bool:
        if self.tracker.active:
            return False
        self._start_cook("manual")
        return True

    def end_cook(self, reason: str = "manual") -> bool:
        if not self.tracker.active or self.cook_id is None:
            return False
        self.store.end_cook(self.cook_id, self.wall(), reason)
        log.info("%s: cook %s ended (%s)", self.name, self.cook_id, reason)
        self.tracker.ended(manual=reason == "manual")
        if reason == "manual" and self.boot_id:
            self._set("end_hold", {"boot": self.boot_id, "at": self.wall()})
        # Kept so a resumed cook doesn't repeat alerts already dealt with.
        self._set("ended_runtime", {"cook_id": self.cook_id, "probes": self.alerts.runtime()})
        self._auto_cook = None
        self.alerts.reset()
        self._resumed_last_wall = None
        self.cook_id = None
        self.cook_started_at = None
        self.history.clear()
        self.trends = [None] * PROBE_COUNT
        self.save_runtime()
        self._cook_changed()
        return True

    def resumable(self) -> dict[str, Any] | None:
        """The ended cook this thermometer can go back to, if any.

        Not cooking: the last cook, if it ended recently. Cooking: only a cook that
        started by itself (a power cut, the thermometer switched back on), for its
        first hour, and the last cook if it ended shortly before.
        """
        wall = self.wall()
        if self.tracker.active:
            if (self.cook_id is None or self._auto_cook != self.cook_id or self._resume_dismissed == self.cook_id
                    or self.cook_started_at is None or wall - self.cook_started_at > RESUME_OFFER_SECONDS):
                return None
            prev = self.store.last_ended_cook(self.address, before_id=self.cook_id)
            if prev is None or self.cook_started_at - prev["ended_at"] > RESUME_WINDOW_SECONDS:
                return None
        else:
            prev = self.store.last_ended_cook(self.address)
            if prev is None or wall - prev["ended_at"] > RESUME_WINDOW_SECONDS:
                return None
        return {"cook_id": prev["id"], "name": prev.get("name"), "started_at": prev["started_at"],
                "ended_at": prev["ended_at"], "end_reason": prev["end_reason"]}

    def resume_cook(self, cook_id: int) -> None:
        """Go back to the last cook; a cook that started by itself since is folded into it."""
        offer = self.resumable()
        if offer is None or offer["cook_id"] != cook_id:
            raise ValueError("that cook can no longer be resumed")
        if self.tracker.active and self.cook_id is not None:
            self.store.merge_cook(self.cook_id, cook_id)  # its alerts carry on as they are
        else:
            self.tracker.started(self.clock())
            self.alerts.reset()
            stash = self._get("ended_runtime") or {}
            if isinstance(stash, dict) and stash.get("cook_id") == cook_id:
                self.alerts.restore_runtime(stash.get("probes"), self.clock())
        self.store.reopen_cook(cook_id)
        self.cook_id = cook_id
        self.cook_started_at = offer["started_at"]
        self._auto_cook = None
        self._resumed_last_wall = None
        self._set("end_hold", None)
        self.history.clear()
        for ts, probes, _ in self.store.samples(cook_id, since=self.wall() - self._history_seconds()):
            self.history.append((ts, probes))
        self._saved_runtime = None
        self.save_runtime()
        log.info("%s: cook %s resumed", self.name, cook_id)
        self._cook_changed()

    def keep_new_cook(self) -> bool:
        """Stop offering to fold the cook that started by itself into the last one."""
        if not self.tracker.active or self.cook_id is None:
            return False
        self._resume_dismissed = self.cook_id
        return True

    # probe settings / actions ----------------------------------------------

    def set_probe_alert(self, probe: int, mode: str, target: float | None = None, low: float | None = None,
                        high: float | None = None, *, preset_id: str | None = None) -> None:
        self.alerts.configure(probe, mode, target, low, high, preset_id=preset_id)
        self.save_settings()
        # Evaluate immediately so a probe already past its target alerts now.
        if self.tracker.link_up(self.clock()):
            self._emit(self.alerts.on_reading(self.clock(), self.latest, self.tracker.active))

    def set_name(self, probe: int, name: str) -> None:
        if not isinstance(probe, int) or isinstance(probe, bool) or not 1 <= probe <= PROBE_COUNT:
            raise ValueError(f"probe must be 1..{PROBE_COUNT}")
        name = " ".join(str(name).split())
        if not 1 <= len(name) <= 24:
            raise ValueError("name must be 1 to 24 characters")
        self.names[probe - 1] = name
        self._set("probe_names", self.names)
        if self.cook_id is not None:  # the cook's history shows the names in use
            self.store.update_cook(self.cook_id, probe_names=list(self.names))

    def set_drop(self, probe: int, enabled: bool | None, c: float | None, minutes: float | None) -> None:
        self.alerts.set_drop(probe, enabled, c, minutes)
        self.save_settings()

    def ack(self, probe: int) -> bool:
        done = self.alerts.ack(probe)
        self.save_runtime()
        return done

    def snooze(self, probe: int) -> bool:
        done = self.alerts.snooze(probe, self.clock())
        self.save_runtime()
        return done

    # read model ------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        now = self.clock()
        alert = self.alerts.snapshot(now)
        return {
            "id": self.id,
            "name": self.name,
            "address": self.address,
            "link": {
                "up": self.tracker.link_up(now),
                "silence_seconds": self.tracker.silence(now) if self.tracker.last_seen is not None else None,
                "rssi": self.rssi,
                "lost_contact": alert["lost_contact"],
            },
            "cook": {
                "active": self.tracker.active,
                "id": self.cook_id,
                "started_at": self.cook_started_at,
                "auto_start_blocked": self.tracker.blocked,
                "resumable": self.resumable(),
            },
            "probes": [
                {"number": i + 1, "name": self.names[i], "value": self.latest[i], **alert["probes"][i],
                 "trend": _public_trend(self.trends[i])}
                for i in range(PROBE_COUNT)
            ],
        }


def _probe_of(key: str) -> int | None:
    """Probe number from a notice key such as "target:2"."""
    _, _, tail = key.partition(":")
    return int(tail) if tail.isdigit() else None


def _public_trend(info: dict[str, Any] | None) -> dict[str, Any] | None:
    if info is None:
        return None
    return {"rate_per_min": info["rate"], "eta_seconds": info["eta_seconds"],
            "basis_minutes": info["basis_minutes"]}
