"""Small value types shared between the alert engine, notifier and web layer."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Action:
    """An ntfy action button. kind is "view" (open URL) or "http" (request)."""

    kind: str
    label: str
    url: str
    method: str = "POST"
    clear: bool = True


@dataclass(frozen=True)
class Notice:
    """One push notification to deliver."""

    key: str  # e.g. "target:1", "lost_contact"; used for logging and tests
    title: str
    message: str
    priority: int = 3  # ntfy 1..5
    tags: tuple[str, ...] = ()
    click: str = ""
    actions: tuple[Action, ...] = field(default_factory=tuple)
    # Recorded in the cook's history when set (e.g. "target", "drop").
    event: str = ""
