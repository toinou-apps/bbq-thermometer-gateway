"""The real service as a process: CLI, config file, HTTP API, ntfy over HTTP, signals, restart."""

import asyncio
import json
import signal
import sys
from pathlib import Path

import aiohttp
from aiohttp import web

ROOT = Path(__file__).resolve().parent.parent
H = {"X-BBQ": "1"}


class Service:
    def __init__(self, config: Path, port: int):
        self.config, self.base, self.proc = config, f"http://127.0.0.1:{port}", None

    async def start(self, http: aiohttp.ClientSession) -> None:
        self.proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "bbq", "--config", str(self.config), "--simulate", "--speed", "60",
            cwd=ROOT, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        for _ in range(100):
            try:
                async with http.get(self.base + "/healthz") as resp:
                    if resp.status == 200:
                        return
            except aiohttp.ClientError:
                assert self.proc.returncode is None, (await self.proc.stdout.read()).decode()
            await asyncio.sleep(0.1)
        raise AssertionError("service did not come up")

    async def stop(self) -> str:
        self.proc.send_signal(signal.SIGTERM)
        out, _ = await asyncio.wait_for(self.proc.communicate(), 10)
        assert self.proc.returncode == 0, out.decode()
        return out.decode()


async def wait_for(check, what: str, timeout: float = 10):
    for _ in range(int(timeout / 0.1)):
        value = await check()
        if value:
            return value
        await asyncio.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what}")


async def test_alert_reaches_ntfy_and_survives_a_restart(aiohttp_server, unused_tcp_port, tmp_path):
    received = []

    async def ntfy(request):
        received.append({"auth": request.headers.get("Authorization"), **(await request.json())})
        return web.json_response({"id": "x"})

    app = web.Application()
    app.router.add_post("/", ntfy)
    fake = await aiohttp_server(app)

    config = tmp_path / "config.toml"
    config.write_text(f"""
[web]
host = "127.0.0.1"
port = {unused_tcp_port}
public_url = "http://127.0.0.1:{unused_tcp_port}"
[storage]
path = "{tmp_path / 'bbq.db'}"
sample_seconds = 1
[alerts]
repeat_minutes = 60.0
[ntfy]
server = "{str(fake.make_url('')).rstrip('/')}"
topic = "bbq-test"
token = "tk_test"
""")
    svc = Service(config, unused_tcp_port)

    async with aiohttp.ClientSession() as http:
        async def state():
            async with http.get(svc.base + "/api/state") as resp:
                return await resp.json()

        async def cooking():
            devices = (await state())["devices"]
            return devices[0] if devices and devices[0]["cook"]["active"] else None

        await svc.start(http)
        device = await wait_for(cooking, "the cook to start by itself")
        probes = f"{svc.base}/api/devices/{device['id']}/probes"

        # The simulated pit is already above 10 °C, so this alerts straight away.
        async with http.post(f"{probes}/1", json={"name": "Pit", "mode": "target", "target": 10}, headers=H) as resp:
            assert resp.status == 200

        async def got():
            return received[0] if received else None

        notice = await wait_for(got, "the notification at ntfy")
        assert notice["title"] == "Pit reached 10 °C" and notice["priority"] == 5
        assert notice["topic"] == "bbq-test" and notice["auth"] == "Bearer tk_test"

        # Press the notification's button exactly as the ntfy app would.
        action = next(a for a in notice["actions"] if a["label"] == "Acknowledge")
        async with http.request(action["method"], action["url"], headers=action["headers"]) as resp:
            assert await resp.json() == {"ok": True, "changed": True}

        log = await svc.stop()
        assert "Traceback" not in log and "ERROR" not in log

        await svc.start(http)
        resumed = await wait_for(cooking, "the cook to resume")
        assert resumed["cook"]["id"] == device["cook"]["id"]
        pit = resumed["probes"][0]
        assert (pit["name"], pit["target"], pit["reached"], pit["acked"]) == ("Pit", 10.0, True, True)
        async with http.get(f"{svc.base}/api/cooks/{resumed['cook']['id']}/samples") as resp:
            assert len((await resp.json())["samples"]) >= 1
        await asyncio.sleep(1.5)
        assert len(received) == 1, [n["title"] for n in received]  # the restart did not page again
        log = await svc.stop()
        assert "Traceback" not in log and "ERROR" not in log
    assert json.dumps(received[0])  # payload is plain JSON
