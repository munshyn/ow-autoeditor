from owae.cutlist import cut_list


def test_pads_hud():
    assert cut_list([[10, 20]], [], 100) == [(9.0, 21.0)]


def test_short_gap_not_cut():
    assert cut_list([[10, 20], [22, 30]], [], 100) == [(9.0, 31.0)]


def test_tiny_stretch_dropped_unless_moment():
    assert cut_list([[10, 20], [50, 51]], [], 100) == [(9.0, 21.0)]
    assert cut_list([[10, 20], [50, 51]], [50.5], 100) == [(9.0, 21.0), (47.5, 52.5)]


def test_moment_in_gap_is_kept():
    assert cut_list([[10, 20], [40, 50]], [30.0], 100) == [(9.0, 21.0), (27.0, 32.0), (39.0, 51.0)]


def test_no_hud_keeps_everything():
    assert cut_list([], [12.0], 100) == [(0.0, 100.0)]


def test_clamped():
    assert cut_list([[0, 5], [96, 100]], [], 100) == [(0.0, 6.0), (95.0, 100.0)]


def test_death_ends_its_part_soon_after():
    """After a death the game keeps showing a HUD (health 0) before the respawn banner: cut 2 s after it."""
    assert cut_list([[20.5, 65.25], [73.5, 134.25]], [61.9], 200, deaths=[61.9]) == [(19.5, 63.9), (72.5, 135.25)]


def test_lead_pad_separate_from_trailing_pad():
    assert cut_list([[10, 20]], [], 100, lead_pad=0.3) == [(9.7, 21.0)]


def test_death_without_hud_loss_soon_after_keeps_the_rest():
    """If the HUD stays up long after a death (missed respawn screen), keep that play: don't drop minutes."""
    assert cut_list([[173, 580]], [226.3], 600, deaths=[226.3], lead_pad=0.3) == [(172.7, 581.0)]


def test_hud_blip_in_dead_time_is_ignored():
    """A 0.8 s 'HUD' blip during the killcam (banner missed) must not pull the killcam back in."""
    assert cut_list([[10, 20], [30, 30.8], [33, 60]], [], 100, lead_pad=0.3) == [(9.7, 21.0), (32.7, 61.0)]
