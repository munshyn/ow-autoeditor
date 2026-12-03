import pytest
from fastapi.testclient import TestClient

from owae.web.app import create_app
from tests.conftest import add_clip


@pytest.fixture
def client(pipe):   # settings.json lands in the temp data folder
    return TestClient(create_app(pipe), base_url="http://127.0.0.1:8765")


def test_clips_hides_full_matches(client, pipe):
    short = add_clip(pipe, "2023.01.01", "Widowmaker")
    full = add_clip(pipe, "2023.01.02", "Widowmaker", duration=300)
    ids = [c["id"] for c in client.get("/api/clips").json()]
    assert short in ids and full not in ids


def test_clips_lists_waiting_clips(client, pipe):
    q = add_clip(pipe, "2023.01.03", None, status="queued")
    row = next(c for c in client.get("/api/clips").json() if c["id"] == q)
    assert row["status"] == "queued"


def test_make_conflict_409(client, pipe):
    pipe.making = {1}
    r = client.post("/api/clips/make", json={"sources": [1]})
    assert r.status_code == 409


def test_not_enough_message(client, pipe):
    pipe.cfg["short"]["min_seconds"] = 30          # only shows when a minimum is set (none by default)
    sid = add_clip(pipe, "2023.01.01", "Mercy", 14)
    r = client.post("/api/clips/make", json={"sources": [sid]}).json()
    assert r["shorts"] == []
    assert r["not_enough"][0]["message"] == "Mercy: 14 s of highlights, not enough for a 30 s Short"


def test_unmark(client, pipe):
    sid = add_clip(pipe, "2023.01.01", "Widowmaker")
    pipe.db.add_video(path="x.mp4", status="review", source_id=sid, sources=[sid])
    assert next(c for c in client.get("/api/clips").json() if c["id"] == sid)["edited_by"]
    assert client.post(f"/api/clips/{sid}/unmark").json()["ok"]
    assert next(c for c in client.get("/api/clips").json() if c["id"] == sid)["edited_by"] is None


def test_delete_recycles(client, pipe):
    from pathlib import Path

    sid = add_clip(pipe, "2023.01.01", "Widowmaker")
    path = Path(pipe.db.get_source(sid)["path"])
    assert client.post(f"/api/clips/{sid}/delete").json()["ok"]
    assert not path.exists() and pipe.db.get_source(sid) is None


def test_settings_many_folders(client, pipe, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    r = client.put("/api/settings", json={"watch_folders": [str(a), str(b)]})
    assert r.status_code == 200
    assert r.json()["watch_folders"] == [str(a).replace("\\", "/"), str(b).replace("\\", "/")]
    assert client.put("/api/settings", json={"watch_folders": [str(tmp_path / "nope")]}).status_code == 400


def test_short_length_limited_to_10_60(client):
    assert client.put("/api/settings", json={"max_seconds": 5}).status_code == 400
    assert client.put("/api/settings", json={"max_seconds": 90}).status_code == 400
    assert client.put("/api/settings", json={"max_seconds": 20}).status_code == 200


def test_resync_keeps_clip_order(client, pipe, monkeypatch):
    got = {}
    monkeypatch.setattr(pipe, "rerender", lambda vid, segs: got.setdefault("starts", [h.start for h in segs]))
    hl = [{"start": 50, "end": 60, "kills": 2, "kind": "multikill", "score": 1, "label": "x", "source_id": 1},
          {"start": 10, "end": 20, "kills": 2, "kind": "multikill", "score": 1, "label": "x", "source_id": 2}]
    vid = pipe.db.add_video(path="x.mp4", status="review", source_id=1, sources=[1, 2], highlights=hl)
    client.post(f"/api/videos/{vid}/resync")
    import time
    for _ in range(50):
        if got:
            break
        time.sleep(0.05)
    assert got["starts"] == [50, 10]


def test_status_reports_making(client, pipe):
    pipe.making = {3}
    assert client.get("/api/status").json()["making"] is True


def test_trim_can_drop_a_clip(client, pipe, monkeypatch):
    done = {}

    def fake_rerender(vid, segs):
        done["segs"] = segs
        pipe.db.update_video(vid, highlights=[h.to_dict() for h in segs])

    monkeypatch.setattr(pipe, "rerender", fake_rerender)
    monkeypatch.setattr("owae.web.app.extract_frame", lambda *a, **k: None)
    hl = [{"start": 10, "end": 30, "kills": 2, "kind": "multikill", "score": 1, "label": "a", "source_id": 1},
          {"start": 40, "end": 55, "kills": 2, "kind": "multikill", "score": 1, "label": "b", "source_id": 2},
          {"start": 5, "end": 20, "kills": 2, "kind": "multikill", "score": 1, "label": "c", "source_id": 3}]
    vid = pipe.db.add_video(path="x.mp4", thumb="t.jpg", status="review", source_id=1, sources=[1, 2, 3], highlights=hl)
    r = client.post(f"/api/videos/{vid}/trim", json={"segments": [
        {"index": 0, "start": 10, "end": 30}, {"index": 2, "start": 6, "end": 20}]})
    assert r.status_code == 200
    import time
    for _ in range(50):
        if pipe.db.get_video(vid)["sources"] == [1, 3]:
            break
        time.sleep(0.05)
    assert [h.source_id for h in done["segs"]] == [1, 3] and done["segs"][1].start == 6
    assert pipe.db.get_video(vid)["sources"] == [1, 3]
    assert client.post(f"/api/videos/{vid}/trim", json={"segments": []}).status_code == 400


def test_videos_include_file_info(client, pipe, tmp_path):
    f = tmp_path / "s.mp4"
    f.write_bytes(b"0" * 2048)
    pipe.db.add_video(path=str(f), status="review", source_id=None)
    v = client.get("/api/videos").json()[0]
    assert v["file"]["size"] == 2048 and v["file"]["edited"] > 0 and "codec" in v["file"]


def test_change_hero_sticks(client, pipe):
    sid = add_clip(pipe, "2023.04.01", "Reaper")
    r = client.post(f"/api/clips/{sid}/hero", json={"hero": "Widowmaker"})
    assert r.status_code == 200
    ev = pipe.db.get_source(sid)["events"]
    assert ev["hero"] == "Widowmaker" and ev["hero_manual"] is True
    pipe.reidentify(removed="Widowmaker")          # forgetting a hero must not undo a hand-set one
    assert pipe.db.get_source(sid)["events"]["hero"] == "Widowmaker"
    assert next(c for c in client.get("/api/clips").json() if c["id"] == sid)["hero_manual"] is True
    assert client.post(f"/api/clips/{sid}/hero", json={"hero": ""}).status_code == 400


def test_recheck_skips_hand_set(pipe, monkeypatch):
    a = add_clip(pipe, "2023.04.02", "Reaper")
    b = add_clip(pipe, "2023.04.03", "Reaper")
    pipe.db.update_source(b, events={**pipe.db.get_source(b)["events"], "hero_manual": True})
    import cv2, numpy as np
    for sid in (a, b):
        cv2.imwrite(str(pipe.portraits / f"{sid}.png"), np.zeros((150, 660, 3), np.uint8))
    monkeypatch.setattr(pipe.heroes, "match", lambda bar: "Widowmaker")
    assert pipe.recheck_heroes() == {a: ("Reaper", "Widowmaker")}
    assert pipe.db.get_source(b)["events"]["hero"] == "Reaper"


def test_bulk_delete(client, pipe):
    from pathlib import Path

    a = add_clip(pipe, "2023.05.01", "Widowmaker")
    b = add_clip(pipe, "2023.05.02", None, seconds=0)
    keep = add_clip(pipe, "2023.05.03", "Widowmaker")
    paths = [Path(pipe.db.get_source(s)["path"]) for s in (a, b)]
    pipe.making = {keep}
    r = client.post("/api/clips/delete", json={"sources": [a, b, keep, 999]}).json()
    assert sorted(r["deleted"]) == sorted([a, b])
    assert {x["id"] for x in r["failed"]} == {keep, 999}
    assert not any(p.exists() for p in paths) and pipe.db.get_source(keep)


def test_old_linked_short_no_longer_waits_for_its_match(client, pipe):
    long = pipe.db.add_video(path="l.mp4", kind="long", status="library")
    short = pipe.db.add_video(path="s.mp4", kind="short", status="library", parent_id=long)
    assert client.post(f"/api/videos/{short}/review").status_code == 200


def test_deleting_long_video_unlinks_its_shorts(client, pipe):
    (pipe.tmp / "l.mp4").write_bytes(b"x")
    long = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="library")
    short = pipe.db.add_video(path="s.mp4", kind="short", status="library", parent_id=long)
    assert client.post(f"/api/videos/{long}/delete").status_code == 200
    assert pipe.db.get_video(short)["parent_id"] is None






def test_related_done(client, pipe):
    v = pipe.db.add_video(path="s.mp4", kind="short", status="uploaded")
    assert client.post(f"/api/videos/{v}/related-done").status_code == 200
    assert pipe.db.get_video(v)["related_done"] == 1


def _long_with_parts(pipe):
    from tests.conftest import add_match
    a = add_match(pipe, "2026.11.25 - 00.03.22.01")
    long = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="library", source_id=a,
                             sources=[a], parts=[[a, 4.0, 300.0], [a, 320.0, 591.0]], duration=567.0)
    return a, long


def test_long_parts_validated(client, pipe):
    a, long = _long_with_parts(pipe)
    bad = [[[a, 300.0, 200.0]], [[a, 0.0, 700.0]], [[999, 0.0, 10.0]], [[a, 0.0, 100.0], [a, 50.0, 200.0]], []]
    for parts in bad:
        assert client.post(f"/api/videos/{long}/long-parts", json={"parts": parts}).status_code == 400


def test_long_parts_rerenders(client, pipe, monkeypatch):
    import time
    called = {}
    monkeypatch.setattr(pipe, "rerender_long", lambda vid, parts: called.setdefault("parts", parts))
    a, long = _long_with_parts(pipe)
    assert client.post(f"/api/videos/{long}/long-parts", json={"parts": [[a, 4.0, 591.0]]}).status_code == 200
    time.sleep(0.2)
    assert called["parts"] == [[a, 4.0, 591.0]]


def test_rerender_long_replaces_file_and_parts(pipe, monkeypatch):
    a, long = _long_with_parts(pipe)
    (pipe.tmp / "l.mp4").write_bytes(b"old")
    monkeypatch.setattr("owae.pipeline.render_compilation", lambda parts, out, cfg, cancel=None, mix_tracks=False, intro=None:
                        (out.write_bytes(b"new"), round(sum(e - s for _, s, e in parts), 2))[1])
    pipe.rerender_long(long, [[a, 4.0, 591.0]])
    v = pipe.db.get_video(long)
    assert v["parts"] == [[a, 4.0, 591.0]] and v["duration"] == 587.0
    assert open(v["path"], "rb").read() == b"new"


def test_long_form_settings(client):
    assert client.put("/api/settings", json={"long_form": {"min_minutes": 0.5}}).status_code == 400
    assert client.put("/api/settings", json={"long_form": {"bogus": 1}}).status_code == 400
    assert client.put("/api/settings", json={"long_form": {"min_minutes": 4, "pad_s": 1.5}}).status_code == 200
    s = client.get("/api/settings").json()
    assert s["long_form"]["min_minutes"] == 4 and s["long_form"]["pad_s"] == 1.5


def test_full_matches_folder_setting(client, tmp_path):
    d = tmp_path / "fm"
    assert client.put("/api/settings", json={"full_matches_folder": str(d)}).status_code == 200
    assert d.exists() and client.get("/api/settings").json()["full_matches_folder"] == str(d).replace(chr(92), "/")


def test_long_title_settings(client):
    r = client.put("/api/settings", json={"long_titles": ["{kills} kills on {hero}", " "]})
    assert r.status_code == 200 and r.json()["long_titles"] == ["{kills} kills on {hero}"]


def test_long_parts_refused_when_a_recording_is_gone(client, pipe):
    a, long = _long_with_parts(pipe)
    pipe.db.update_video(long, sources=[a, 424242])
    r = client.post(f"/api/videos/{long}/long-parts", json={"parts": [[a, 4.0, 591.0]]})
    assert r.status_code == 409




def test_more_gives_different_options(client, pipe):
    from tests.conftest import long_video
    long = long_video(pipe)
    a = client.get(f"/api/videos/{long}/thumbs").json()["options"]
    b = client.post(f"/api/videos/{long}/thumbs/more").json()["options"]
    assert a != b


def test_choose_thumb_sets_file_next_to_video(client, pipe):
    from pathlib import Path
    from tests.conftest import long_video
    long = long_video(pipe)
    spec = client.get(f"/api/videos/{long}/thumbs").json()["options"][3]
    spec["headline"] = "MY OWN"
    assert client.post(f"/api/videos/{long}/thumb", json={"spec": spec}).status_code == 200
    row = pipe.db.get_video(long)
    assert row["thumb"].endswith(f"thumb_{long}.jpg") and Path(row["thumb"]).parent == Path(row["path"]).parent
    assert row["thumb_choice"]["headline"] == "MY OWN"


def test_preview_returns_jpeg(client, pipe):
    from tests.conftest import long_video
    long = long_video(pipe)
    r = client.post("/api/thumbs/preview", json={"vid": long, "spec": {"layout": "headline", "headline": "X"}})
    assert r.status_code == 200 and r.content[:2] == bytes([0xFF, 0xD8])


def test_art_list_and_settings(client, pipe, tmp_path):
    from PIL import Image
    from tests.conftest import long_video
    d = tmp_path / "art"
    assert client.put("/api/settings", json={"art_folder": str(d), "headlines": ["GG", " "]}).status_code == 200
    s = client.get("/api/settings").json()
    assert d.exists() and s["headlines"] == ["GG"] and s["art_folder"] == str(d).replace(chr(92), "/")
    Image.new("RGBA", (20, 40)).save(d / "Ashe - Hydra.png")
    Image.new("RGBA", (20, 40)).save(d / "Mercy.png")
    long = long_video(pipe)
    art = client.get(f"/api/videos/{long}/art").json()
    assert [a["skin"] for a in art] == ["Hydra", ""] and art[0]["main"] is True


def test_recut_keeps_the_chosen_thumbnail(client, pipe, monkeypatch):
    from PIL import Image
    from tests.conftest import long_video
    long = long_video(pipe)
    spec = client.get(f"/api/videos/{long}/thumbs").json()["options"][3]
    client.post(f"/api/videos/{long}/thumb", json={"spec": spec})
    chosen = pipe.db.get_video(long)["thumb"]
    monkeypatch.setattr("owae.pipeline.render_compilation", lambda parts, out, cfg, cancel=None, mix_tracks=False, intro=None:
                        (out.write_bytes(b"x"), round(sum(e - s for _, s, e in parts), 2))[1])
    frames = []
    real = __import__("owae.pipeline", fromlist=["extract_frame"]).extract_frame
    monkeypatch.setattr("owae.pipeline.extract_frame", lambda src, t, out, width=None: frames.append(str(out)) or real(src, t, out, width))
    pipe.rerender_long(long, [[pipe.db.get_video(long)["sources"][0], 4.0, 591.0]])
    v = pipe.db.get_video(long)
    assert v["thumb"] == chosen and chosen not in frames          # the chosen image is re-made, not overwritten by a frame
    assert Image.open(chosen).size == (1280, 720) and v["thumb_choice"]


def test_choose_thumb_refused_while_rerendering(client, pipe):
    from tests.conftest import long_video
    long = long_video(pipe)
    spec = client.get(f"/api/videos/{long}/thumbs").json()["options"][0]
    client.app.state.busy[long] = "re-rendering"
    assert client.post(f"/api/videos/{long}/thumb", json={"spec": spec}).status_code == 409


def test_thumb_options_have_a_revision(client, pipe):
    from tests.conftest import long_video
    long = long_video(pipe)
    a = client.get(f"/api/videos/{long}/thumbs").json()["rev"]
    pipe.make_thumb_options(long, pipe.db.get_video(long)["thumb_options"]["seed"])
    assert client.get(f"/api/videos/{long}/thumbs").json()["rev"] > a


def test_deleting_long_video_removes_its_thumbnail_files(client, pipe):
    from tests.conftest import long_video
    long = long_video(pipe)
    client.get(f"/api/videos/{long}/thumbs")
    files = list((pipe.data / "thumbs").glob(f"opt_{long}_*.jpg")) + [pipe.data / "thumbs" / f"long_{long}_bg.jpg"]
    assert all(f.exists() for f in files)
    assert client.post(f"/api/videos/{long}/delete").status_code == 200
    assert not any(f.exists() for f in files)


def test_spec_values_are_coerced():
    from owae.thumbs import ThumbSpec
    s = ThumbSpec.from_dict({"layout": "chat", "palette": ["x"], "art": 5, "chat_team": "false", "headline": 12})
    assert s.palette == "purple" and s.art is None and s.chat_team is False and s.headline == "12"


# --- Phase 3: Clips match mode, Make matches, Full matches -----------------------
def test_clips_match_mode_lists_full_matches(client, pipe):
    from tests.conftest import add_match, long_video
    a = add_match(pipe, "2026.11.25 - 00.10.00.01", kills=(1.0, 2.0, 3.0))
    rows = client.get("/api/clips?kind=match").json()
    assert [(r["id"], r["kills"], r["heroes"], r["edited_by"], r["making"]) for r in rows] == [(a, 3, ["Ashe"], None, False)]
    assert all(r["id"] != a for r in client.get("/api/clips").json())
    vid = long_video(pipe)
    used = pipe.db.get_video(vid)["source_id"]
    rows = client.get("/api/clips?kind=match").json()
    assert {r["id"]: r["edited_by"] for r in rows}[used] == vid
    assert [r["id"] for r in rows] == [a, used]                   # newest recording first


def test_make_matches_endpoint_limits(client, pipe, monkeypatch):
    from tests.conftest import add_match
    ids = [add_match(pipe, f"2026.11.25 - 00.{m}0.00.01") for m in range(1, 5)]
    monkeypatch.setattr(pipe, "_next_long", lambda: None)
    r = client.post("/api/matches/make", json={"sources": ids})
    assert r.status_code == 400 and "Up to 3" in r.json()["detail"]
    assert client.post("/api/matches/make", json={"sources": []}).status_code == 400
    assert client.post("/api/matches/make", json={"sources": ids[:2]}).json()["order"] == ids[:2]
    assert client.post("/api/matches/make", json={"sources": ids[:1]}).status_code == 409   # already queued
    clip = add_clip(pipe, "2023.01.01", "Mercy")
    assert client.post("/api/matches/make", json={"sources": [clip]}).status_code == 409


def test_matches_lists_videos_waiting_and_failed(client, pipe, monkeypatch):
    from tests.conftest import add_match, long_video
    vid = long_video(pipe)
    pipe.db.update_video(vid, intro={"source_id": pipe.db.get_video(vid)["source_id"], "start": 99.0, "end": 104.0})
    a = add_match(pipe, "2026.11.25 - 00.10.00.01")
    b = add_match(pipe, "2026.11.25 - 00.30.00.01")
    c = add_match(pipe, "2026.11.25 - 00.50.00.01")
    for sid in (a, b):
        pipe.db.update_source(sid, events={**pipe.db.get_source(sid)["events"], "long_error": "boom", "long_group": [b, a]})
    pipe.long_queue = [[c]]
    out = client.get("/api/matches").json()
    assert [m["long"]["id"] for m in out["videos"]] == [vid]
    assert out["videos"][0]["long"]["intro_len"] == 5.0 and out["videos"][0]["intro"]["start"] == 99.0
    assert out["waiting"] == [{"sources": [c], "state": "waiting", "names": ["Overwatch 2 2026.11.25 - 00.50.00.01.mp4"]}]
    assert [(f["sources"], f["error"]) for f in out["failed"]] == [([b, a], "boom")]
    monkeypatch.setattr(pipe, "_next_long", lambda: None)
    pipe.long_queue = []
    assert client.post("/api/matches/retry", json={"sources": [b, a]}).json()["order"] == [b, a]
    assert client.get("/api/matches").json()["failed"] == []


def test_long_parts_accepts_play_order(client, pipe, monkeypatch):
    from tests.conftest import add_match
    a = add_match(pipe, "2026.11.25 - 00.10.00.01")
    b = add_match(pipe, "2026.11.25 - 00.30.00.01")
    vid = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="review", source_id=b, sources=[b, a],
                            parts=[[b, 5.0, 590.0], [a, 5.0, 590.0]], duration=1170.0, title="t")
    monkeypatch.setattr(pipe, "rerender_long", lambda vid, parts: None)
    r = client.post(f"/api/videos/{vid}/long-parts", json={"parts": [[b, 50.0, 100.0], [b, 200.0, 300.0], [a, 10.0, 20.0]]})
    assert r.status_code == 200


def test_long_parts_passes_an_intro_set_in_cuts(client, pipe, monkeypatch):
    import time
    called = []
    monkeypatch.setattr(pipe, "rerender_long", lambda vid, parts, **kw: called.append(kw))
    a, long = _long_with_parts(pipe)
    body = {"parts": [[a, 4.0, 591.0]]}
    assert client.post(f"/api/videos/{long}/long-parts", json=body).status_code == 200            # intro not given: auto
    intro = {"source_id": a, "start": 100.0, "end": 118.0}
    assert client.post(f"/api/videos/{long}/long-parts", json={**body, "intro": intro, "intro_set": True}).status_code == 200
    time.sleep(0.2)
    assert client.post(f"/api/videos/{long}/long-parts", json={**body, "intro": None, "intro_set": True}).status_code == 200
    time.sleep(0.2)
    assert called == [{}, {"intro": {**intro, "manual": True}}, {"intro": None}]


def test_long_parts_refuses_a_bad_intro(client, pipe):
    a, long = _long_with_parts(pipe)
    for bad in ({"source_id": 999, "start": 1.0, "end": 12.0}, {"source_id": a, "start": 50.0, "end": 49.0},
                {"source_id": a, "start": 590.0, "end": 700.0}, {"source_id": a, "start": 10.0, "end": 11.0},
                {"source_id": a, "start": 10.0, "end": 50.0}):
        r = client.post(f"/api/videos/{long}/long-parts", json={"parts": [[a, 4.0, 591.0]], "intro": bad, "intro_set": True})
        assert r.status_code == 400, bad


def test_rerender_long_keeps_an_intro_set_by_hand(pipe, monkeypatch):
    a, long = _long_with_parts(pipe)
    seen = []
    monkeypatch.setattr("owae.pipeline.render_compilation", lambda parts, out, cfg, cancel=None, mix_tracks=False, intro=None:
                        (seen.append(intro), out.write_bytes(b"new"), 100.0)[2])
    pipe.rerender_long(long, [[a, 4.0, 591.0]], intro={"source_id": a, "start": 100.0, "end": 118.0})
    assert pipe.db.get_video(long)["intro"] == {"source_id": a, "start": 100.0, "end": 118.0}
    assert seen[-1][1:] == (100.0, 118.0)
    pipe.rerender_long(long, [[a, 4.0, 591.0]], intro=None)
    assert pipe.db.get_video(long)["intro"] is None and seen[-1] is None


def _fake_render(monkeypatch):
    monkeypatch.setattr("owae.pipeline.render_compilation", lambda parts, out, cfg, cancel=None, mix_tracks=False, intro=None:
                        (out.write_bytes(b"new"), round(sum(e - s for _, s, e in parts), 2))[1])


def test_rerender_long_drops_a_removed_match(pipe, monkeypatch):
    """Removing every range of a match in Cuts takes that match out of the video: it shows as
    unedited in Clips again, and its Shorts are no longer tied to this video."""
    from tests.conftest import add_match
    a = add_match(pipe, "2026.11.25 - 00.10.00.01")
    b = add_match(pipe, "2026.11.25 - 00.30.00.01")
    vid = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="review", source_id=b, sources=[b, a],
                            parts=[[b, 5.0, 590.0], [a, 5.0, 590.0]], duration=1170.0, title="t")
    kid_b = pipe.db.add_video(path=str(pipe.tmp / "kb.mp4"), kind="short", status="library", source_id=b, parent_id=vid)
    kid_a = pipe.db.add_video(path=str(pipe.tmp / "ka.mp4"), kind="short", status="library", source_id=a, parent_id=vid)
    _fake_render(monkeypatch)
    pipe.rerender_long(vid, [[a, 5.0, 590.0]])
    v = pipe.db.get_video(vid)
    assert v["sources"] == [a] and v["source_id"] == a
    assert pipe.db.get_video(kid_b)["parent_id"] is None and pipe.db.get_video(kid_a)["parent_id"] == vid


def test_match_clips_frees_a_removed_match(client, pipe, monkeypatch):
    from tests.conftest import add_match
    a = add_match(pipe, "2026.11.25 - 00.10.00.01")
    b = add_match(pipe, "2026.11.25 - 00.30.00.01")
    vid = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="review", source_id=b, sources=[b, a],
                            parts=[[b, 5.0, 590.0], [a, 5.0, 590.0]], duration=1170.0, title="t")
    _fake_render(monkeypatch)
    pipe.rerender_long(vid, [[b, 5.0, 590.0]])
    rows = {r["id"]: r["edited_by"] for r in client.get("/api/clips?kind=match").json()}
    assert rows[a] is None and rows[b] == vid


def test_match_video_leaves_and_rejoins_review(client, pipe):
    from tests.conftest import add_match
    a = add_match(pipe, "2026.11.25 - 00.10.00.01")
    vid = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="review", source_id=a, sources=[a],
                            parts=[[a, 5.0, 590.0]], duration=585.0, title="t")
    assert client.post(f"/api/videos/{vid}/unreview").status_code == 200
    assert pipe.db.get_video(vid)["status"] == "library"
    assert client.post(f"/api/videos/{vid}/review").status_code == 200
    assert pipe.db.get_video(vid)["status"] == "review"


def test_match_video_cannot_rejoin_review_once_its_recordings_are_gone(client, pipe, monkeypatch):
    from tests.conftest import add_match
    a = add_match(pipe, "2026.11.25 - 00.10.00.01")
    vid = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="review", source_id=a, sources=[a],
                            parts=[[a, 5.0, 590.0]], duration=585.0, title="t")
    monkeypatch.setattr(pipe, "recycle_source", lambda sid: pipe.db.update_source(sid, status="deleted"))
    assert client.post(f"/api/videos/{vid}/unreview?delete_originals_too=true").status_code == 200
    assert pipe.db.get_source(a) is None
    assert client.post(f"/api/videos/{vid}/review").status_code == 409


def test_compilation_still_cannot_go_to_review(client, pipe):
    vid = pipe.db.add_video(path=str(pipe.tmp / "c.mp4"), kind="compilation", status="library", sources=[])
    assert client.post(f"/api/videos/{vid}/review").status_code == 409


def test_old_make_long_endpoint_is_gone(client, pipe):
    from tests.conftest import add_match
    a = add_match(pipe, "2026.11.25 - 00.10.00.01")
    assert client.post(f"/api/matches/{a}/long").status_code in (404, 405)
