"""The integration's core/ must stay a byte-for-byte copy of the Pi gateway's modules."""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "custom_components" / "bbq_thermometer" / "core"
COPIED = ["alerts", "config", "cook", "decoder", "device", "models", "presets", "settings", "store", "trend", "units"]


@pytest.mark.parametrize("name", COPIED)
def test_module_is_an_exact_copy(name: str) -> None:
    pi = (ROOT / "bbq" / f"{name}.py").read_bytes()
    ha = (CORE / f"{name}.py").read_bytes()
    assert ha == pi, (f"custom_components/bbq_thermometer/core/{name}.py differs from bbq/{name}.py: "
                      f"copy bbq/{name}.py over it")


def test_only_expected_files_in_core() -> None:
    extra = {p.stem for p in CORE.glob("*.py")} - set(COPIED) - {"__init__"}
    assert not extra, f"unexpected modules in core/: {sorted(extra)}; add them to COPIED or to this test"


def test_probe_count_matches() -> None:
    import bbq  # noqa: PLC0415 - the Pi package, importable from the repo root
    from custom_components.bbq_thermometer import core  # noqa: PLC0415
    assert core.PROBE_COUNT == bbq.PROBE_COUNT
