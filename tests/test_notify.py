from __future__ import annotations

import asyncio
import json

import pytest
from aiohttp import web

from bbq.config import HealthchecksConfig, NtfyConfig
from bbq.models import Action, Notice
from bbq.notify import HealthPinger, Notifier, build_payload

UUID = "0f3c2a1b-1234-4abc-9def-0123456789ab"


class FakeServer:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.statuses: list[int] = []
        self.app = web.Application()
        self.app.router.add_route("*", "/{tail:.*}", self.handle)

    async def handle(self, request: web.Request) -> web.Response:
        body = await request.read()
        self.requests.append(
            {"method": request.method, "path": request.path, "headers": dict(request.headers), "body": body}
        )
        status = self.statuses.pop(0) if self.statuses else 200
        return web.Response(status=status, text="nope" * 100 if status >= 400 else "ok")


class FakeSleep:
    def __init__(self, clock: FakeClock | None = None) -> None:
        self.delays: list[float] = []
        self.clock = clock

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)
        if self.clock:
            self.clock.now += delay
        await asyncio.sleep(0)


class GatedSleep:
    """Records delays and blocks until the test releases a tick."""

    def __init__(self) -> None:
        self.delays: list[float] = []
        self.gate: asyncio.Queue[None] = asyncio.Queue()

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)
        await self.gate.get()


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def wait_for(cond, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not cond():
        if loop.time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.005)


async def settle(n: int = 20) -> None:
    for _ in range(n):
        await asyncio.sleep(0.005)


@pytest.fixture
async def fake(aiohttp_server):
    srv = FakeServer()
    server = await aiohttp_server(srv.app)
    srv.url = str(server.make_url("")).rstrip("/")
    return srv


@pytest.fixture
async def make_notifier(fake):
    created: list[Notifier] = []

    async def factory(token: str = "", topic: str = "bbq_test", **kwargs) -> Notifier:
        n = Notifier(NtfyConfig(server=fake.url, topic=topic, token=token), **kwargs)
        await n.start()
        created.append(n)
        return n

    yield factory
    for n in created:
        await n.stop()


def notice(key: str = "target:1", **kw) -> Notice:
    return Notice(key=key, title=kw.pop("title", "Done"), message=kw.pop("message", "Probe 1 at 95C"), **kw)


# --- payload -----------------------------------------------------------------

def test_payload_minimal():
    cfg = NtfyConfig(topic="t")
    p = build_payload(cfg, notice(priority=5, tags=("fire", "meat_on_bone")))
    assert p == {"topic": "t", "title": "Done", "message": "Probe 1 at 95C", "priority": 5,
                 "tags": ["fire", "meat_on_bone"]}
    assert "click" not in p and "actions" not in p


def test_payload_click_and_actions():
    cfg = NtfyConfig(topic="t")
    actions = (
        Action("view", "Open", "http://pi/"),
        Action("http", "Snooze", "http://pi/api/snooze", method="POST", clear=False),
        Action("http", "Ack", "http://pi/api/ack", method="PUT"),
        Action("view", "Extra", "http://pi/extra"),
    )
    p = build_payload(cfg, notice(click="http://pi/", actions=actions))
    assert p["click"] == "http://pi/"
    assert p["priority"] == 3 and p["tags"] == []
    assert p["actions"] == [
        {"action": "view", "label": "Open", "url": "http://pi/", "clear": True},
        {"action": "http", "label": "Snooze", "url": "http://pi/api/snooze", "clear": False,
         "method": "POST", "headers": {"X-BBQ": "1"}},
        {"action": "http", "label": "Ack", "url": "http://pi/api/ack", "clear": True,
         "method": "PUT", "headers": {"X-BBQ": "1"}},
    ]


# --- Notifier ----------------------------------------------------------------

async def test_send_success_with_token(fake, make_notifier):
    n = await make_notifier(token="tk_secret")
    n.send(notice())
    await wait_for(lambda: len(fake.requests) == 1)
    req = fake.requests[0]
    assert req["method"] == "POST" and req["path"] == "/"
    assert req["headers"]["Authorization"] == "Bearer tk_secret"
    body = json.loads(req["body"])
    assert body["topic"] == "bbq_test" and body["title"] == "Done"
    await wait_for(lambda: n.status()["last_success"] is not None)
    st = n.status()
    assert st == {"enabled": True, "failing": False, "last_error": None,
                  "last_success": st["last_success"], "pending": 0}


async def test_no_auth_header_without_token(fake, make_notifier):
    n = await make_notifier()
    n.send(notice())
    await wait_for(lambda: len(fake.requests) == 1)
    assert "Authorization" not in fake.requests[0]["headers"]


async def test_retry_on_500_then_success(fake, make_notifier):
    sleep = FakeSleep()
    n = await make_notifier(sleep=sleep)
    fake.statuses = [500]
    n.send(notice())
    await wait_for(lambda: len(fake.requests) == 2)
    await wait_for(lambda: n.status()["last_success"] is not None)
    assert sleep.delays == [5]
    st = n.status()
    assert st["failing"] is False and "500" in st["last_error"]


async def test_retry_on_429_with_backoff(fake, make_notifier):
    sleep = FakeSleep()
    n = await make_notifier(sleep=sleep)
    fake.statuses = [429, 429, 429, 429, 429, 429]
    n.send(notice())
    await wait_for(lambda: len(fake.requests) == 7)
    await wait_for(lambda: n.status()["pending"] == 0)
    assert sleep.delays == [5, 10, 20, 40, 60, 60]
    assert n.status()["failing"] is False


async def test_400_dropped_without_retry(fake, make_notifier):
    sleep = FakeSleep()
    n = await make_notifier(sleep=sleep)
    fake.statuses = [400]
    n.send(notice())
    await wait_for(lambda: len(fake.requests) == 1)
    await wait_for(lambda: n.status()["failing"])
    await settle()
    assert len(fake.requests) == 1 and sleep.delays == []
    st = n.status()
    assert st["pending"] == 0
    assert st["last_error"].startswith("HTTP 400")
    assert len(st["last_error"]) <= len("HTTP 400: ") + 200


async def test_drop_after_max_age(fake, make_notifier):
    clock = FakeClock()
    sleep = FakeSleep(clock)
    n = await make_notifier(sleep=sleep, clock=clock, max_age_seconds=30)
    fake.statuses = [503] * 50
    n.send(notice("a"))
    await wait_for(lambda: n.status()["pending"] == 0)
    # attempts at age 0, 5, 15 then age 35 > 30 -> dropped
    assert len(fake.requests) == 3
    assert sleep.delays == [5, 10, 20]
    assert n.status()["failing"] is True
    # Next notice still goes through once the server recovers.
    fake.statuses = []
    n.send(notice("b"))
    await wait_for(lambda: len(fake.requests) == 4)
    await wait_for(lambda: n.status()["failing"] is False)


async def test_network_error_retried(unused_tcp_port):
    port = unused_tcp_port
    sleep = FakeSleep()
    clock = FakeClock()
    sleep.clock = clock
    n = Notifier(NtfyConfig(server=f"http://127.0.0.1:{port}", topic="t"), sleep=sleep, clock=clock,
                 max_age_seconds=12)
    await n.start()
    try:
        n.send(notice())
        await wait_for(lambda: len(sleep.delays) >= 2 and n.status()["pending"] == 0)
        assert sleep.delays == [5, 10]
        assert n.status()["failing"] is True and n.status()["last_error"]
    finally:
        await n.stop()


async def test_disabled_sends_nothing(fake, make_notifier):
    n = await make_notifier(topic="")
    n.send(notice())
    await settle()
    assert fake.requests == []
    assert n.status()["enabled"] is False and n.status()["pending"] == 0


async def test_order_preserved(fake, make_notifier):
    sleep = FakeSleep()
    n = await make_notifier(sleep=sleep)
    fake.statuses = [500, 500]
    n.send(notice("first", title="one"))
    n.send(notice("second", title="two"))
    await wait_for(lambda: len(fake.requests) == 4)
    titles = [json.loads(r["body"])["title"] for r in fake.requests]
    assert titles == ["one", "one", "one", "two"]


async def test_stop_safe_without_start_and_twice():
    n = Notifier(NtfyConfig(topic="t"))
    await n.stop()
    await n.start()
    await n.stop()
    await n.stop()
    p = HealthPinger(HealthchecksConfig(ping_url=f"https://hc-ping.com/{UUID}"))
    await p.stop()
    await p.start()
    await p.stop()
    await p.stop()


# --- HealthPinger ------------------------------------------------------------

@pytest.fixture
async def make_pinger(fake):
    created: list[HealthPinger] = []

    async def factory(api_key: str = "key123", ping_url: str | None = None) -> tuple[HealthPinger, GatedSleep]:
        cfg = HealthchecksConfig(
            ping_url=f"{fake.url}/ping/{UUID}" if ping_url is None else ping_url,
            api_key=api_key, api_url=fake.url, interval_seconds=60,
        )
        sleep = GatedSleep()
        p = HealthPinger(cfg, sleep=sleep)
        await p.start()
        created.append(p)
        return p, sleep

    yield factory
    for p in created:
        await p.stop()


def pings(fake) -> list[dict]:
    return [r for r in fake.requests if r["method"] == "GET"]


def pauses(fake) -> list[dict]:
    return [r for r in fake.requests if r["method"] == "POST"]


async def test_pinger_pings_on_activation_and_interval(fake, make_pinger):
    p, sleep = await make_pinger()
    await p.set_active(True)
    await wait_for(lambda: len(pings(fake)) == 1)
    assert fake.requests[0]["path"] == f"/ping/{UUID}"
    await wait_for(lambda: sleep.delays == [60])
    sleep.gate.put_nowait(None)
    await wait_for(lambda: len(pings(fake)) == 2)
    st = p.status()
    assert st == {"enabled": True, "active": True, "last_ping_ok": True, "last_error": None}


async def test_pinger_pauses_on_deactivation(fake, make_pinger):
    p, _ = await make_pinger()
    await p.set_active(True)
    await wait_for(lambda: len(pings(fake)) == 1)
    await p.set_active(False)
    await wait_for(lambda: len(pauses(fake)) == 1)
    req = pauses(fake)[0]
    assert req["path"] == f"/api/v3/checks/{UUID}/pause"
    assert req["headers"]["X-Api-Key"] == "key123"
    assert req["body"] == b""
    assert p.status()["active"] is False


async def test_pinger_no_pause_without_api_key(fake, make_pinger):
    p, _ = await make_pinger(api_key="")
    await p.set_active(True)
    await wait_for(lambda: len(pings(fake)) == 1)
    await p.set_active(False)
    await settle()
    assert pauses(fake) == []


async def test_pinger_idempotent(fake, make_pinger):
    p, sleep = await make_pinger()
    await p.set_active(True)
    await p.set_active(True)
    await wait_for(lambda: len(pings(fake)) == 1)
    await settle()
    assert len(pings(fake)) == 1 and len(sleep.delays) == 1
    await p.set_active(False)
    await p.set_active(False)
    await settle()
    assert len(pauses(fake)) == 1
    # Reactivating pings again immediately.
    await p.set_active(True)
    await wait_for(lambda: len(pings(fake)) == 2)


async def test_pinger_survives_500(fake, make_pinger):
    p, sleep = await make_pinger()
    fake.statuses = [500]
    await p.set_active(True)
    await wait_for(lambda: p.status()["last_ping_ok"] is False)
    assert "500" in p.status()["last_error"]
    sleep.gate.put_nowait(None)
    await wait_for(lambda: p.status()["last_ping_ok"] is True)
    assert len(pings(fake)) == 2


async def test_pinger_disabled_noop(fake, make_pinger):
    p, _ = await make_pinger(ping_url="")
    await p.set_active(True)
    await p.set_active(False)
    await settle()
    assert fake.requests == []
    assert p.status() == {"enabled": False, "active": False, "last_ping_ok": None, "last_error": None}


async def test_pinger_retries_failed_pause(fake, make_pinger):
    # Review finding #11: internet down at cook end must not leave the check unpaused.
    p, sleep = await make_pinger()
    await p.set_active(True)
    await wait_for(lambda: len(pings(fake)) == 1)
    await wait_for(lambda: sleep.delays == [60])
    fake.statuses = [503]
    await p.set_active(False)
    await wait_for(lambda: len(pauses(fake)) == 1)
    await wait_for(lambda: len(sleep.delays) == 2)  # waiting PAUSE_RETRY_SECONDS
    sleep.gate.put_nowait(None)
    await wait_for(lambda: len(pauses(fake)) == 2)
    await settle()
    assert len(pauses(fake)) == 2  # stopped retrying after success


async def test_pinger_reactivation_cancels_pending_pause(fake, make_pinger):
    p, sleep = await make_pinger()
    await p.set_active(True)
    await wait_for(lambda: len(pings(fake)) == 1)
    fake.statuses = [503]
    await p.set_active(False)
    await wait_for(lambda: len(pauses(fake)) == 1)
    await p.set_active(True)  # new cook before the retry
    await wait_for(lambda: len(pings(fake)) == 2)
    sleep.gate.put_nowait(None)
    await settle()
    assert len(pauses(fake)) == 1
