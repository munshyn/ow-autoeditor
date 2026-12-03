import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from owae.shortplan import plan_compilation
from owae.web.app import create_app
from tests.conftest import add_clip


@pytest.fixture
def client(pipe):
    return TestClient(create_app(pipe), base_url="http://127.0.0.1:8765")


def short(pipe, sources, status="library"):
    f = pipe.tmp / f"s{len(pipe.db.list_videos())}.mp4"
    f.write_bytes(b"v")
    return pipe.db.add_video(path=str(f), thumb=str(f.with_suffix(".jpg")), status=status,
                             source_id=sources[0], sources=sources, title="t", highlights=[])


def wait_for(cond, s=5):
    end = time.time() + s
    while time.time() < end and not cond():
        time.sleep(0.05)
    return cond()


def test_new_shorts_land_in_library(pipe):
    ids = [add_clip(pipe, f"2023.01.0{i}", "Widowmaker", 12) for i in range(1, 3)]   # 24 s: one Short
    pipe.make_shorts(ids)
    pipe._make_thread.join(5)
    assert [v["status"] for v in pipe.db.list_videos()] == ["library"]
    assert set(pipe.db.edited_map()) == set(ids)          # library Shorts count their clips as used


def test_add_and_remove_review(client, pipe):
    vid = short(pipe, [add_clip(pipe, "2023.02.01", "Ana")])
    assert client.post(f"/api/videos/{vid}/review").json()["status"] == "review"
    assert client.post(f"/api/videos/{vid}/unreview").json()["status"] == "library"


def test_delete_short_frees_clips(client, pipe):
    sid = add_clip(pipe, "2023.02.02", "Ana")
    vid = short(pipe, [sid])
    path = Path(pipe.db.get_video(vid)["path"])
    assert client.post(f"/api/videos/{vid}/delete").json()["ok"]
    assert pipe.db.get_video(vid) is None and not path.exists() and pipe.db.edited_map() == {}


def test_upload_recycles_original_clips(client, pipe, monkeypatch):
    a, b = add_clip(pipe, "2023.02.03", "Ana"), add_clip(pipe, "2023.02.04", "Ana")
    files = [Path(pipe.db.get_source(s)["path"]) for s in (a, b)]
    vid = short(pipe, [a, b], status="review")
    before = pipe.db.get_video(vid)["path"]
    monkeypatch.setattr("owae.web.app.youtube.upload", lambda *a, **k: "yt123")
    assert client.post(f"/api/videos/{vid}/approve").status_code == 200
    assert wait_for(lambda: pipe.db.get_video(vid)["status"] == "uploaded")
    assert wait_for(lambda: not any(f.exists() for f in files))
    assert wait_for(lambda: pipe.db.get_source(a) is None and pipe.db.get_source(b) is None)
    assert pipe.db.get_video(vid)["path"] == before and Path(before).exists()   # stays in the Shorts folder
    assert pipe.db.get_video(vid)["uploaded_at"] > time.time() - 60


def test_plan_compilation_takes_last_30s_up_to_5_min():
    clips = [(i, f"c{i:02d}", 90.0) for i in range(12, 0, -1)]          # 12 clips of 90 s, given out of order
    parts = plan_compilation(clips, max_total=300, piece=30)
    assert [p[0] for p in parts] == list(range(1, 11))                   # oldest 10
    assert all((p[1], p[2]) == (60.0, 90.0) for p in parts)
    short_clip = plan_compilation([(1, "a", 12.0)], 300, 30)
    assert short_clip == [(1, 0.0, 12.0)]


def test_compile_recycles_used_clips(client, pipe, monkeypatch):
    monkeypatch.setattr("owae.pipeline.render_compilation", lambda parts, out, cfg, cancel=None: (out.write_bytes(b"x"), 60.0)[1])
    ids = [add_clip(pipe, f"2023.03.0{i}", "Ana", duration=60) for i in range(1, 3)]
    files = [Path(pipe.db.get_source(s)["path"]) for s in ids]
    r = client.post("/api/clips/compile", json={"sources": ids}).json()
    assert r["clips"] == 2 and r["seconds"] == 60
    assert wait_for(lambda: any(v["kind"] == "compilation" for v in pipe.db.list_videos()))
    comp = client.get("/api/compilations").json()
    assert len(comp) == 1 and comp[0]["status"] == "compilation"
    assert wait_for(lambda: not any(f.exists() for f in files))


def test_short_keeps_hero_after_its_clips_are_deleted(client, pipe):
    sid = add_clip(pipe, "2023.06.01", "Mercy")
    vid = short(pipe, [sid])
    pipe.db.delete_source(sid)
    v = next(x for x in client.get("/api/videos").json() if x["id"] == vid)
    assert v["hero"] == "Mercy" and v["clips"][str(sid)]["deleted"] is True


def test_plan_compilations_full_batches_only():
    from owae.shortplan import plan_compilations
    clips = [(i, f"c{i:02d}", 90.0) for i in range(1, 33)]             # 32 clips
    groups = plan_compilations(clips, 300, 30)
    assert [len(g) for g in groups] == [10, 10, 10]                    # 3 compilations, 2 clips left
    assert [p[0] for p in groups[0]] == list(range(1, 11)) and groups[2][-1][0] == 30
    assert [len(g) for g in plan_compilations(clips[:5], 300, 30)] == [5]   # too few for a full one: make it anyway
    assert [len(g) for g in plan_compilations(clips[:15], 300, 30)] == [10]


def test_compile_makes_several(client, pipe, monkeypatch):
    monkeypatch.setattr("owae.pipeline.render_compilation", lambda parts, out, cfg, cancel=None: (out.write_bytes(b"x"), 60.0)[1])
    ids = [add_clip(pipe, f"2023.07.{i:02d}", "Ana", duration=60) for i in range(1, 24)]   # 23 clips
    r = client.post("/api/clips/compile", json={"sources": ids}).json()
    assert r["compilations"] == 2 and r["clips"] == 20 and len(r["left"]) == 3
    assert wait_for(lambda: len(client.get("/api/compilations").json()) == 2, 10)
    assert wait_for(lambda: all(pipe.db.get_source(s) is None for s in ids[:20]))
    assert all(pipe.db.get_source(s) for s in ids[20:])


def test_short_can_go_to_review_after_its_originals_are_deleted(client, pipe):
    a, b = add_clip(pipe, "2023.04.01", "Ana"), add_clip(pipe, "2023.04.02", "Ana")
    vid = short(pipe, [a, b])
    files = [Path(pipe.db.get_source(s)["path"]) for s in (a, b)]
    r = client.post(f"/api/videos/{vid}/delete-originals").json()
    assert r["deleted"] == 2 and not any(f.exists() for f in files)
    assert all(c["deleted"] for c in r["clips"].values())
    assert pipe.db.get_video(vid)["path"]                                  # the Short itself stays
    assert client.post(f"/api/videos/{vid}/review").status_code == 200     # it can't be re-cut, but can be uploaded


def test_unreview_can_delete_originals(client, pipe):
    a = add_clip(pipe, "2023.04.03", "Ana")
    vid = short(pipe, [a], status="review")
    assert client.post(f"/api/videos/{vid}/unreview").json()["status"] == "library"
    assert pipe.db.get_source(a)                                            # just moved
    client.post(f"/api/videos/{vid}/review")
    r = client.post(f"/api/videos/{vid}/unreview?delete_originals_too=true").json()
    assert r["status"] == "library" and pipe.db.get_source(a) is None


def test_status_lists_rerenders(client, pipe, monkeypatch):
    import threading
    gate = threading.Event()
    monkeypatch.setattr(pipe, "rerender", lambda vid, segs: gate.wait(5))
    a = add_clip(pipe, "2023.04.05", "Ana")
    vid = short(pipe, [a], status="review")
    pipe.db.update_video(vid, highlights=[{"start": 1, "end": 9, "kills": 2, "kind": "multikill", "score": 1, "label": "x",
                                           "source_id": a}])
    assert client.get("/api/status").json()["rerendering"] == []
    assert client.post(f"/api/videos/{vid}/trim", json={"segments": [{"index": 0, "start": 2, "end": 9}]}).status_code == 200
    assert client.get("/api/status").json()["rerendering"] == [{"id": vid, "what": "re-rendering", "title": "t"}]
    gate.set()
    assert wait_for(lambda: client.get("/api/status").json()["rerendering"] == [])


def test_uploading_match_short_keeps_the_match_recording(client, pipe, monkeypatch):
    from tests.conftest import add_match
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    rec = Path(pipe.db.get_source(sid)["path"])
    long = pipe.db.add_video(path="l.mp4", kind="long", status="uploaded", privacy="public", youtube_id="LONGID",
                             source_id=sid, sources=[sid])
    vid = short(pipe, [sid], status="review")
    pipe.db.update_video(vid, parent_id=long, description="CLEAN 3K")
    sent = {}
    monkeypatch.setattr("owae.web.app.youtube.upload", lambda path, title, desc, *a, **k: sent.setdefault("d", desc) and "SHORTID")
    assert client.post(f"/api/videos/{vid}/approve").status_code == 200
    assert wait_for(lambda: pipe.db.get_video(vid)["status"] == "uploaded")
    time.sleep(0.2)
    assert rec.exists() and pipe.db.get_source(sid) is not None
    assert sent["d"].endswith("Full match: https://youtu.be/LONGID")
    assert pipe.db.get_video(vid)["description"].endswith("Full match: https://youtu.be/LONGID")


def test_long_video_uploads_from_library_and_keeps_recording(client, pipe, monkeypatch):
    from tests.conftest import add_match
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    f = pipe.tmp / "long.mp4"
    f.write_bytes(b"x")
    long = pipe.db.add_video(path=str(f), kind="long", status="review", source_id=sid, sources=[sid], title="t")
    monkeypatch.setattr("owae.web.app.youtube.upload", lambda *a, **k: "LONGID")
    assert client.post(f"/api/videos/{long}/approve").status_code == 200
    assert wait_for(lambda: pipe.db.get_video(long)["status"] == "uploaded")
    time.sleep(0.2)
    assert pipe.db.get_source(sid) is not None


def test_quota_error_is_friendly():
    from owae.youtube import friendly_error
    assert "Try again tomorrow" in friendly_error(Exception('<HttpError 403 ... "reason": "quotaExceeded">'))
    assert friendly_error(Exception("boom")) == "boom"


def test_long_upload_sends_chosen_thumbnail(client, pipe, monkeypatch):
    from tests.conftest import long_video
    long = long_video(pipe, chosen=True)
    sent = {}
    monkeypatch.setattr("owae.web.app.youtube.upload", lambda *a, **k: "LONGID")
    monkeypatch.setattr("owae.web.app.youtube.set_thumbnail", lambda vid, path, *a: sent.update(vid=vid, path=str(path)))
    assert client.post(f"/api/videos/{long}/approve").status_code == 200
    assert wait_for(lambda: sent.get("vid") == "LONGID")
    assert sent["path"].endswith(f"thumb_{long}.jpg")


def test_thumbnail_failure_keeps_upload(client, pipe, monkeypatch):
    from tests.conftest import long_video
    long = long_video(pipe, chosen=True)
    monkeypatch.setattr("owae.web.app.youtube.upload", lambda *a, **k: "LONGID")

    def boom(*a):
        raise Exception("The authenticated user doesn't have permissions to upload and set custom video thumbnails")
    monkeypatch.setattr("owae.web.app.youtube.set_thumbnail", boom)
    client.post(f"/api/videos/{long}/approve")
    assert wait_for(lambda: pipe.db.get_video(long)["thumb_error"])
    assert pipe.db.get_video(long)["status"] == "uploaded"
    monkeypatch.setattr("owae.web.app.youtube.set_thumbnail", lambda *a: None)
    assert client.post(f"/api/videos/{long}/thumb-upload").status_code == 200
    assert wait_for(lambda: not pipe.db.get_video(long)["thumb_error"])


def test_no_thumbnail_sent_without_a_choice(client, pipe, monkeypatch):
    from tests.conftest import long_video
    long = long_video(pipe)
    sent = []
    monkeypatch.setattr("owae.web.app.youtube.upload", lambda *a, **k: "LONGID")
    monkeypatch.setattr("owae.web.app.youtube.set_thumbnail", lambda *a: sent.append(a))
    client.post(f"/api/videos/{long}/approve")
    assert wait_for(lambda: pipe.db.get_video(long)["status"] == "uploaded")
    time.sleep(0.2)
    assert sent == []


# --- Shorts are independent of match videos ------------------------------------------------
def test_match_short_goes_to_review_without_waiting_for_the_match(client, pipe):
    from tests.conftest import add_match
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    pipe.db.add_video(path="l.mp4", kind="long", status="review", source_id=sid, sources=[sid])
    vid = short(pipe, [sid])
    assert client.post(f"/api/videos/{vid}/review").status_code == 200


def test_short_knows_the_match_video_of_its_recording(client, pipe):
    from tests.conftest import add_match
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    vid = short(pipe, [sid])
    other = short(pipe, [add_clip(pipe, "2023.09.01", "Ana")])
    row = lambda i: next(x for x in client.get("/api/videos").json() if x["id"] == i)
    assert row(vid)["from_match"] is True and row(vid)["match_video"] is None and row(other)["from_match"] is False
    long = pipe.db.add_video(path="l.mp4", kind="long", status="uploaded", privacy="public", youtube_id="LONGID",
                             source_id=sid, sources=[sid])
    assert row(vid)["match_video"] == {"id": long, "youtube_id": "LONGID", "status": "uploaded", "privacy": "public"}
    m = client.get("/api/matches").json()["videos"][0]
    assert [k["id"] for k in m["shorts"]] == [vid]              # "Shorts from this match": by shared recording


def test_make_shorts_straight_from_a_full_match(client, pipe):
    from tests.conftest import add_match
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01", kills=(100.0, 103.0, 300.0, 302.0))
    hls = client.get(f"/api/clips/{sid}/match-highlights").json()
    assert len(hls) == 2 and all(h["hero"] == "Ashe" for h in hls)
    r = client.post(f"/api/clips/{sid}/match-shorts", json={"indexes": [0]})
    assert r.status_code == 200 and len(r.json()["shorts"]) == 1
    assert wait_for(lambda: any(v["kind"] != "long" for v in pipe.db.list_videos()))
    pipe._make_thread.join(5)
    made = [v for v in pipe.db.list_videos() if v["kind"] != "long"]
    assert len(made) == 1 and made[0]["status"] == "library" and made[0]["parent_id"] is None
    assert client.get(f"/api/clips/{add_clip(pipe, '2023.09.02', 'Ana')}/match-highlights").status_code == 409


# --- recordings in use by something in review can't be deleted -------------------------------
def test_delete_originals_refused_while_another_short_using_them_is_in_review(client, pipe):
    a = add_clip(pipe, "2023.10.01", "Ana")
    mine, theirs = short(pipe, [a]), short(pipe, [a], status="review")
    r = client.post(f"/api/videos/{mine}/delete-originals")
    assert r.status_code == 409 and "review" in r.json()["detail"] and pipe.db.get_source(a)


def test_recording_of_a_match_video_in_review_cannot_be_deleted(client, pipe):
    from tests.conftest import add_match
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    long = pipe.db.add_video(path="l.mp4", kind="long", status="review", source_id=sid, sources=[sid], title="My match")
    vid = short(pipe, [sid])
    assert client.post(f"/api/videos/{vid}/delete-originals").status_code == 409
    assert client.post(f"/api/videos/{long}/delete-originals").status_code == 409     # itself, while in review
    assert client.post(f"/api/clips/{sid}/delete").status_code == 409
    r = client.post("/api/clips/delete", json={"sources": [sid]}).json()
    assert r["deleted"] == [] and "My match" in r["failed"][0]["reason"]
    assert pipe.db.get_source(sid)


def test_taking_itself_out_of_review_may_delete_unless_another_uses_them(client, pipe):
    a, b = add_clip(pipe, "2023.10.02", "Ana"), add_clip(pipe, "2023.10.03", "Ana")
    alone = short(pipe, [a], status="review")
    assert client.post(f"/api/videos/{alone}/unreview?delete_originals_too=true").status_code == 200
    assert pipe.db.get_source(a) is None
    one, two = short(pipe, [b], status="review"), short(pipe, [b], status="failed")
    assert client.post(f"/api/videos/{one}/unreview?delete_originals_too=true").status_code == 409
    assert pipe.db.get_video(one)["status"] == "review" and pipe.db.get_source(b)


def test_upload_keeps_clips_another_short_in_review_still_uses(client, pipe, monkeypatch):
    a = add_clip(pipe, "2023.10.04", "Ana")
    up, waiting = short(pipe, [a], status="review"), short(pipe, [a], status="review")
    monkeypatch.setattr("owae.web.app.youtube.upload", lambda *x, **k: "yt1")
    assert client.post(f"/api/videos/{up}/approve").status_code == 200
    assert wait_for(lambda: pipe.db.get_video(up)["status"] == "uploaded")
    time.sleep(0.3)
    assert pipe.db.get_source(a) is not None