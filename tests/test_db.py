import time

import pytest

from owae.db import DB
from owae.highlights import Highlight


@pytest.fixture
def db(tmp_path):
    d = DB(tmp_path / "t.db")
    for i in range(1, 4):
        d.add_source(f"c{i}.mp4", 1, 1)
    return d


def vid(db, **kw):
    return db.add_video(**{"path": "x.mp4", "status": "review", **kw})


def test_edited_from_sources_list(db):
    v = vid(db, source_id=1, sources=[1, 2])
    assert db.edited_map() == {1: v, 2: v}


def test_legacy_video_uses_source_id(db):
    v = vid(db, source_id=3)
    assert db.edited_map() == {3: v}


def test_rejected_frees(db):
    v = vid(db, source_id=1, sources=[1])
    db.update_video(v, status="rejected")
    assert db.edited_map() == {}


def test_unmark_then_reuse(db):
    a = vid(db, source_id=1, sources=[1])
    time.sleep(0.01)
    db.unmark_source(1)
    assert db.edited_map() == {}
    time.sleep(0.01)
    b = vid(db, source_id=1, sources=[1])
    assert db.edited_map() == {1: b}
    assert any(v["id"] == a for v in db.list_videos("review"))


def test_delete_rows(db):
    v = vid(db, source_id=1)
    db.delete_video(v)
    db.delete_source(1)
    assert db.get_video(v) is None and db.get_source(1) is None


def test_highlight_without_source_id_loads():
    h = Highlight(**{"start": 0, "end": 1, "kills": 2, "kind": "multikill", "score": 1, "label": "x"})
    assert h.source_id is None


def test_relink_moved_source(tmp_path, db):
    old = tmp_path / "old" / "Overwatch 2 2026.11.25 - 00.16.00.02.mp4"   # never created: gone
    sid = db.add_source(str(old), 1234, 1.0)
    new = tmp_path / "new" / "Overwatch 2 2026.11.25 - 00.16.00.02.mp4"
    assert db.relink_source(str(new), 1234) == sid
    assert db.get_source(sid)["path"] == str(new)


def test_relink_needs_same_size(tmp_path, db):
    db.add_source(str(tmp_path / "gone" / "a.mp4"), 1234, 1.0)
    assert db.relink_source(str(tmp_path / "x" / "a.mp4"), 999) is None


def test_relink_ignores_source_that_still_exists(tmp_path, db):
    f = tmp_path / "a.mp4"
    f.write_bytes(b"x" * 10)
    db.add_source(str(f), 10, 1.0)
    assert db.relink_source(str(tmp_path / "copy" / "a.mp4"), 10) is None


def test_relink_skips_when_new_path_already_known(tmp_path, db):
    """A copy was added as its own row; the original file is later deleted: no crash, no relink."""
    gone = tmp_path / "x" / "a.mp4"
    db.add_source(str(gone), 50, 1.0)
    copy = tmp_path / "y" / "a.mp4"
    db.add_source(str(copy), 50, 1.0)
    assert db.relink_source(str(copy), 50) is None


def test_children_and_clear_parent(db):
    long = vid(db, kind="long", status="library", parts=[[1, 0.0, 10.0]])
    a, b = vid(db, parent_id=long), vid(db, parent_id=long)
    vid(db)                                                # unrelated
    assert [v["id"] for v in db.children(long)] == [a, b]
    assert db.get_video(long)["parts"] == [[1, 0.0, 10.0]]
    db.clear_parent(long)
    assert db.children(long) == [] and db.get_video(a)["parent_id"] is None


def test_long_library_becomes_review_on_open(tmp_path):
    db = DB(tmp_path / "m.db")
    vid = db.add_video(path="l.mp4", kind="long", status="review")
    short = db.add_video(path="s.mp4", kind="short", status="library")
    with db.lock:
        db.conn.execute("UPDATE videos SET status='library' WHERE id=?", (vid,))   # a Phase 2 long video
        db.conn.execute("PRAGMA user_version=0")                                    # in a Phase 2 database
        db.conn.commit()
    db = DB(tmp_path / "m.db")
    assert db.get_video(vid)["status"] == "review" and db.get_video(short)["status"] == "library"
    db.update_video(vid, intro={"source_id": 1, "start": 2.0, "end": 9.0}, manual=1)
    assert db.get_video(vid)["intro"] == {"source_id": 1, "start": 2.0, "end": 9.0} and db.get_video(vid)["manual"] == 1


def test_match_video_taken_out_of_review_stays_out_after_restart(tmp_path):
    db = DB(tmp_path / "m.db")
    vid = db.add_video(path="l.mp4", kind="long", status="review")
    db.update_video(vid, status="library")              # Remove from review
    db = DB(tmp_path / "m.db")
    assert db.get_video(vid)["status"] == "library"
