from bbq.config import CookConfig
from bbq.cook import CookTracker

CFG = CookConfig()  # stale 30 s, lost 5 min, auto end 120 min, gap 30 min


def test_starts_on_first_frame_with_probe():
    t = CookTracker(CFG, now=0)
    assert not t.on_frame(1, has_probe=False)
    assert t.on_frame(2, has_probe=True)
    t.started(2)
    assert not t.on_frame(3, has_probe=True)


def test_link_and_lost_contact():
    t = CookTracker(CFG, now=0)
    assert not t.link_up(0)
    t.on_frame(10, True)
    t.started(10)
    assert t.link_up(39)
    assert not t.link_up(40)
    assert not t.lost_contact(309)
    assert t.lost_contact(310)


def test_lost_contact_counts_from_boot_after_restart():
    t = CookTracker(CFG, now=1000, active=True)
    assert not t.lost_contact(1299)
    assert t.lost_contact(1300)


def test_auto_end():
    t = CookTracker(CFG, now=0)
    t.on_frame(0, True)
    t.started(0)
    assert not t.should_auto_end(7199)
    assert t.should_auto_end(7200)
    t.ended(manual=False)
    assert not t.blocked
    assert t.on_frame(7300, True)


def test_manual_start_while_silent_counts_from_cook_start():
    # Review finding #1: Start cook with the thermometer still off must not
    # auto-end immediately or page "lost contact".
    t = CookTracker(CFG, now=0)
    t.on_frame(0, True)  # heard 3 hours ago
    t.started(0)
    t.ended(manual=False)
    t.started(3 * 3600)
    assert not t.should_auto_end(3 * 3600 + 1)
    assert not t.lost_contact(3 * 3600 + 1)
    assert t.lost_contact(3 * 3600 + 300)

    fresh = CookTracker(CFG, now=0)  # booted 3 h ago, never heard it
    fresh.started(3 * 3600)
    assert not fresh.should_auto_end(3 * 3600 + 1)


def test_manual_end_blocks_until_gap():
    t = CookTracker(CFG, now=0)
    t.on_frame(0, True)
    t.started(0)
    t.ended(manual=True)
    for now in range(1, 3600, 5):
        assert not t.on_frame(now, True)
    assert t.on_frame(3596 + 1800, True)


def test_block_is_not_persisted_across_restart():
    # Review finding #2: a restart clears the block so the next cook starts.
    t = CookTracker(CFG, now=0)
    assert not t.blocked
    assert t.on_frame(60, True)


def test_manual_start_clears_block():
    t = CookTracker(CFG, now=0)
    t.on_frame(0, True)
    t.started(0)
    t.ended(manual=True)
    t.started(10)
    assert t.active and not t.blocked
