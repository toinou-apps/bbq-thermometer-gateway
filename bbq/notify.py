"""Push notifications via ntfy and heartbeat pings to healthchecks.io."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import Any, Awaitable, Callable

import aiohttp

from .config import HealthchecksConfig, NtfyConfig
from .models import Notice

log = logging.getLogger(__name__)

Sleep = Callable[[float], Awaitable[Any]]

MAX_ACTIONS = 3
BACKOFF_START = 5.0
BACKOFF_MAX = 60.0
PAUSE_ATTEMPTS = 10
PAUSE_RETRY_SECONDS = 60.0


def build_payload(cfg: NtfyConfig, notice: Notice) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "topic": cfg.topic,
        "title": notice.title,
        "message": notice.message,
        "priority": notice.priority,
        "tags": list(notice.tags),
    }
    if notice.click:
        payload["click"] = notice.click
    actions = []
    for action in notice.actions[:MAX_ACTIONS]:
        item: dict[str, Any] = {"action": action.kind, "label": action.label, "url": action.url, "clear": action.clear}
        if action.kind == "http":
            item["method"] = action.method
            item["headers"] = {"X-BBQ": "1"}
        actions.append(item)
    if actions:
        payload["actions"] = actions
    return payload


class _Retryable(Exception):
    pass


class _Fatal(Exception):
    pass


class Notifier:
    def __init__(
        self,
        cfg: NtfyConfig,
        *,
        sleep: Sleep = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
        max_age_seconds: float = 600,
        request_timeout: float = 10,
    ) -> None:
        self.cfg = cfg
        self._sleep = sleep
        self._clock = clock
        self._max_age = max_age_seconds
        self._timeout = aiohttp.ClientTimeout(total=request_timeout)
        self._queue: asyncio.Queue[tuple[Notice, float]] = asyncio.Queue()
        self._session: aiohttp.ClientSession | None = None
        self._worker: asyncio.Task[None] | None = None
        self._busy = False
        self._failing = False
        self._last_error: str | None = None
        self._last_success: float | None = None

    async def start(self) -> None:
        if self._worker is not None:
            return
        self._session = aiohttp.ClientSession(timeout=self._timeout)
        self._worker = asyncio.create_task(self._run(), name="ntfy-worker")

    async def stop(self) -> None:
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker
        session, self._session = self._session, None
        if session is not None:
            await session.close()
        self._busy = False

    def send(self, notice: Notice) -> None:
        if not self.cfg.enabled:
            log.info("ntfy disabled, dropping notice %s: %s", notice.key, notice.title)
            return
        self._queue.put_nowait((notice, self._clock()))

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.cfg.enabled,
            "failing": self._failing,
            "last_error": self._last_error,
            "last_success": self._last_success,
            "pending": self._queue.qsize() + (1 if self._busy else 0),
        }

    async def _run(self) -> None:
        while True:
            notice, enqueued = await self._queue.get()
            self._busy = True
            try:
                await self._deliver(notice, enqueued)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("unexpected error delivering notice %s", notice.key)
            finally:
                self._busy = False
                self._queue.task_done()

    async def _deliver(self, notice: Notice, enqueued: float) -> None:
        payload = build_payload(self.cfg, notice)
        attempt = 0
        while True:
            age = self._clock() - enqueued
            if age > self._max_age:
                log.error("dropping notice %s after %.0fs undelivered: %s", notice.key, age, self._last_error)
                return
            try:
                await self._post(payload)
            except _Fatal as exc:
                self._fail(str(exc))
                log.error("ntfy rejected notice %s, dropping: %s", notice.key, exc)
                return
            except _Retryable as exc:
                self._fail(str(exc))
                delay = min(BACKOFF_START * 2**attempt, BACKOFF_MAX)
                attempt += 1
                log.warning("ntfy send of %s failed (%s), retrying in %.0fs", notice.key, exc, delay)
                await self._sleep(delay)
                continue
            self._failing = False
            self._last_success = time.time()
            log.info("sent notice %s", notice.key)
            return

    def _fail(self, error: str) -> None:
        self._failing = True
        self._last_error = error

    async def _post(self, payload: dict[str, Any]) -> None:
        assert self._session is not None
        headers = {"Authorization": f"Bearer {self.cfg.token}"} if self.cfg.token else {}
        try:
            async with self._session.post(self.cfg.server + "/", json=payload, headers=headers) as resp:
                if 200 <= resp.status < 300:
                    return
                text = (await resp.text())[:200]
        except (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError) as exc:
            raise _Retryable(f"{type(exc).__name__}: {exc}") from exc
        error = f"HTTP {resp.status}: {text}"
        if resp.status == 429 or resp.status >= 500:
            raise _Retryable(error)
        raise _Fatal(error)


class HealthPinger:
    def __init__(self, cfg: HealthchecksConfig, *, sleep: Sleep = asyncio.sleep, request_timeout: float = 10) -> None:
        self.cfg = cfg
        self._sleep = sleep
        self._timeout = aiohttp.ClientTimeout(total=request_timeout)
        self._session: aiohttp.ClientSession | None = None
        self._loop_task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._active = False
        self._last_ping_ok: bool | None = None
        self._last_error: str | None = None

    async def start(self) -> None:
        if self.cfg.enabled and self._session is None:
            self._session = aiohttp.ClientSession(timeout=self._timeout)

    async def stop(self) -> None:
        await self._cancel_loop()
        self._active = False
        session, self._session = self._session, None
        if session is not None:
            await session.close()

    async def set_active(self, active: bool) -> None:
        if not self.cfg.enabled:
            return
        async with self._lock:
            if active == self._active:
                return
            self._active = active
            await self.start()
            if active:
                await self._cancel_loop()  # a pending pause retry must not pause the new cook
                self._loop_task = asyncio.create_task(self._ping_loop(), name="healthchecks-ping")
            else:
                await self._cancel_loop()
                # Retried in the background: if the internet is down when the
                # cook ends, a single failed pause would page "Pi is dead".
                self._loop_task = asyncio.create_task(self._pause_with_retry(), name="healthchecks-pause")

    def status(self) -> dict[str, Any]:
        return {
            "enabled": self.cfg.enabled,
            "active": self._active,
            "last_ping_ok": self._last_ping_ok,
            "last_error": self._last_error,
        }

    async def _cancel_loop(self) -> None:
        task, self._loop_task = self._loop_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def _ping_loop(self) -> None:
        while True:
            ok = await self._request("GET", self.cfg.ping_url)
            self._last_ping_ok = ok
            await self._sleep(self.cfg.interval_seconds)

    async def _pause_with_retry(self) -> None:
        uuid = self.cfg.check_uuid
        if not (self.cfg.api_key and uuid):
            return
        url = f"{self.cfg.api_url}/api/v3/checks/{uuid}/pause"
        for attempt in range(PAUSE_ATTEMPTS):
            if await self._request("POST", url, headers={"X-Api-Key": self.cfg.api_key}, data=b""):
                log.info("paused healthchecks check %s", uuid)
                return
            if attempt < PAUSE_ATTEMPTS - 1:
                await self._sleep(PAUSE_RETRY_SECONDS)
        log.error("could not pause healthchecks check %s after %d attempts", uuid, PAUSE_ATTEMPTS)

    async def _request(self, method: str, url: str, **kwargs: Any) -> bool:
        assert self._session is not None
        try:
            async with self._session.request(method, url, **kwargs) as resp:
                if 200 <= resp.status < 300:
                    return True
                error = f"{method} {url}: HTTP {resp.status}: {(await resp.text())[:200]}"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            error = f"{method} {url}: {type(exc).__name__}: {exc}"
        self._last_error = error
        log.warning("healthchecks request failed: %s", error)
        return False
