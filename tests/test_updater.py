import json
import os
import subprocess
import tarfile
from pathlib import Path

import pytest

from bbq import __version__
from bbq.config import UpdatesConfig
from bbq.updater import (INSTALLED_FILE, REPO, REQUEST_FILE, STATUS_FILE, CheckTooSoon, UpdateError, Updater, parse_version,
                         tag_text)
from bbq.web import make_app
from conftest import ADDR, DEV, Clock, dev, frame

ROOT = Path(__file__).resolve().parent.parent
H = {"X-BBQ": "1"}


def release(tag="v0.3.0", body="Faster charts."):
    return {"tag_name": tag, "name": f"Version {tag}", "body": body,
            "html_url": f"https://github.com/{REPO}/releases/tag/{tag}", "published_at": "2026-12-20T10:00:00Z"}


def make_updater(tmp_path, latest=None, error=None, current="0.2.0", installer=True, **kw):
    async def fetch():
        if error:
            raise error
        return latest

    return Updater(UpdatesConfig(), tmp_path, current=current, fetch=fetch,
                   installer_present=lambda: installer, clock=kw.get("clock", Clock(1000.0)),
                   wall=kw.get("wall", Clock(1_765_800_000.0)))


def test_versions():
    assert parse_version("v0.10.2") == (0, 10, 2) and parse_version("0.2.0") == (0, 2, 0)
    assert parse_version("v1.2") is None and parse_version("latest") is None and parse_version(None) is None
    assert tag_text("0.2.0") == "v0.2.0" and tag_text("v0.2.0") == "v0.2.0"
    assert parse_version(__version__) is not None


async def test_newer_release_is_available(tmp_path):
    up = make_updater(tmp_path, release("v0.10.0"))
    assert not up.available
    await up.check()
    assert up.available  # 0.10 > 0.2: compared as numbers, not text
    s = up.status()
    assert s["latest"]["version"] == "v0.10.0" and s["latest"]["notes"] == "Faster charts."
    assert s["current"] == "v0.2.0" and s["checked_at"] == 1_765_800_000.0 and s["error"] is None
    assert set(s) == {"enabled", "current", "installed_at", "latest", "available", "checked_at", "error", "can_install",
                      "requested", "after_cook", "job"}


@pytest.mark.parametrize("tag", ["v0.2.0", "v0.1.9", "nightly"])
async def test_same_older_or_odd_release_is_not_offered(tmp_path, tag):
    up = make_updater(tmp_path, release(tag))
    await up.check()
    assert not up.available


async def test_no_release_yet_and_errors(tmp_path):
    up = make_updater(tmp_path, None)
    await up.check()
    assert up.latest is None and up.error is None and not up.available
    up = make_updater(tmp_path, error=RuntimeError("GitHub answered HTTP 403"))
    await up.check()
    assert up.error == "Couldn't check for updates: GitHub answered HTTP 403" and up.checked_at


async def test_long_notes_are_cut(tmp_path):
    up = make_updater(tmp_path, release(body="word " * 400))
    await up.check()
    assert len(up.latest["notes"]) <= 801 and up.latest["notes"].endswith("\u2026")


async def test_manual_check_is_rate_limited(tmp_path):
    clock = Clock(1000.0)
    up = make_updater(tmp_path, release(), clock=clock)
    await up.check_now()
    with pytest.raises(CheckTooSoon):
        await up.check_now()
    clock.t += 31
    await up.check_now()


async def test_disabled_updater(tmp_path):
    up = Updater(UpdatesConfig(check=False), tmp_path, fetch=None)
    assert not up.enabled
    with pytest.raises(UpdateError):
        await up.check_now()
    up = Updater(UpdatesConfig(), tmp_path, fetch=None)
    assert not up.enabled  # no way to go online (simulation)


async def test_request_install_rules(tmp_path):
    up = make_updater(tmp_path, release(), installer=False)
    await up.check()
    with pytest.raises(UpdateError, match="by hand"):
        up.request_install(cooking=False)

    up = make_updater(tmp_path, release("v0.2.0"))
    await up.check()
    with pytest.raises(UpdateError, match="no newer"):
        up.request_install(cooking=False)

    up = make_updater(tmp_path, release())
    await up.check()
    assert up.request_install(cooking=True) == "after_cook"  # waits for the cook to end
    assert not (tmp_path / REQUEST_FILE).exists() and up.status()["after_cook"]
    assert up.cancel_after_cook() and not up.after_cook and not up.cancel_after_cook()

    assert up.request_install(cooking=False) == "now"
    assert json.loads((tmp_path / REQUEST_FILE).read_text())["version"] == "v0.3.0"
    assert up.requested and up.busy and up.status()["requested"]
    with pytest.raises(UpdateError, match="already"):
        up.request_install(cooking=False)


def test_job_status(tmp_path):
    wall = Clock(1_765_800_000.0)
    up = make_updater(tmp_path, wall=wall)
    assert up.job() is None
    (tmp_path / STATUS_FILE).write_text("not json")
    assert up.job() is None
    (tmp_path / STATUS_FILE).write_text(json.dumps({"state": "running", "version": "v0.3.0",
                                                    "message": "Downloading v0.3.0", "at": wall.t - 60}))
    assert up.job() == {"state": "running", "version": "v0.3.0", "message": "Downloading v0.3.0", "at": wall.t - 60}
    assert up.busy
    wall.t += 3600  # still "running" an hour later: it died
    assert up.job()["state"] == "failed" and not up.busy


def test_updated_on_date_is_kept_until_the_version_changes(tmp_path):
    wall = Clock(1_765_800_000.0)
    up = make_updater(tmp_path, wall=wall)
    assert up.status()["installed_at"] is None
    up.note_version()
    assert up.status()["installed_at"] == 1_765_800_000.0
    wall.t += 86400  # restarted the next day: same version, same date
    again = make_updater(tmp_path, wall=wall)
    again.note_version()
    assert again.installed_at == 1_765_800_000.0
    newer = make_updater(tmp_path, wall=wall, current="0.3.0")  # updated
    newer.note_version()
    assert newer.installed_at == wall.t
    (tmp_path / INSTALLED_FILE).write_text("[broken")
    newer.note_version()
    assert newer.installed_at == wall.t


def test_updated_on_date_without_a_writable_folder(tmp_path):
    up = make_updater(tmp_path / "missing")
    up.note_version()  # logs a warning, never raises
    assert up.installed_at == 1_765_800_000.0


# web ------------------------------------------------------------------------

@pytest.fixture
async def client(aiohttp_client, make_gateway, tmp_path):
    gw = make_gateway()
    gw.updater = make_updater(tmp_path, release())
    c = await aiohttp_client(make_app(gw))
    c.gw = gw
    return c


async def test_web_check_and_install(client, tmp_path):
    resp = await client.post("/api/update/check", json={}, headers=H)
    assert resp.status == 200
    assert (await resp.json())["update"]["available"]
    assert (await client.post("/api/update/check", json={}, headers=H)).status == 429

    state = await (await client.get("/api/state")).json()
    assert state["update"]["latest"]["version"] == "v0.3.0"

    assert (await client.post("/api/update/install", json={})).status == 403  # CSRF header required
    client.gw.on_frame(ADDR, frame(110.0, 60.0), -60)
    await client.post(f"/api/devices/{DEV}/cook/start", json={}, headers=H)
    assert dev(client.gw).tracker.active
    resp = await client.post("/api/update/install", json={}, headers=H)
    assert resp.status == 200 and (await resp.json())["when"] == "after_cook"
    client.gw.tick()
    assert not (tmp_path / REQUEST_FILE).exists()  # still cooking

    resp = await client.post("/api/update/cancel", json={}, headers=H)
    assert (await resp.json())["changed"] is True
    await client.post("/api/update/install", json={}, headers=H)
    await client.post(f"/api/devices/{DEV}/cook/end", json={}, headers=H)
    client.gw.tick()  # the cook ended: the planned update starts by itself
    assert (tmp_path / REQUEST_FILE).exists() and not client.gw.updater.after_cook

    (tmp_path / REQUEST_FILE).unlink()
    resp = await client.post("/api/update/install", json={}, headers=H)
    assert resp.status == 200 and (await resp.json())["when"] == "now"
    assert (tmp_path / REQUEST_FILE).exists()


async def test_planned_update_waits_for_a_check_after_restart(tmp_path):
    up = make_updater(tmp_path, release())
    await up.check()
    up.request_install(cooking=True)
    again = make_updater(tmp_path, release())  # the Pi restarted during the cook
    again.install_if_waiting(cooking=False)
    assert again.after_cook and not (tmp_path / REQUEST_FILE).exists()  # not checked yet: wait
    await again.check()
    again.install_if_waiting(cooking=False)
    assert not again.after_cook and (tmp_path / REQUEST_FILE).exists()


async def test_planned_update_that_is_no_longer_needed(tmp_path):
    up = make_updater(tmp_path, release())
    await up.check()
    up.request_install(cooking=True)
    done = make_updater(tmp_path, release("v0.3.0"), current="0.3.0")  # updated by hand meanwhile
    await done.check()
    done.install_if_waiting(cooking=False)
    assert not done.after_cook and not (tmp_path / REQUEST_FILE).exists() and done.error is None


async def test_default_gateway_never_goes_online(make_gateway):
    gw = make_gateway()
    s = gw.state()["update"]
    assert not s["enabled"] and not s["can_install"] and s["latest"] is None


# deploy ---------------------------------------------------------------------

def test_units_and_installer_agree():
    path_unit = (ROOT / "deploy" / "bbq-update.path").read_text()
    service = (ROOT / "deploy" / "bbq-update.service").read_text()
    install = (ROOT / "deploy" / "install.sh").read_text()
    script = (ROOT / "deploy" / "update.sh").read_text()
    assert f"PathExists=/var/lib/bbq/{REQUEST_FILE}" in path_unit
    assert "ExecStart=/usr/local/lib/bbq/update.sh" in service and "Type=oneshot" in service
    assert "/usr/local/lib/bbq/update.sh" in install and "enable --now bbq-update.path" in install
    assert f'REPO="{REPO}"' in script
    assert "User=" not in service  # must run as root to install


def run_update(tmp_path, tag="v9.9.9", install_ok=True, api_fails=False):
    """Run deploy/update.sh with fake curl and systemctl; return (exit code, status, log)."""
    state = tmp_path / "state"
    state.mkdir()
    (state / REQUEST_FILE).write_text("{}")
    # A release tarball whose installer only leaves a mark.
    src = tmp_path / "pkg" / f"bbq-thermometer-gateway-{tag.lstrip('v')}"
    (src / "deploy").mkdir(parents=True)
    (src / "deploy" / "install.sh").write_text(
        f"echo installing; touch {tmp_path}/installed; exit {0 if install_ok else 1}\n")
    tarball = tmp_path / "release.tar.gz"
    with tarfile.open(tarball, "w:gz") as tar:
        tar.add(src, arcname=src.name)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # Built outside the f-string below: Python 3.11 allows no backslash inside an f-string expression.
    api_reply = "exit 22" if api_fails else "echo '{\"tag_name\": \"%s\"}'" % tag
    (bin_dir / "curl").write_text(f"""#!/usr/bin/env bash
out=""; url=""
while [[ $# -gt 0 ]]; do case "$1" in -o) out="$2"; shift 2;; -H|--retry|--max-time) shift 2;; -*) shift;; *) url="$1"; shift;; esac; done
echo "$url" >> {tmp_path}/urls
case "$url" in
  *api.github.com*) {api_reply};;
  *archive/refs/tags/*) cp {tarball} "$out";;
  *) exit 22;;
esac
""")
    (bin_dir / "systemctl").write_text(f"#!/usr/bin/env bash\necho \"$@\" >> {tmp_path}/systemctl\n")
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "BBQ_STATE_DIR": str(state)}
    result = subprocess.run(["bash", str(ROOT / "deploy" / "update.sh")], env=env, capture_output=True,
                            text=True, timeout=60)
    assert not (state / REQUEST_FILE).exists()  # removed, or the path unit would start it again and again
    status = json.loads((state / STATUS_FILE).read_text())
    return result.returncode, status, result.stdout + result.stderr


def test_update_script_installs_latest_release(tmp_path):
    code, status, log = run_update(tmp_path)
    assert code == 0, log
    assert status["state"] == "done" and status["version"] == "v9.9.9"
    assert (tmp_path / "installed").exists()
    urls = (tmp_path / "urls").read_text()
    assert f"https://api.github.com/repos/{REPO}/releases/latest" in urls
    assert f"https://github.com/{REPO}/archive/refs/tags/v9.9.9.tar.gz" in urls


def test_update_script_reports_failures(tmp_path):
    code, status, _ = run_update(tmp_path, install_ok=False)
    assert code == 1 and status["state"] == "failed" and "journalctl -u bbq-update" in status["message"]
    assert "restart bbq" in (tmp_path / "systemctl").read_text()


def test_update_script_offline(tmp_path):
    code, status, _ = run_update(tmp_path, api_fails=True)
    assert code == 1 and status["state"] == "failed" and "internet" in status["message"]


def test_update_script_rejects_odd_tag(tmp_path):
    code, status, _ = run_update(tmp_path, tag="v1; rm -rf /")
    assert code == 1 and status["state"] == "failed"
    assert not (tmp_path / "installed").exists()
