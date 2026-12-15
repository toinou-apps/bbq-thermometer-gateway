import subprocess
from pathlib import Path

from bbq.config import Config, load

ROOT = Path(__file__).resolve().parent.parent


def test_example_config_matches_defaults():
    assert load(ROOT / "config.example.toml") == Config()


def test_install_sed_fills_topic_and_url(tmp_path):
    # Same sed expressions as deploy/install.sh.
    out = subprocess.run(
        ["sed", "-e", 's|^topic = ""|topic = "bbq-0123456789abcdef0123"|',
         "-e", 's|^public_url = "http://bbq-pi:8080"|public_url = "http://mypi:8080"|',
         str(ROOT / "config.example.toml")],
        check=True, capture_output=True, text=True,
    ).stdout
    path = tmp_path / "config.toml"
    path.write_text(out)
    cfg = load(path)
    assert cfg.ntfy.topic == "bbq-0123456789abcdef0123"
    assert cfg.web.public_url == "http://mypi:8080"


def test_service_unit_points_at_installed_paths():
    unit = (ROOT / "deploy" / "bbq.service").read_text()
    assert "ExecStart=/opt/bbq/.venv/bin/python -m bbq --config /etc/bbq/config.toml" in unit
    assert "StateDirectory=bbq" in unit  # matches default [storage] path /var/lib/bbq
    # Run outside /opt/bbq so the installed package (not the source copy) is imported.
    assert "WorkingDirectory=-/var/lib/bbq" in unit
    assert "RestartPreventExitStatus=2" in unit  # config errors exit 2
    assert Config().storage.path.startswith("/var/lib/bbq/")


def test_config_error_exits_2(tmp_path):
    import sys
    path = tmp_path / "bad.toml"
    path.write_text("web = 1\n")
    result = subprocess.run([sys.executable, "-m", "bbq", "--config", str(path)],
                            capture_output=True, text=True, cwd=ROOT, timeout=30)
    assert result.returncode == 2
    assert "must be a table" in result.stderr
