import pytest

from bbq.config import Config, DeviceConfig
from bbq.decoder import decode, encode
from bbq.gateway import Gateway
from bbq.store import Store

ADDR = "AA:BB:CC:DD:EE:FF"
ADDR2 = "11:22:33:44:55:66"
DEV = "aabbccddeeff"
DEV2 = "112233445566"


class FakeNotifier:
    def __init__(self, enabled=True):
        self.sent = []
        self.cfg = type("C", (), {"enabled": enabled})()

    async def start(self):
        pass

    async def stop(self):
        pass

    def send(self, notice):
        self.sent.append(notice)

    def status(self):
        return {"enabled": self.cfg.enabled, "failing": False, "last_error": None,
                "last_success": None, "pending": 0}


class FakePinger:
    def __init__(self):
        self.calls = []

    async def start(self):
        pass

    async def stop(self):
        pass

    async def set_active(self, active):
        self.calls.append(active)

    def status(self):
        return {"enabled": False, "active": False, "last_ping_ok": None, "last_error": None}


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def frame(*probes):
    probes = probes + (None,) * (4 - len(probes))
    return decode(encode(probes, mac=ADDR))


def dev(gw, device_id=DEV):
    return gw.devices[device_id]


@pytest.fixture
def make_gateway(tmp_path):
    created = []

    def _make(cfg=None, path=None, mono=None, wall=None, devices=(("Smoker", ADDR),), boot_id=None):
        cfg = cfg or Config()
        if devices is not None and not cfg.devices:
            cfg.devices = [DeviceConfig(name, address) for name, address in devices]
        cfg.storage.path = path or str(tmp_path / "bbq.db")
        gw = Gateway(cfg, Store(cfg.storage.path), FakeNotifier(), FakePinger(), source="simulate",
                     clock=mono or Clock(1000.0), wall=wall or Clock(1_765_800_000.0), boot_id=boot_id)
        created.append(gw)
        return gw

    yield _make
    for gw in created:
        try:
            gw.store.close()
        except Exception:
            pass


@pytest.fixture(autouse=True)
def no_swallowed_errors(request, caplog):
    """The 1 s loop and the radio callback log and swallow exceptions so the
    service keeps running; in tests such an exception must fail the test."""
    yield
    if request.node.get_closest_marker("allow_swallowed_errors"):
        return
    swallowed = [r for r in caplog.records
                 if r.name in ("bbq.gateway", "bbq.device") and r.levelname in ("ERROR", "CRITICAL")]
    assert not swallowed, "swallowed exception: " + "; ".join(r.getMessage() for r in swallowed)
