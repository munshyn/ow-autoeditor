import threading
from pathlib import Path

import pytest

from owae.highlights import Highlight
from owae.renderer import Cancelled, render_short
from tests.conftest import add_clip, add_match


def wait(pipe):
    """Until nothing is being made and no long video is waiting (max 5 s)."""
    import time
    end = time.time() + 5
    while time.time() < end:
        t = pipe._make_thread
        if t:
            t.join(max(0.0, end - time.time()))
        if not pipe.making and not getattr(pipe, "long_queue", []) and not (pipe._make_thread and pipe._make_thread.is_alive()):
            return
        time.sleep(0.02)


def test_render_short_rejects_mismatch(tmp_path):
    h = Highlight(0, 1, 2, "multikill", 1, "x")
    with pytest.raises(ValueError):
        render_short(["a.mp4"], [h, h], tmp_path / "o.mp4", {})


def test_clips_recompute_highlights(pipe):
    sid = add_clip(pipe, "2023.01.01", "Widowmaker", 12)
    long = add_clip(pipe, "2023.01.02", "Widowmaker", 12, duration=600)
    clips = {c.source_id: c for c in pipe.clips()}
    assert long not in clips
    assert [round(h.length) for h in clips[sid].highlights] == [12]
    assert clips[sid].highlights[0].source_id == sid


def test_make_shorts_marks_clips_edited(pipe):
    ids = [add_clip(pipe, f"2023.01.0{i}", "Widowmaker", 12) for i in range(1, 3)]   # 24 s: one Short
    res = pipe.make_shorts(ids)
    wait(pipe)
    assert len(res.shorts) == 1
    vids = pipe.db.list_videos("library")
    assert len(vids) == 1 and vids[0]["sources"] == ids
    assert set(pipe.db.edited_map()) == set(ids)
    assert pipe.making == set()


def test_missing_file_skipped(pipe):
    ids = [add_clip(pipe, f"2023.01.0{i}", "Widowmaker", 12) for i in range(1, 4)]
    Path(pipe.db.get_source(ids[0])["path"]).unlink()
    res = pipe.make_shorts(ids)
    wait(pipe)
    assert (ids[0], "file missing") in res.skipped


def test_second_call_while_making_raises(pipe, monkeypatch):
    gate = threading.Event()

    def slow(sources, segs, out, cfg, cancel=None, mix_tracks=False):
        gate.wait(5)
        out.write_bytes(b"x")
        return 30.0

    monkeypatch.setattr("owae.pipeline.render_short", slow)
    ids = [add_clip(pipe, f"2023.01.0{i}", "Widowmaker", 12) for i in range(1, 4)]
    pipe.make_shorts(ids)
    with pytest.raises(RuntimeError):
        pipe.make_shorts(ids)
    gate.set()
    wait(pipe)


def test_cancel_drops_rest(pipe, monkeypatch):
    def cancelled(*a, **k):
        raise Cancelled()

    monkeypatch.setattr("owae.pipeline.render_short", cancelled)
    ids = [add_clip(pipe, f"2023.01.{i:02d}", "Widowmaker", 20) for i in range(1, 7)]   # 2 Shorts planned
    pipe.make_shorts(ids)
    wait(pipe)
    assert pipe.db.list_videos() == []
    assert pipe.db.edited_map() == {}
    assert pipe.making == set()


def test_analysis_never_renders(pipe, monkeypatch):
    from owae.analyzer import Analysis

    monkeypatch.setattr("owae.pipeline.analyze", lambda *a, **k: Analysis(60, 60, kills=[20, 23, 26]))
    sid = add_clip(pipe, "2023.02.01", "Widowmaker", status="queued")
    pipe.process(sid)
    assert pipe.db.get_source(sid)["status"] == "done"
    assert pipe.db.list_videos() == []


def test_segment_sources_legacy(pipe):
    h = Highlight(0, 1, 2, "multikill", 1, "x")
    assert pipe.segment_sources({"source_path": "x.mp4"}, [h]) == ["x.mp4"]


def test_recycle_bin(tmp_path):
    from owae.recycle import send_to_recycle_bin

    f = tmp_path / "gone.txt"
    f.write_text("x")
    send_to_recycle_bin(f)
    assert not f.exists()


def test_stop_processing_does_not_cancel_make(pipe, monkeypatch):
    gate, seen = threading.Event(), {}

    def slow(sources, segs, out, cfg, cancel=None, mix_tracks=False):
        gate.wait(5)
        seen["cancelled"] = cancel.is_set()
        out.write_bytes(b"x")
        return 30.0

    monkeypatch.setattr("owae.pipeline.render_short", slow)
    ids = [add_clip(pipe, f"2023.01.0{i}", "Widowmaker", 12) for i in range(1, 3)]
    pipe.make_shorts(ids)
    pipe.stop_processing()
    gate.set()
    wait(pipe)
    assert seen["cancelled"] is False and len(pipe.db.list_videos("library")) == 1


def test_stop_making_cancels(pipe, monkeypatch):
    gate = threading.Event()

    def slow(sources, segs, out, cfg, cancel=None, mix_tracks=False):
        gate.wait(5)
        if cancel.is_set():
            raise Cancelled()

    monkeypatch.setattr("owae.pipeline.render_short", slow)
    ids = [add_clip(pipe, f"2023.01.0{i}", "Widowmaker", 12) for i in range(1, 4)]
    pipe.make_shorts(ids)
    pipe.stop_making()
    gate.set()
    wait(pipe)
    assert pipe.db.list_videos() == [] and pipe.making == set()


def test_failed_render_reported_and_partial_removed(pipe, monkeypatch):
    made = []

    def broken(sources, segs, out, cfg, cancel=None, mix_tracks=False):
        out.write_bytes(b"partial")
        made.append(out)
        raise RuntimeError("ffmpeg failed: boom")

    monkeypatch.setattr("owae.pipeline.render_short", broken)
    ids = [add_clip(pipe, f"2023.01.0{i}", "Widowmaker", 12) for i in range(1, 4)]
    pipe.make_shorts(ids)
    wait(pipe)
    assert not made[0].exists()
    assert "boom" in pipe.make_errors[0]


def test_deleted_clip_id_not_reused(pipe):
    sid = add_clip(pipe, "2023.03.01", "Widowmaker")
    pipe.db.add_video(path="x.mp4", status="review", source_id=sid, sources=[sid])
    pipe.db.delete_source(sid)
    new = add_clip(pipe, "2023.03.02", "Widowmaker")
    assert new != sid and new not in pipe.db.edited_map()
    assert pipe.db.get_source(sid) is None


def test_add_file_relinks_instead_of_queueing(tmp_path, pipe):
    sid = pipe.db.add_source(str(tmp_path / "gone" / "m.mp4"), 5, 1.0)
    pipe.db.update_source(sid, status="done", events={"duration": 600})
    f = tmp_path / "m.mp4"
    f.write_bytes(b"12345")
    assert pipe.add_file(f) is False
    assert pipe.db.get_source(sid)["path"] == str(f) and pipe.jobs.qsize() == 0


def test_is_match_uses_setting(pipe):
    assert pipe.is_match({"duration": 150}) is False      # exactly 2.5 min stays a clip
    assert pipe.is_match({"duration": 151}) is True
    pipe.cfg["long_form"] = {"min_minutes": 5}
    assert pipe.is_match({"duration": 299}) is False
    assert pipe.is_match(None) is False


def test_hero_stretches_merge_same_hero(pipe, monkeypatch):
    monkeypatch.setattr("owae.pipeline.identify", lambda s, bank: ("Widowmaker", None))
    out = pipe._hero_stretches([(1.0, None), (20.0, None)], [[0, 10], [15, 30]])
    assert out == [{"start": 0, "end": 30, "hero": "Widowmaker"}]


def test_hero_stretches_unknown_and_different(pipe, monkeypatch):
    names = iter([("Ashe", None), (None, None)])
    monkeypatch.setattr("owae.pipeline.identify", lambda s, bank: next(names))
    out = pipe._hero_stretches([(1.0, None), (20.0, None)], [[0, 10], [15, 30]])
    assert out == [{"start": 0, "end": 30, "hero": "Ashe"}]


def test_requeue_old_matches_once(pipe, tmp_path):
    old = pipe.db.add_source(str(tmp_path / "m.mp4"), 1, 1.0)
    pipe.db.update_source(old, status="no_highlight", events={"duration": 600})
    new = pipe.db.add_source(str(tmp_path / "n.mp4"), 1, 1.0)
    pipe.db.update_source(new, status="done", events={"duration": 600, "kind": "match", "chat": [], "map": None,
                                                     "setup_end": None, "chat_v": 2})
    clip =pipe.db.add_source(str(tmp_path / "c.mp4"), 1, 1.0)
    pipe.db.update_source(clip, status="no_highlight", events={"duration": 40})
    assert pipe.requeue_old_matches() == 1
    assert pipe.db.get_source(old)["status"] == "queued"
    assert pipe.db.get_source(clip)["status"] == "no_highlight"


def test_start_relinks_before_queueing(pipe, tmp_path):
    """A queued source whose file moved into the watch folder is re-linked before any work starts."""
    sid = pipe.db.add_source(str(tmp_path / "gone" / "m.mp4"), 5, 1.0)        # status queued, path stale
    f = tmp_path / "clips" / "m.mp4"
    f.write_bytes(b"12345")
    seen = []
    real_requeue = pipe.requeue_pending
    pipe.requeue_pending = lambda: seen.append(pipe.db.get_source(sid)["path"]) or real_requeue()
    new = tmp_path / "clips" / "new.mp4"
    new.write_bytes(b"1")
    pipe.start_processing()
    assert seen == [str(f)]                       # already re-linked when the queue was refilled
    assert pipe.jobs.qsize() == 2                 # the moved one and the new one, each once


def test_hero_stretches_fill_unknown_from_neighbour(pipe, monkeypatch):
    names = iter([("Ashe", None), ("Ashe", None)])
    monkeypatch.setattr("owae.pipeline.identify", lambda s, bank: next(names))
    out = pipe._hero_stretches([(1.0, None), (40.0, None)], [[0, 10], [12, 13], [30, 50]])
    assert out == [{"start": 0, "end": 50, "hero": "Ashe"}]


def _fake_long(monkeypatch):
    """render_compilation stand-in: writes a stub file, remembers its last call, returns the length."""
    calls = []

    def fake(parts, out, cfg, cancel=None, mix_tracks=False, intro=None):
        calls.append({"parts": parts, "intro": intro})
        out.write_bytes(b"x")
        return round(sum(e - s for _, s, e in parts) + (intro[2] - intro[1] if intro else 0), 2)
    monkeypatch.setattr("owae.pipeline.render_compilation", fake)
    return calls








def test_match_shorts_one_hero_each_and_not_linked(pipe):
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01", kills=(100.0, 103.0, 300.0, 302.0))
    pipe.db.update_source(sid, events={**pipe.db.get_source(sid)["events"], "heroes": [
        {"start": 5.0, "end": 200.0, "hero": "Ashe"}, {"start": 200.0, "end": 590.0, "hero": "Kiriko"}]})
    long = pipe.db.add_video(path="l.mp4", kind="long", status="library", source_id=sid, sources=[sid],
                             parts=[[sid, 5.0, 590.0]])
    hls = pipe.match_highlights(long)
    assert [h["hero"] for h in hls] == ["Ashe", "Kiriko"] and [h["index"] for h in hls] == [0, 1]
    res = pipe.make_match_shorts(long, [0, 1])
    wait(pipe)
    assert sorted(p.hero for p in res.shorts) == ["Ashe", "Kiriko"]
    kids = [v for v in pipe.db.list_videos() if v["kind"] != "long"]
    assert len(kids) == 2 and all(k["status"] == "library" and k["parent_id"] is None for k in kids)






def test_making_slot_is_taken_before_the_long_thread_runs(pipe, monkeypatch):
    import threading
    gate = threading.Event()

    def slow(parts, out, cfg, cancel=None, mix_tracks=False, intro=None):
        gate.wait(5)
        out.write_bytes(b"x")
        return 10.0
    monkeypatch.setattr("owae.pipeline.render_compilation", slow)
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    clip = add_clip(pipe, "2023.01.01", "Mercy")
    pipe.make_matches([sid])
    assert pipe.making == {sid}                               # set before the thread does anything
    with pytest.raises(RuntimeError):
        pipe.make_shorts([clip])
    gate.set()
    wait(pipe)


def test_long_render_of_a_vanished_recording_is_recorded(pipe, monkeypatch):
    _fake_long(monkeypatch)
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    pipe._render_long([sid, 999999])
    assert pipe.db.get_source(sid)["events"].get("long_error")


def test_match_kind_wins_over_duration(pipe):
    assert pipe.is_match({"duration": 200, "kind": "match"}) is True
    pipe.cfg["long_form"] = {"min_minutes": 10}
    assert pipe.is_match({"duration": 200, "kind": "match"}) is True
    assert pipe.is_match({"duration": 900, "kind": "clip"}) is False


def test_no_ocr_still_analyses(pipe, monkeypatch):
    from owae.analyzer import Analysis
    monkeypatch.setattr("owae.ocr.available", lambda: False)
    monkeypatch.setattr("owae.pipeline.analyze", lambda *a, **k: Analysis(duration=600, fps=60, hud=[[5, 590]]))
    pipe.long_paused = True
    f = pipe.tmp / "clips" / "Overwatch 2 2026.11.25 - 00.03.22.01.mp4"
    f.write_bytes(b"v")
    sid = pipe.db.add_source(str(f), 1, 1)
    pipe.process(sid)
    ev = pipe.db.get_source(sid)["events"]
    assert ev["kind"] == "match" and ev["chat"] == [] and ev["map"] is None


def test_match_chat_and_map_stored(pipe, monkeypatch):
    import numpy as np
    from owae.analyzer import Analysis
    monkeypatch.setattr("owae.ocr.available", lambda: True)
    monkeypatch.setattr("owae.ocr.read_lines_with_colour", lambda img, scale=3: [("• [BantalEmpuk]: you love shooting a bird huh", (79, 140, 214))])
    monkeypatch.setattr(pipe, "_read_map", lambda path, deaths: "Watchpoint: Gibraltar")
    crops = [(12.0, np.zeros((90, 520, 3), np.uint8)), (15.0, np.zeros((90, 520, 3), np.uint8))]
    monkeypatch.setattr("owae.pipeline.analyze", lambda *a, **k: Analysis(duration=600, fps=60, hud=[[5, 590]], chat_crops=crops))
    pipe.long_paused = True
    f = pipe.tmp / "clips" / "Overwatch 2 2026.11.25 - 00.03.22.01.mp4"
    f.write_bytes(b"v")
    sid = pipe.db.add_source(str(f), 1, 1)
    pipe.process(sid)
    ev = pipe.db.get_source(sid)["events"]
    assert ev["chat"] == [{"t": 12.0, "name": "BantalEmpuk", "text": "you love shooting a bird huh", "team": False}]
    assert ev["chat_v"] == 2
    assert ev["map"] == "Watchpoint: Gibraltar"


def test_matches_without_chat_requeued_once(pipe):
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    assert pipe.requeue_old_matches() == 1
    pipe.db.update_source(sid, status="done", events={**pipe.db.get_source(sid)["events"], "chat": [], "map": None,
                                                      "setup_end": None, "chat_v": 2})
    assert pipe.requeue_old_matches() == 0


def test_reanalysed_match_refreshes_its_long_video_ideas(pipe, monkeypatch):
    from owae.analyzer import Analysis
    monkeypatch.setattr("owae.ocr.available", lambda: True)
    monkeypatch.setattr("owae.ocr.read_lines_with_colour", lambda img, scale=3: [])
    monkeypatch.setattr(pipe, "_read_map", lambda path, deaths: "Watchpoint: Gibraltar")
    monkeypatch.setattr("owae.pipeline.analyze", lambda *a, **k: Analysis(duration=600, fps=60, kills=[100, 103, 200, 230], hud=[[5, 590]]))
    called = []
    monkeypatch.setattr(pipe, "make_thumb_options", lambda vid, seed=None: called.append((vid, seed)))
    pipe.long_paused = True
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    long = pipe.db.add_video(path="l.mp4", kind="long", status="library", source_id=sid, sources=[sid],
                             parts=[[sid, 4.0, 591.0]], title="Keep me", title_options=["Keep me"],
                             thumb_options={"seed": 77, "items": []})
    pipe.db.update_source(sid, status="queued")
    pipe.process(sid)
    v = pipe.db.get_video(long)
    assert called == [(long, 77)] and v["title"] == "Keep me"
    assert v["title_options"] and v["title_options"] != ["Keep me"]


def test_requeue_old_matches_when_setup_end_missing(pipe, tmp_path):
    m = pipe.db.add_source(str(tmp_path / "m.mp4"), 1, 1.0)
    pipe.db.update_source(m, status="done", events={"duration": 600, "kind": "match", "chat": [], "map": None})
    assert pipe.requeue_old_matches() == 1 and pipe.db.get_source(m)["status"] == "queued"
    pipe.db.update_source(m, status="done", events={"duration": 600, "kind": "match", "chat": [], "map": None,
                                                    "setup_end": None, "chat_v": 2})
    assert pipe.requeue_old_matches() == 0


def test_match_stores_setup_end_from_box_sightings(pipe, monkeypatch):
    from owae.analyzer import Analysis
    monkeypatch.setattr("owae.ocr.available", lambda: False)
    seen = {}
    monkeypatch.setattr("owae.pipeline.analyze", lambda *a, **k: seen.update(k) or Analysis(
        duration=600, fps=60, hud=[[5, 590]], setup_seen=[20.0, 21.0, 40.0, 41.0, 300.0]))
    pipe.long_paused = True
    f = pipe.tmp / "clips" / "Overwatch 2 2026.11.25 - 00.03.22.01.mp4"
    f.write_bytes(b"v")
    sid = pipe.db.add_source(str(f), 1, 1)
    pipe.process(sid)
    assert pipe.db.get_source(sid)["events"]["setup_end"] == 21.5
    assert str(seen["setup_tpl_path"]).endswith("setup_2026.png")


# --- Phase 3: long videos only on Make matches -----------------------------------
def longs(pipe):
    return [v for v in pipe.db.list_videos() if v["kind"] == "long"]


def test_analysis_never_makes_a_long_video(pipe, monkeypatch):
    from owae.analyzer import Analysis
    monkeypatch.setattr("owae.ocr.available", lambda: False)
    monkeypatch.setattr("owae.pipeline.analyze", lambda *a, **k: Analysis(duration=600, fps=60, kills=[100, 103],
                                                                          hud=[[5, 590]]))
    started = []
    monkeypatch.setattr(pipe, "_next_long", lambda: started.append(1))
    add_match(pipe, "2026.11.25 - 00.10.00.01")
    f = pipe.tmp / "clips" / "Overwatch 2 2026.11.25 - 00.30.00.01.mp4"
    f.write_bytes(b"v")
    pipe.process(pipe.db.add_source(str(f), 1, 1))
    pipe.start_processing()
    pipe.stop_processing()
    assert not started and pipe.long_queue == [] and longs(pipe) == []


def test_make_matches_orders_by_kills_and_marks_review(pipe, monkeypatch):
    calls = _fake_long(monkeypatch)
    a = add_match(pipe, "2026.11.25 - 00.10.00.01", kills=(100.0, 103.0))
    b = add_match(pipe, "2026.11.25 - 00.30.00.01", kills=(100.0, 103.0, 106.0, 300.0))
    assert pipe.make_matches([a, b]) == [b, a]
    wait(pipe)
    v = longs(pipe)[0]
    assert v["sources"] == [b, a] and v["status"] == "review" and v["manual"] == 1
    assert v["parts"][0][0] == b and v["intro"]["source_id"] == b
    assert calls[-1]["intro"][1:] == (v["intro"]["start"], v["intro"]["end"])


def test_make_matches_limits_and_validation(pipe, monkeypatch):
    monkeypatch.setattr(pipe, "_next_long", lambda: None)
    ids = [add_match(pipe, f"2026.11.25 - 00.{m}0.00.01") for m in range(1, 5)]
    waiting = add_match(pipe, "2026.11.25 - 01.00.00.01", status="analyzing")
    for bad in ([], ids, [waiting], [999999]):
        with pytest.raises(ValueError):
            pipe.make_matches(bad)
    pipe.make_matches(ids[:2])
    with pytest.raises(ValueError):                  # already waiting to be made
        pipe.make_matches([ids[1]])


def test_match_used_before_can_be_made_again(pipe, monkeypatch):
    from tests.conftest import long_video
    _fake_long(monkeypatch)
    vid = long_video(pipe)
    pipe.make_matches([pipe.db.get_video(vid)["source_id"]])
    wait(pipe)
    assert len(longs(pipe)) == 2


def test_failed_render_remembers_group_and_retries(pipe, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr("owae.pipeline.render_compilation", boom)
    a = add_match(pipe, "2026.11.25 - 00.10.00.01", kills=(100.0,))
    b = add_match(pipe, "2026.11.25 - 00.30.00.01", kills=(100.0, 103.0))
    pipe.make_matches([a, b])
    wait(pipe)
    for sid in (a, b):
        ev = pipe.db.get_source(sid)["events"]
        assert "boom" in ev["long_error"] and ev["long_group"] == [b, a]
    monkeypatch.setattr(pipe, "_next_long", lambda: None)
    assert pipe.retry_long([b, a]) == [b, a] and pipe.long_queue == [[b, a]]
    assert "long_error" not in pipe.db.get_source(a)["events"] and "long_group" not in pipe.db.get_source(a)["events"]


def test_long_waiting_lists_making_and_queued(pipe):
    pipe.making = {3}
    pipe.long_queue = [[5, 4]]
    pipe._making_group = [3]
    assert pipe.long_waiting() == [{"sources": [3], "state": "making"}, {"sources": [5, 4], "state": "waiting"}]


def test_rerender_old_video_keeps_parts_and_picks_intro(pipe, monkeypatch):
    from tests.conftest import long_video
    _fake_long(monkeypatch)
    vid = long_video(pipe)                       # Phase 2 style: no intro, no setup_end
    sid = pipe.db.get_video(vid)["source_id"]
    pipe.rerender_long(vid, [[sid, 4.0, 591.0]])
    v = pipe.db.get_video(vid)
    assert v["parts"] == [[sid, 4.0, 591.0]] and v["intro"] == {"source_id": sid, "start": 96.0, "end": 106.0}
    assert v["duration"] == 597.0


def test_match_with_only_a_later_box_keeps_its_first_round(pipe, monkeypatch):
    from owae.analyzer import Analysis
    monkeypatch.setattr("owae.ocr.available", lambda: False)
    monkeypatch.setattr("owae.pipeline.analyze", lambda *a, **k: Analysis(
        duration=600, fps=60, kills=[60.0, 63.0], hud=[[5, 590]], setup_seen=[200.0, 201.0]))
    f = pipe.tmp / "clips" / "Overwatch 2 2026.11.25 - 00.03.22.01.mp4"
    f.write_bytes(b"v")
    sid = pipe.db.add_source(str(f), 1, 1)
    pipe.process(sid)
    assert pipe.db.get_source(sid)["events"]["setup_end"] is None


def test_review_shorts_never_include_long_videos(pipe):
    from tests.conftest import long_video
    vid = long_video(pipe)
    short = pipe.db.add_video(path=str(pipe.tmp / "s.mp4"), kind="short", status="review")
    assert [v["id"] for v in pipe.review_shorts()] == [short]
    assert pipe.discard_review_shorts() == 1 and pipe.db.get_video(vid) is not None


def test_stop_keeps_queued_match_videos_as_failed_with_try_again(pipe, monkeypatch):
    monkeypatch.setattr(pipe, "_next_long", lambda: None)
    a = add_match(pipe, "2026.11.25 - 00.10.00.01")
    b = add_match(pipe, "2026.11.25 - 00.30.00.01", kills=(1.0, 2.0, 3.0))
    pipe.make_matches([a, b])
    pipe.stop_making()
    assert pipe.long_queue == []
    ev = pipe.db.get_source(a)["events"]
    assert ev["long_group"] == [b, a] and "Stopped" in ev["long_error"]


def test_matches_with_old_subtitle_chat_requeued_once(pipe, tmp_path):
    """Chat used to be read from the subtitles; now only orange global chat is read, so each match is read again once."""
    m = pipe.db.add_source(str(tmp_path / "m.mp4"), 1, 1.0)
    old = {"duration": 600, "kind": "match", "chat": [{"t": 1.0, "name": "X", "text": "Hello", "team": True}],
           "map": None, "setup_end": 40.0}
    pipe.db.update_source(m, status="done", events=old)
    assert pipe.requeue_old_matches() == 1
    pipe.db.update_source(m, status="done", events={**old, "chat": [], "chat_v": 2})
    assert pipe.requeue_old_matches() == 0


def test_analysis_waits_while_overwatch_is_open(pipe, monkeypatch):
    states = iter([True, True, False])
    pipe.game_running = lambda: next(states)
    monkeypatch.setattr("owae.pipeline.time.sleep", lambda s: None)
    seen = []
    orig = pipe._wait_for_game

    def spy(src, progress):
        orig(src, progress)
        seen.append(pipe.current["stage"])

    pipe._wait_for_game = spy
    pipe._stage("x.mp4", "analyzing", 0.5)
    assert seen == ["paused while Overwatch is open"] and pipe.current["stage"] == "analyzing"
