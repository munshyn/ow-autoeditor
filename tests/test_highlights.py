from owae.analyzer import Analysis
from owae.highlights import find_highlights
from owae.titles import fallback

from .conftest import add_clip

CFG = {"multikill_min": 2, "multikill_gap_s": 6.0, "grapple_kill_window_s": 5.0,
       "pre_roll_s": 3.0, "post_roll_s": 2.5, "min_clip_s": 7.0}


def test_a_single_kill_is_not_a_highlight_by_default():
    a = Analysis(duration=60, fps=60, kills=[20.0])
    assert find_highlights(a, CFG) == []


def test_all_kills_keeps_a_single_kill():
    a = Analysis(duration=60, fps=60, kills=[20.0])
    [h] = find_highlights(a, CFG, all_kills=True)
    assert (h.kind, h.kills, h.label) == ("kill", 1, "PICK")
    assert h.start < 20.0 < h.end


def test_all_kills_still_groups_multikills():
    a = Analysis(duration=60, fps=60, kills=[10.0, 12.0, 40.0])
    hls = find_highlights(a, CFG, all_kills=True)
    assert [(h.kind, h.kills) for h in hls] == [("multikill", 2), ("kill", 1)]


def test_segments_never_show_the_same_footage_twice():
    # 6.5 s apart: two separate kills whose 7 s windows would overlap
    a = Analysis(duration=60, fps=60, kills=[10.0, 16.5])
    hls = find_highlights(a, CFG, all_kills=True)
    assert len(hls) == 2
    assert hls[1].start >= hls[0].end


def test_widowmaker_clips_use_every_kill(pipe):
    sid = add_clip(pipe, "2026.12.02 - 10.00.00.01", "Widowmaker")
    pipe.db.update_source(sid, events={**pipe.db.get_source(sid)["events"], "kills": [20.0, 40.0]})
    [clip] = pipe.clips()
    assert [h.kills for h in clip.highlights] == [1, 1]


def test_other_heroes_still_need_a_multikill(pipe):
    sid = add_clip(pipe, "2026.12.02 - 10.00.00.01", "Ashe")
    pipe.db.update_source(sid, events={**pipe.db.get_source(sid)["events"], "kills": [20.0, 40.0]})
    [clip] = pipe.clips()
    assert clip.highlights == []


def test_titles_for_a_single_kill():
    [h] = find_highlights(Analysis(duration=60, fps=60, kills=[20.0]), CFG, all_kills=True)
    meta = fallback([h], hero="Widowmaker", seed=1)
    assert meta["titles"] and all("#widowmaker" in t for t in meta["titles"])
