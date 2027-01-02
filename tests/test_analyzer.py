import cv2
import numpy as np

from owae.analyzer import GRAPPLE_ICON, analyze
from owae.config import ROOT

TPL = ROOT / "assets" / "grapple_ready.png"
NAME = ROOT / "tests" / "fixtures" / "name_2023.png"


def _video(path, dx, dy, grapple_at=(4.0, 6.5), seconds=10, fps=10):
    """1080p video with the grapple icon drawn dx/dy px off its usual spot: white (ready),
    orange (on cooldown) between grapple_at[0] and grapple_at[1]."""
    ready = cv2.imread(str(ROOT / "tests" / "fixtures" / "grapple_ready_icon.png"))   # a real ready icon
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (1920, 1080))
    y0, x0 = GRAPPLE_ICON[0] + dy, GRAPPLE_ICON[2] + dx
    for i in range(seconds * fps):
        f = np.full((1080, 1920, 3), 40, np.uint8)
        icon = ready.copy()
        t = i / fps
        if grapple_at[0] <= t < grapple_at[1]:
            icon = np.zeros_like(icon); icon[...] = (30, 120, 240)   # orange cooldown square
        f[y0:y0 + icon.shape[0], x0:x0 + icon.shape[1]] = icon
        w.write(f)
    w.release()
    return path


def test_grapple_found_where_old_clips_draw_it(tmp_path):
    a = analyze(_video(tmp_path / "old.mp4", 15, 7), NAME, TPL, samples_per_second=10)
    assert a.is_widow
    assert len(a.grapples) == 1 and 3.5 <= a.grapples[0] <= 4.5


def test_grapple_still_found_at_usual_spot(tmp_path):
    a = analyze(_video(tmp_path / "new.mp4", 0, 0), NAME, TPL, samples_per_second=10)
    assert a.is_widow and len(a.grapples) == 1


# --- 2026 kill feed ------------------------------------------------------------
from owae.analyzer import LAYOUT_2023, LAYOUT_2026, feed_hits  # noqa: E402

F = ROOT / "tests" / "fixtures"
NAME26 = F / "name_2026.png"


def _gray(p):
    return cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)


def test_2026_feed_two_kills():
    kills, deaths = feed_hits(cv2.imread(str(F / "feed2026_99.jpg")), _gray(NAME26), LAYOUT_2026, 0.70)
    assert len(kills) == 2 and deaths == []


def test_2026_feed_one_kill_among_others():
    kills, deaths = feed_hits(cv2.imread(str(F / "feed2026_200.jpg")), _gray(NAME26), LAYOUT_2026, 0.70)
    assert len(kills) == 1 and deaths == []


def test_2026_feed_death():
    kills, deaths = feed_hits(cv2.imread(str(F / "feed2026_death.jpg")), _gray(NAME26), LAYOUT_2026, 0.70)
    assert kills == [] and len(deaths) == 1


def test_old_template_finds_nothing_in_2026_feed():
    kills, deaths = feed_hits(cv2.imread(str(F / "feed2026_99.jpg")), _gray(NAME), LAYOUT_2023, 0.70)
    assert kills == [] and deaths == []


def test_analyze_counts_2026_kills(tmp_path):
    """2 s of a blank frame, then 3 s of the 99.5 s frame: its 2 entries appear and are counted once."""
    frame = cv2.imread(str(F / "feed2026_99.jpg"))
    p = tmp_path / "v.mp4"
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), 10, (1920, 1080))
    for i in range(50):
        w.write(frame if i >= 20 else np.full_like(frame, 40))
    w.release()
    a = analyze(p, NAME, TPL, samples_per_second=10, name_tpl_2026_path=NAME26)
    assert len(a.kills) == 2 and all(1.9 <= k <= 2.2 for k in a.kills) and a.feed == "2026"


# --- HUD timeline -----------------------------------------------------------------
from owae.heroes import crop, hud_present  # noqa: E402


def test_hud_present_in_play():
    assert hud_present(crop(cv2.imread(str(F / "feed2026_99.jpg"))))


def test_hud_absent_on_death_screen():
    assert not hud_present(crop(cv2.imread(str(F / "hud_off_death.jpg"))))


def test_hud_absent_on_black():
    assert not hud_present(crop(np.zeros((1080, 1920, 3), np.uint8)))


def test_analyze_hud_stretches(tmp_path):
    """3 s HUD, 4 s death screen, 3 s HUD -> two stretches."""
    on, off = cv2.imread(str(F / "feed2026_99.jpg")), cv2.imread(str(F / "hud_off_death.jpg"))
    p = tmp_path / "v.mp4"
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), 10, (1920, 1080))
    for i in range(100):
        w.write(off if 30 <= i < 70 else on)
    w.release()
    a = analyze(p, NAME, TPL, samples_per_second=10)
    assert len(a.hud) == 2
    assert a.hud[0][0] == 0 and 2.5 <= a.hud[0][1] <= 3.5 and 6.5 <= a.hud[1][0] <= 7.5


# --- respawn / killcam banner: the HUD on screen isn't the player's own play ---------
from owae.analyzer import load_mask_template, respawn_banner  # noqa: E402

RESPAWN = ROOT / "assets" / "respawn_2026.png"


def test_respawn_banner_on_spectate_and_killcam():
    tpl = load_mask_template(RESPAWN)
    assert respawn_banner(cv2.imread(str(F / "respawn_2026.jpg")), tpl)
    assert respawn_banner(cv2.imread(str(F / "killcam_2026.jpg")), tpl)


def test_no_respawn_banner_in_play():
    tpl = load_mask_template(RESPAWN)
    for n in ("feed2026_99.jpg", "feed2026_200.jpg", "feed2026_death.jpg"):
        assert not respawn_banner(cv2.imread(str(F / n)), tpl)


def test_respawn_counts_as_no_hud(tmp_path):
    on, spec = cv2.imread(str(F / "feed2026_99.jpg")), cv2.imread(str(F / "respawn_2026.jpg"))
    p = tmp_path / "v.mp4"
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), 10, (1920, 1080))
    for i in range(100):
        w.write(spec if 30 <= i < 70 else on)
    w.release()
    a = analyze(p, NAME, TPL, samples_per_second=10, respawn_tpl_path=RESPAWN)
    assert len(a.hud) == 2


# --- the two layouts don't mix ------------------------------------------------------
from owae.analyzer import choose_layout  # noqa: E402


def test_2026_template_finds_nothing_in_old_feed():
    """Old-layout kill feed: the player's name (old template) on the killer side and the victim side."""
    f = np.full((1080, 1920, 3), 35, np.uint8)
    old = cv2.cvtColor(cv2.imread(str(NAME), cv2.IMREAD_GRAYSCALE), cv2.COLOR_GRAY2BGR)
    for x, y in ((1600, 60), (1730, 110), (1500, 160)):
        f[y:y + old.shape[0], x:x + old.shape[1]] = old
    assert feed_hits(f, _gray(NAME), LAYOUT_2023, 0.70)[0]           # the old layout sees them
    assert feed_hits(f, _gray(NAME26), LAYOUT_2026, 0.70) == ([], [])


def test_layout_locks_only_on_a_clear_winner():
    assert choose_layout({"2023": 0, "2026": 0}) is None
    assert choose_layout({"2023": 1, "2026": 0}) is None          # one stray hit isn't enough
    assert choose_layout({"2023": 0, "2026": 3}) == "2026"
    assert choose_layout({"2023": 2, "2026": 5}) is None          # not a clear majority
    assert choose_layout({"2023": 2, "2026": 6}) == "2026"
    assert choose_layout({"2023": 4}) == "2023"


# --- chat crops (read later with OCR) ---------------------------------------------------
def _clip_of(tmp_path, frames, fps=10):
    p = tmp_path / "chat.mp4"
    w = cv2.VideoWriter(str(p), cv2.VideoWriter_fourcc(*"mp4v"), fps, (1920, 1080))
    for f in frames:
        w.write(f)
    w.release()
    return p


G1, G2 = "chat_global_2026.jpg", "chat_global2_2026.jpg"     # orange global chat in the chat box (left)


def test_same_chat_kept_once(tmp_path):
    f = cv2.imread(str(F / G1))
    a = analyze(_clip_of(tmp_path, [f] * 40), NAME, TPL, samples_per_second=10)
    assert len(a.chat_crops) == 1


def test_changed_chat_kept_each_time(tmp_path):
    f1, f2 = cv2.imread(str(F / G1)), cv2.imread(str(F / G2))
    frames = [f1] * 10 + [f2] * 10 + [f1] * 10
    a = analyze(_clip_of(tmp_path, frames), NAME, TPL, samples_per_second=10)
    assert len(a.chat_crops) == 3 and "chat_crops" not in a.to_dict()


def test_no_chat_no_crops(tmp_path):
    a = analyze(_clip_of(tmp_path, [np.full((1080, 1920, 3), 30, np.uint8)] * 30), NAME, TPL, samples_per_second=10)
    assert a.chat_crops == []


def test_only_orange_chat_is_kept():
    """Blue team pings, yellow system lines, subtitles and orange walls aren't global chat."""
    import owae.analyzer as an
    y0, y1, x0, x1 = an.CHAT_AREA
    box = lambda n: cv2.imread(str(F / n))[y0:y1, x0:x1]
    assert an._chat_text_like(box(G1)) and an._chat_text_like(box(G2))
    for n in ("chat_team_2026.jpg", "chat_system_2026.jpg", "feed2026_200.jpg", "orange_wall_2026.jpg"):
        assert not an._chat_text_like(box(n)), n


def test_chat_crops_ignore_moving_background_and_keep_the_newest(tmp_path, monkeypatch):
    import owae.analyzer as an
    f = cv2.imread(str(F / G1))
    frames = []
    for i in range(40):                       # same chat text, gameplay behind it shifting a little
        g = f.copy()
        y0, y1, x0, x1 = an.CHAT_AREA
        g[y0:y1, x0:x1] = cv2.add(g[y0:y1, x0:x1], np.full_like(g[y0:y1, x0:x1], (i % 4) * 6))
        frames.append(g)
    a = analyze(_clip_of(tmp_path, frames), NAME, TPL, samples_per_second=10)
    assert len(a.chat_crops) == 1
    monkeypatch.setattr(an, "MAX_CHAT_CROPS", 2)
    f2 = cv2.imread(str(F / G2))
    b = analyze(_clip_of(tmp_path, [f] * 10 + [f2] * 10 + [f] * 10), NAME, TPL, samples_per_second=10)
    assert [round(t) for t, _ in b.chat_crops] == [1, 2]      # the newest two


# --- "PREPARE TO ..." timer box (match setup) ----------------------------------
from owae.analyzer import load_setup_template, setup_box, setup_end  # noqa: E402

FIX = ROOT / "tests" / "fixtures"


def test_setup_box_seen_on_setup_frame():
    tpl = load_setup_template(ROOT / "assets/setup_2026.png")
    assert setup_box(cv2.imread(str(FIX / "setup_2026.jpg")), tpl)


def test_setup_box_not_seen_in_play_or_respawn():
    tpl = load_setup_template(ROOT / "assets/setup_2026.png")
    for f in ("feed2026_99.jpg", "feed2026_200.jpg", "feed2026_death.jpg", "respawn_2026.jpg",
              "killcam_2026.jpg", "hud_off_death.jpg", "objective_2026.jpg"):
        assert not setup_box(cv2.imread(str(FIX / f)), tpl), f


def test_setup_end_first_run_only():
    assert setup_end([10.0, 11.0, 12.5, 14.0]) == 14.5
    assert setup_end([10.0, 12.0, 150.0, 152.0]) == 12.5          # a 2nd-round box later never moves it
    assert setup_end([]) is None and setup_end([250.0, 251.0]) is None
    assert setup_end([200.0, 202.0, 204.0, 260.0]) == 204.5       # run starts inside 240 s, runs on


def test_setup_end_ignores_a_box_after_play_started():
    # round 1's box was missed; the next box (round 2) comes after kills: never cut a played round
    assert setup_end([200.0, 202.0, 204.0], play_from=95.0) is None
    assert setup_end([20.0, 22.0], play_from=95.0) == 22.5


# --- Play of the Game replay: kills already made (or someone else's), shown again --------
from owae.analyzer import load_replay_template, replay_banner, replay_stretches  # noqa: E402

POTG = ROOT / "assets" / "potg_2026.png"


def _in_replay(frame):
    """The frame with a real "OF THE GAME BASTION" banner where the game draws it."""
    out, b = frame.copy(), cv2.imread(str(F / "potg_banner_2026.png"))
    out[22:22 + b.shape[0], 117:117 + b.shape[1]] = b
    return out


def _frames_video(path, frames):
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 10, (1920, 1080))
    for f in frames:
        w.write(f)
    w.release()


def test_replay_banner_is_seen():
    tpl = load_replay_template(POTG)
    assert replay_banner(_in_replay(cv2.imread(str(F / "feed2026_99.jpg"))), tpl)


def test_no_replay_banner_in_play_or_killcam():
    tpl = load_replay_template(POTG)
    for p in F.glob("*.jpg"):
        f = cv2.imread(str(p))
        if f.shape[:2] == (1080, 1920):
            assert not replay_banner(f, tpl), p.name
    assert not replay_banner(np.full((1080, 1920, 3), 255, np.uint8), tpl)
    assert not replay_banner(np.zeros((1080, 1920, 3), np.uint8), tpl)


def test_replay_stretches_join_over_a_cut_between_plays():
    """The banner goes away for a moment when the replay jumps to the next play."""
    assert replay_stretches([100, 100.5, 101, 105.5, 106]) == [[99.0, 107.0]]
    assert replay_stretches([100, 300]) == [[99.0, 101.0], [299.0, 301.0]]
    assert replay_stretches([0.5]) == [[0.0, 1.5]]
    assert replay_stretches([]) == []


def test_kills_in_the_replay_are_not_counted(tmp_path):
    play, kill = cv2.imread(str(F / "feed2026_200.jpg")), cv2.imread(str(F / "feed2026_99.jpg"))
    play = play.copy()
    play[70:560, 1450:1910] = 40       # play with an empty kill feed
    replay = _in_replay(kill)
    p = tmp_path / "v.mp4"
    _frames_video(p, [play] * 50 + [kill] * 20 + [play] * 100 + [replay] * 50)   # kill at 5 s, replay from 17 s
    before = analyze(p, None, TPL, name_tpl_2026_path=NAME26, samples_per_second=10)
    after = analyze(p, None, TPL, name_tpl_2026_path=NAME26, samples_per_second=10, replay_tpl_path=POTG)
    real = [k for k in before.kills if k < 10]
    assert real and any(k >= 17 for k in before.kills)      # without the check they count twice
    assert after.kills == real
    assert after.hud == before.hud and after.hud[-1][1] > 20   # the scene itself stays in the match video
    assert after.portraits and all(t < 17 for t, _ in after.portraits)


def test_a_clip_of_only_the_replay_keeps_its_kills(tmp_path):
    """Saved on purpose with the replay as its only play: still a clip worth making."""
    kill = cv2.imread(str(F / "feed2026_99.jpg"))
    empty = kill.copy()
    empty[70:560, 1450:1910] = 40
    p = tmp_path / "v.mp4"
    _frames_video(p, [_in_replay(empty)] * 20 + [_in_replay(kill)] * 30)
    assert analyze(p, None, TPL, name_tpl_2026_path=NAME26, samples_per_second=10, replay_tpl_path=POTG).kills
