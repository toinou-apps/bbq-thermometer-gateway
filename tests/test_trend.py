import pytest

from bbq.trend import eta_seconds, peak, rate_per_minute, series


def hist(values, step=5.0, start=1000.0, probe=1):
    """History rows like the device keeps: (ts, 4 probes) every `step` s."""
    rows = []
    for i, v in enumerate(values):
        probes = [None, None, None, None]
        probes[probe - 1] = v
        rows.append((start + i * step, tuple(probes)))
    return rows


def test_steady_rise_gives_exact_rate():
    rows = hist([20 + 0.5 * i * 5 / 60 for i in range(241)])  # 0.5 °C/min for 20 min
    pts = series(rows, 0, since=rows[-1][0] - 1200)
    assert rate_per_minute(pts, 300) == pytest.approx(0.5)


def test_rate_ignores_noise():
    import random
    rng = random.Random(3)
    rows = hist([40 + 0.3 * i * 5 / 60 + rng.uniform(-0.4, 0.4) for i in range(241)])
    rate = rate_per_minute(series(rows, 0, since=0), 300)
    assert rate == pytest.approx(0.3, abs=0.03)


def test_only_the_last_window_counts():
    fast_then_slow = [20 + 2 * i * 5 / 60 for i in range(120)]  # 10 min at 2 °C/min
    fast_then_slow += [fast_then_slow[-1] + 0.2 * i * 5 / 60 for i in range(1, 241)]  # 20 min at 0.2
    rows = hist(fast_then_slow)
    pts = series(rows, 0, since=rows[-1][0] - 1200)
    assert rate_per_minute(pts, 300) == pytest.approx(0.2, abs=0.01)


def test_too_little_data_gives_no_rate():
    rows = hist([20, 21, 22, 23])  # 15 s of data
    assert rate_per_minute(series(rows, 0, since=0), 300) is None
    assert rate_per_minute([], 300) is None


def test_unplugged_reading_starts_a_new_run():
    rows = hist([20.0] * 100 + [None] + [50.0, 50.5, 51.0])
    pts = series(rows, 0, since=0)
    assert [v for _, v in pts] == [50.0, 50.5, 51.0]


def test_series_for_other_probe_and_window():
    rows = hist([30.0, 31.0, 32.0], probe=2)
    assert series(rows, 0, since=0) == []
    assert [v for _, v in series(rows, 1, since=1005.0)] == [31.0, 32.0]


def test_eta():
    assert eta_seconds(60.0, 70.0, 0.5) == pytest.approx(1200.0)
    assert eta_seconds(70.0, 70.0, 0.5) is None  # reached
    assert eta_seconds(60.0, 70.0, 0.0) is None  # flat
    assert eta_seconds(60.0, 70.0, -0.3) is None  # falling
    assert eta_seconds(60.0, 70.0, 0.01) is None  # too slow to mean anything
    assert eta_seconds(60.0, 70.0, None) is None


def test_peak():
    assert peak([(0, 10.0), (1, 30.0), (2, 20.0)]) == 30.0
    assert peak([]) is None
