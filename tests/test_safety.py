"""Safety fixes from the QA review (29 Nov 2026)."""
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from owae.web.app import create_app
from tests.conftest import add_clip, long_video
from tests.test_library import short, wait_for

ORIGIN = "http://127.0.0.1:8765"


@pytest.fixture
def client(pipe):
    return TestClient(create_app(pipe), base_url=ORIGIN)


@pytest.fixture(autouse=True)
def temp_heroes(pipe):   # never the real assets/heroes folder
    pipe.heroes.folder = pipe.tmp / "assets" / "heroes"
    pipe.heroes.folder.mkdir(parents=True)


# 1. an upload cut off by closing the app -------------------------------------
def test_interrupted_upload_becomes_failed_at_start(pipe):
    vid = pipe.db.add_video(path="x.mp4", status="uploading", title="t")
    create_app(pipe)
    v = pipe.db.get_video(vid)
    assert v["status"] == "failed" and "interrupted" in v["error"]


# 2. Approve twice at once uploads once ---------------------------------------
def test_claim_video_is_atomic(pipe):
    vid = pipe.db.add_video(path="x.mp4", status="review", title="t")
    assert pipe.db.claim_video(vid, ("review", "failed"), status="uploading")
    assert not pipe.db.claim_video(vid, ("review", "failed"), status="uploading")


def test_parallel_approve_uploads_once(client, pipe, monkeypatch):
    sid = add_clip(pipe, "2023.02.03", "Ana")
    vid = short(pipe, [sid], status="review")
    calls, gate = [], threading.Event()

    def slow_upload(*a, **k):
        calls.append(1)
        gate.wait(5)
        return "yt1"

    monkeypatch.setattr("owae.web.app.youtube.upload", slow_upload)
    codes: list[int] = []
    ts = [threading.Thread(target=lambda: codes.append(client.post(f"/api/videos/{vid}/approve").status_code))
          for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    gate.set()
    assert sorted(codes) == [200] + [409] * 5
    assert wait_for(lambda: pipe.db.get_video(vid)["status"] == "uploaded")
    assert len(calls) == 1


# 3. other websites can't press the app's buttons -----------------------------
def test_cross_site_post_refused(client, pipe):
    vid = pipe.db.add_video(path="x.mp4", status="review", title="t")
    r = client.post(f"/api/videos/{vid}/unreview", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert pipe.db.get_video(vid)["status"] == "review"


def test_foreign_host_refused(client):   # DNS rebinding: a web page reaching 127.0.0.1 under its own name
    assert client.get("/api/status", headers={"Host": "evil.example:8765"}).status_code == 403


def test_own_page_allowed(client, pipe):
    vid = pipe.db.add_video(path="x.mp4", status="review", title="t")
    assert client.post(f"/api/videos/{vid}/unreview", headers={"Origin": ORIGIN}).status_code == 200
    assert client.get("/api/status", headers={"Host": "localhost:8765"}).status_code == 200


# 4. hero names can't reach outside the heroes folder -------------------------
@pytest.mark.parametrize("name", ["..", ".", " .. ", "...", "a/../.."])
def test_forget_bad_hero_name_refused(client, pipe, name):
    marker = pipe.heroes.folder.parent / "keep.txt"
    marker.write_text("x")
    assert client.post("/api/heroes/forget", json={"hero": name}).status_code == 400
    assert marker.exists() and pipe.heroes.folder.exists()


def test_heroes_remove_never_leaves_its_folder(pipe):
    marker = pipe.heroes.folder.parent / "keep.txt"
    marker.write_text("x")
    pipe.heroes.remove("..")
    assert marker.exists() and pipe.heroes.folder.exists()


def test_clip_hero_dots_refused(client, pipe):
    sid = add_clip(pipe, "2023.02.05", "Ana")
    assert client.post(f"/api/clips/{sid}/hero", json={"hero": ".."}).status_code == 400


# 5. delete guard gaps ---------------------------------------------------------
@pytest.fixture
def fake_compile(monkeypatch):
    def render(files, out, cfg, cancel=None):
        out.write_bytes(b"x")
        return 20.0
    monkeypatch.setattr("owae.pipeline.render_compilation", render)


def test_compile_keeps_clips_a_short_in_review_needs(pipe, fake_compile):
    a, b = add_clip(pipe, "2023.03.01", "Ana"), add_clip(pipe, "2023.03.02", "Ana")
    short(pipe, [a], status="review")
    pipe._compile([(a, 0.0, 10.0), (b, 0.0, 10.0)])
    assert pipe.db.get_source(a) is not None           # still needed by the Short in review
    assert pipe.db.get_source(b) is None               # free: recycled as before


def test_compile_keeps_match_recording_in_review(pipe, fake_compile):
    vid = long_video(pipe)
    sid = pipe.db.get_video(vid)["source_id"]
    pipe._compile([(sid, 0.0, 10.0)])
    assert pipe.db.get_source(sid) is not None


def test_delete_clip_while_analysing_refused(client, pipe):
    sid = add_clip(pipe, "2023.03.03", "Ana", status="analyzing")
    r = client.post(f"/api/clips/{sid}/delete")
    assert r.status_code == 409 and pipe.db.get_source(sid) is not None


def test_delete_clip_waiting_for_match_video_refused(client, pipe):
    sid = add_clip(pipe, "2023.03.04", "Ana")
    pipe.long_queue.append([sid])
    r = client.post(f"/api/clips/{sid}/delete")
    assert r.status_code == 409 and pipe.db.get_source(sid) is not None


def test_restore_match_video_without_recordings_refused(client, pipe):
    vid = long_video(pipe)
    sid = pipe.db.get_video(vid)["source_id"]
    pipe.db.update_video(vid, status="rejected")
    pipe.db.delete_source(sid)
    assert client.post(f"/api/videos/{vid}/restore").status_code == 409
    assert pipe.db.get_video(vid)["status"] == "rejected"


# 6. nothing else while a re-render runs ---------------------------------------
def test_trim_and_approve_refused_while_rerendering(client, pipe):
    sid = add_clip(pipe, "2023.03.05", "Ana")
    vid = short(pipe, [sid], status="review")
    pipe.db.update_video(vid, highlights=[{"start": 0, "end": 8, "kills": 2, "kind": "multikill", "score": 1,
                                           "label": "x", "source_id": sid}])
    client.app.state.busy[vid] = "re-rendering"
    body = {"segments": [{"start": 0, "end": 5, "index": 0}]}
    assert client.post(f"/api/videos/{vid}/trim", json=body).status_code == 409
    assert client.post(f"/api/videos/{vid}/approve").status_code == 409


# 7. title ideas for match videos and compilations ----------------------------
def test_title_preview_skips_match_videos(client, pipe):
    long_video(pipe)       # newest video is a match video with no highlights
    r = client.post("/api/titles/preview", json={})
    assert r.status_code == 200


def test_retitle_match_video(client, pipe):
    vid = long_video(pipe)
    pipe.db.update_video(vid, title_options=["A", "B", "C"])
    r = client.post(f"/api/videos/{vid}/retitle")
    assert r.status_code == 200 and sorted(r.json()["title_options"]) == ["A", "B", "C"]


# speed: the page re-reads its lists only when something changed --------------
def test_status_rev_moves_on_change(client, pipe):
    vid = pipe.db.add_video(path="x.mp4", status="review", title="t")
    r1 = client.get("/api/status").json()["rev"]
    assert client.get("/api/status").json()["rev"] == r1           # nothing changed
    client.patch(f"/api/videos/{vid}", json={"title": "new"})
    assert client.get("/api/status").json()["rev"] != r1


def test_db_uses_wal(pipe):
    assert pipe.db.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
