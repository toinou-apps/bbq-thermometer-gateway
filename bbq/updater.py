"""Check GitHub for a newer release, and ask the root update job to install it.

The gateway runs as the unprivileged user 'bbq' and cannot install anything
itself. Installing is done by the root unit bbq-update.service, which
bbq-update.path starts when the file <state dir>/update-request appears (the
state dir is the only place the service may write). The job ignores what the
file says: it always installs the latest published release of REPO. So the
page, which has no login, can at most trigger "update to the official latest
release", and only when no cook is running.

The job reports progress in <state dir>/update-status.json:
{"state": "running" | "done" | "failed", "version": "v0.2.0", "message": "...", "at": <epoch>}
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import aiohttp

from . import __version__
from .config import UpdatesConfig

log = logging.getLogger(__name__)

REPO = "toinou-apps/bbq-thermometer-gateway"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
REQUEST_FILE = "update-request"
STATUS_FILE = "update-status.json"
# When this Pi first ran each version: the "updated on" date in Settings.
INSTALLED_FILE = "installed.json"
# "Update when this cook ends": kept on disk so a restart during the cook doesn't lose it.
AFTER_COOK_FILE = "update-after-cook"
# Written by deploy/install.sh; without it there is no root job to ask.
INSTALLER_UNIT = "/etc/systemd/system/bbq-update.path"
FIRST_CHECK_DELAY = 30.0
MANUAL_CHECK_INTERVAL = 30.0
# A job that says "running" for longer than this has died without saying so.
JOB_STALE_SECONDS = 30 * 60
NOTES_MAX = 800

Fetch = Callable[[], Awaitable[dict[str, Any] | None]]


class UpdateError(Exception):
    """The update can't be started now; the message says why, for the page."""


class CheckTooSoon(UpdateError):
    pass


def parse_version(text: Any) -> tuple[int, int, int] | None:
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", str(text or "").strip())
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def tag_text(text: str) -> str:
    """'v0.2.0' for '0.2.0' or 'v0.2.0'."""
    parsed = parse_version(text)
    return "v{}.{}.{}".format(*parsed) if parsed else str(text)


async def github_latest(timeout: float = 15) -> dict[str, Any] | None:
    """The latest published (not draft, not pre-) release, or None if there is none yet."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": f"bbq-thermometer-gateway/{__version__}"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout), headers=headers) as session:
        async with session.get(LATEST_API) as resp:
            if resp.status == 404:
                return None
            if resp.status != 200:
                raise RuntimeError(f"GitHub answered HTTP {resp.status}")
            return await resp.json()


class Updater:
    def __init__(
        self,
        cfg: UpdatesConfig,
        state_dir: str | os.PathLike[str],
        *,
        current: str = __version__,
        fetch: Fetch | None = github_latest,
        installer_present: Callable[[], bool] | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], float] = time.time,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        remember_install: bool = True,
    ) -> None:
        self.cfg = cfg
        self.dir = Path(state_dir)
        self.current = current
        self._fetch = fetch
        self._installer_present = installer_present or (lambda: Path(INSTALLER_UNIT).exists())
        self._clock = clock
        self._wall = wall
        self._sleep = sleep
        self._task: asyncio.Task[None] | None = None
        self._last_manual: float | None = None
        self.latest: dict[str, Any] | None = None
        self.checked_at: float | None = None
        self.error: str | None = None
        self.installed_at: float | None = None
        self._remember_install = remember_install

    @property
    def enabled(self) -> bool:
        return self.cfg.check and self._fetch is not None

    # lifecycle -------------------------------------------------------------

    def note_version(self) -> None:
        """Remember when this Pi first ran this version (kept across restarts)."""
        path = self.dir / INSTALLED_FILE
        try:
            seen = json.loads(path.read_text())
            if seen.get("version") == self.current and isinstance(seen.get("at"), (int, float)):
                self.installed_at = float(seen["at"])
                return
        except (OSError, ValueError, AttributeError):
            pass
        self.installed_at = self._wall()
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": self.current, "at": self.installed_at}))
            tmp.replace(path)
        except OSError as exc:
            log.warning("couldn't record the install date: %s", exc)

    async def start(self) -> None:
        if self._remember_install:
            self.note_version()
        if self.enabled and self._task is None:
            self._task = asyncio.create_task(self._loop(), name="update-check")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _loop(self) -> None:
        await self._sleep(FIRST_CHECK_DELAY)
        while True:
            await self.check()
            await self._sleep(self.cfg.check_hours * 3600)

    # checking --------------------------------------------------------------

    async def check(self) -> None:
        if self._fetch is None:
            return
        try:
            release = await self._fetch()
        except Exception as exc:  # network down, GitHub rate limit, bad JSON...
            self.error = f"Couldn't check for updates: {exc or type(exc).__name__}"
            log.warning("%s", self.error)
        else:
            self.error = None
            self.latest = self._release(release) if release else None
        self.checked_at = self._wall()

    async def check_now(self) -> None:
        if not self.enabled:
            raise UpdateError("Update checks are switched off in config.toml ([updates] check = false).")
        now = self._clock()
        if self._last_manual is not None and now - self._last_manual < MANUAL_CHECK_INTERVAL:
            raise CheckTooSoon("Checked a moment ago. Try again in a few seconds.")
        self._last_manual = now
        await self.check()

    @staticmethod
    def _release(data: dict[str, Any]) -> dict[str, Any] | None:
        tag = str(data.get("tag_name") or "")
        if parse_version(tag) is None:
            log.warning("ignoring release with tag %r: not vX.Y.Z", tag)
            return None
        notes = str(data.get("body") or "").strip()
        if len(notes) > NOTES_MAX:
            notes = notes[:NOTES_MAX].rsplit(" ", 1)[0] + "\u2026"
        return {
            "version": tag_text(tag),
            "name": str(data.get("name") or "") or tag_text(tag),
            "url": str(data.get("html_url") or f"https://github.com/{REPO}/releases"),
            "notes": notes,
            "published": str(data.get("published_at") or ""),
        }

    @property
    def available(self) -> bool:
        latest = parse_version(self.latest["version"]) if self.latest else None
        current = parse_version(self.current)
        return bool(latest and current and latest > current)

    # installing ------------------------------------------------------------

    def job(self) -> dict[str, Any] | None:
        """What the root job last reported, or None."""
        try:
            data = json.loads((self.dir / STATUS_FILE).read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or data.get("state") not in ("running", "done", "failed"):
            return None
        at = data.get("at")
        job = {
            "state": data["state"],
            "version": tag_text(str(data.get("version") or "")) if data.get("version") else None,
            "message": str(data.get("message") or ""),
            "at": at if isinstance(at, (int, float)) else None,
        }
        if job["state"] == "running" and (job["at"] is None or self._wall() - job["at"] > JOB_STALE_SECONDS):
            job.update(state="failed", message="The update stopped without finishing. "
                                                "See: journalctl -u bbq-update")
        return job

    @property
    def requested(self) -> bool:
        return (self.dir / REQUEST_FILE).exists()

    @property
    def busy(self) -> bool:
        job = self.job()
        return self.requested or bool(job and job["state"] == "running")

    @property
    def after_cook(self) -> bool:
        return (self.dir / AFTER_COOK_FILE).exists()

    def cancel_after_cook(self) -> bool:
        try:
            (self.dir / AFTER_COOK_FILE).unlink()
        except FileNotFoundError:
            return False
        log.info("update after the cook cancelled")
        return True

    def install_if_waiting(self, cooking: bool) -> None:
        """Called every second: start an update that was waiting for the cook to end."""
        if cooking or not self.after_cook or self.latest is None:
            return  # still cooking, nothing waiting, or not checked since a restart yet
        self.cancel_after_cook()
        if not self.available:
            return  # already on the latest version (updated by hand meanwhile)
        try:
            self.request_install(cooking=False)
        except UpdateError as exc:
            self.error = f"The update planned after the cook didn't start: {exc}"
            log.warning("%s", self.error)

    def request_install(self, cooking: bool) -> str:
        """Start the update now, or when the cook ends ("now" or "after_cook")."""
        if not self._installer_present():
            raise UpdateError("This Pi was installed before in-app updates existed. "
                              "Update it once by hand (see the install guide); after that, this button works.")
        if self.busy:
            raise UpdateError("An update is already running.")
        if not self.available:
            raise UpdateError("There is no newer version to install.")
        if cooking:
            (self.dir / AFTER_COOK_FILE).write_text(json.dumps({"version": self.latest["version"] if self.latest else None,
                                                                "at": self._wall()}))
            log.info("update planned for when the cook ends")
            return "after_cook"
        payload = {"version": self.latest["version"] if self.latest else None, "at": self._wall()}
        path = self.dir / REQUEST_FILE
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload))
        tmp.replace(path)
        log.info("update to %s requested", payload["version"])
        return "now"

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "current": tag_text(self.current),
            "installed_at": self.installed_at,
            "latest": self.latest,
            "available": self.available,
            "checked_at": self.checked_at,
            "error": self.error,
            "can_install": self._installer_present(),
            "requested": self.requested,
            "after_cook": self.after_cook,
            "job": self.job(),
        }
