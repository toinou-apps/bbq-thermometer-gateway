"""Decide when a cook starts and ends. Pure logic; times are time.monotonic().

- A cook starts automatically on the first frame with a probe plugged in.
- It ends when you press End cook, or after auto_end_minutes of silence.
- After a manual end, a new cook does not auto-start until the thermometer has
  been silent for new_cook_gap_minutes (switched off / out of range), so
  leaving it on while the meat rests does not re-arm the alerts. Start cook
  in the UI overrides this. The block is deliberately not persisted: after a
  restart the gap cannot be measured reliably (no RTC on a Pi), and missing a
  whole day of alerts is worse than one unwanted cook.
"""

from __future__ import annotations

from .config import CookConfig


def read_boot_id(path: str = "/proc/sys/kernel/random/boot_id") -> str | None:
    """Linux's id for this boot: the same after a service restart, new after a reboot."""
    try:
        with open(path) as f:
            return f.read().strip() or None
    except OSError:
        return None


class CookTracker:
    def __init__(self, cfg: CookConfig, now: float, *, active: bool = False):
        self.cfg = cfg
        self.active = active
        self.blocked = False
        self.boot = now
        self.last_seen: float | None = None
        self.cook_started: float | None = now if active else None

    def silence(self, now: float) -> float:
        """Seconds since the last frame, counting from boot if none yet."""
        return now - (self.last_seen if self.last_seen is not None else self.boot)

    def cook_silence(self, now: float) -> float:
        """Silence that counts against the cook: never from before it started."""
        reference = self.last_seen if self.last_seen is not None else self.boot
        if self.cook_started is not None:
            reference = max(reference, self.cook_started)
        return now - reference

    def link_up(self, now: float) -> bool:
        return self.last_seen is not None and self.silence(now) < self.cfg.stale_seconds

    def on_frame(self, now: float, has_probe: bool) -> bool:
        """Record a frame. Returns True if a new cook should start."""
        previous = self.last_seen if self.last_seen is not None else self.boot
        self.last_seen = now
        if self.active:
            return False
        if self.blocked and now - previous >= self.cfg.new_cook_gap_minutes * 60:
            self.blocked = False
        return has_probe and not self.blocked

    def should_auto_end(self, now: float) -> bool:
        return self.active and self.cook_silence(now) >= self.cfg.auto_end_minutes * 60

    def lost_contact(self, now: float) -> bool:
        return self.active and self.cook_silence(now) >= self.cfg.lost_contact_minutes * 60

    def started(self, now: float) -> None:
        self.active = True
        self.blocked = False
        self.cook_started = now

    def ended(self, manual: bool) -> None:
        self.active = False
        self.blocked = manual
        self.cook_started = None
