# Phase 2, Plan 2: long videos, Matches page, match Shorts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every analysed full match becomes a cut 1080p long video with mixed game + mic audio, shown on a new Library → Matches page where the user reviews cuts, uploads it, and makes 30 s Shorts from its highlights that link back to it.

**Architecture:** Builds on Plan 1's match analysis (`events.kind == "match"`, `hud`, `heroes`, `cutlist.cut_list`). New pure module `owae/longform.py` (grouping matches, cut parts, chapter times, long titles); renderer gains two-track audio mixing; pipeline gains long-video rendering in the existing "making" slot; app gains `/api/matches` and a few endpoints; `index.html` gains the Matches page and small changes to Shorts, Uploaded and Settings. Thumbnails, chat OCR and map reading are Plan 3.

**Tech Stack:** Python 3.10 (`.venv`), FastAPI, SQLite, ffmpeg (NVENC chain), PyAV, single-file UI `owae/web/index.html`, pytest (`.venv/Scripts/python -m pytest -q`, 96 passing at start).

**Spec:** `docs/superpowers/specs/2026-11-25-long-form-design.md` sections 5, 6, 8, 9, 10, 11, 12, 13, and the YouTube parts of 7's order-of-work step (full-match line, Link full match, quota message). Plan 1 results are at the end of `docs/superpowers/plans/2026-11-27-phase2-plan1-foundation.md`.

**Not a git repo:** where a task would commit, run the whole suite instead and keep it green.

## Global Constraints

- Long video: 1920×1080, 60 fps, the existing encoder chain (hevc_nvenc → h264_nvenc → libx264), both audio tracks mixed (`amix`, no normalising down), loudness pass, 80 ms fade at each cut. Output `long_<id>_<stamp>.mp4` in `E:/Husny/Youtube/Full matches` (setting `folders.full_matches`).
- The long video is made automatically once a match is analysed; it shares the single "making" slot with Make Shorts and Compile; Processing shows "Making long video (n/m)".
- One recording = one long video; a match whose cut length is under 5 min joins the next recording if that one started within 15 min of this one ending (`long_form.join_under_min: 5`, `long_form.join_within_min: 15`).
- Match Shorts are made only when the user presses **Make Shorts** on the match card; at most 30 s, one hero; both audio tracks mixed; status `library` with `parent_id`; no new status.
- **Add to review** for a match Short is refused until its long video is uploaded as Public ("Waiting for the full match to be public").
- Long videos never go to To review; they are uploaded from the match card with the existing upload window; their statuses are `library → uploading → uploaded / failed`.
- A match recording is never sent to the Recycle Bin automatically (not after a Short upload, not after a long upload). It is offered for deletion only when the long video and all its Shorts are uploaded or deleted; ⋯ → Delete original recording is always there.
- No comments are posted and no new YouTube scope is requested. A match Short's description gets `Full match: https://youtu.be/<id>`.
- The Matches page has no hero filter. Existing pages (Clips, Shorts, Compilation, To review, Uploaded) keep working; long videos never appear on the Shorts page or the Failed tab.
- Quota exhaustion shows "YouTube's daily upload limit is used up. Try again tomorrow."

## Review Focus

1. A match whose long video failed to render (ffmpeg error, missing file): the card must show the error and **Make long video** again, and the auto-maker must not retry it in a loop. Test in Task 4.
2. Deleting a long video that has Shorts: the Shorts stay, lose their link (`parent_id` cleared) and their Add to review unlocks. Test in Task 5.
3. Uploading a match Short must not recycle the match recording (today's approve recycles every source). Test in Task 5.
4. A recording that is still being analysed, or a short match waiting for a possible partner, must not be rendered early or twice (auto-maker runs after every analysis and at start). Test in Task 3/4.
5. "Put back" a cut, then Re-render: the new parts must still be ordered, non-overlapping and inside the recording; a bad payload is a 400, not a broken file. Test in Task 7.

---

### Task 1: Storage and hero stretches without gaps

**Files:**
- Modify: `owae/db.py` (`MIGRATIONS`, `JSON_FIELDS`, new `children`, `clear_parent`)
- Modify: `owae/pipeline.py` `_hero_stretches`
- Test: `tests/test_db.py`, `tests/test_pipeline.py`

**Interfaces:**
- Produces: `videos.parent_id INTEGER` (a match Short's long video), `videos.parts TEXT` JSON `[[source_id, start, end], ...]` in play order, `videos.related_done INTEGER DEFAULT 0`. `parts` added to `JSON_FIELDS`.
- Produces: `DB.children(vid: int) -> list[dict]` (videos with `parent_id == vid`, oldest first); `DB.clear_parent(vid: int) -> None` (sets `parent_id = NULL` on its children).
- Changes: `Pipeline._hero_stretches` gives a stretch with no portrait (`hero None`) its previous neighbour's hero (the next one's if it is first), then merges equal neighbours — the deferred Plan 1 minor.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_db.py
def test_children_and_clear_parent(db):
    long = vid(db, kind="long", status="library", parts=[[1, 0.0, 10.0]])
    a, b = vid(db, parent_id=long), vid(db, parent_id=long)
    vid(db)                                                # unrelated
    assert [v["id"] for v in db.children(long)] == [a, b]
    assert db.get_video(long)["parts"] == [[1, 0.0, 10.0]]
    db.clear_parent(long)
    assert db.children(long) == [] and db.get_video(a)["parent_id"] is None
```

```python
# tests/test_pipeline.py
def test_hero_stretches_fill_unknown_from_neighbour(pipe, monkeypatch):
    names = iter([("Ashe", None), ("Ashe", None)])
    monkeypatch.setattr("owae.pipeline.identify", lambda s, bank: next(names))
    out = pipe._hero_stretches([(1.0, None), (40.0, None)], [[0, 10], [12, 13], [30, 50]])
    assert out == [{"start": 0, "end": 50, "hero": "Ashe"}]
```

Update `test_hero_stretches_unknown_and_different` (Plan 1): its expected value becomes `[{"start": 0, "end": 30, "hero": "Ashe"}]`.

- [ ] **Step 2: Run to see them fail** — `.venv/Scripts/python -m pytest tests/test_db.py tests/test_pipeline.py -q` — Expected: FAIL (`no such column: parent_id`, wrong merge).
- [ ] **Step 3: Implement** the three migrations (`"ALTER TABLE videos ADD COLUMN parent_id INTEGER"`, `"... parts TEXT"`, `"... related_done INTEGER DEFAULT 0"`), `children`, `clear_parent`, and the neighbour fill.
- [ ] **Step 4: Run the suite** — Expected: all pass.

---

### Task 2: Two-track audio mix in the renderers

**Files:**
- Modify: `owae/renderer.py` (`audio_tracks`, `compilation_graph`, `render_compilation`, `build_filter`/`render_short`)
- Test: `tests/test_renderer.py` (new)

**Interfaces:**
- Produces: `audio_tracks(path: str | Path) -> int` (number of audio streams, via PyAV; 0 if unreadable).
- Produces: `compilation_graph(parts: list[tuple[str | Path, float, float]], cfg: dict, tracks: list[int]) -> str` — today's graph from `render_compilation`, pulled out unchanged except: when `tracks[i] >= 2` the part's audio is `[i:a:0][i:a:1]amix=inputs=2:duration=longest:normalize=0,` followed by the existing `aresample...afade` chain; with 1 track it is exactly today's `[i:a]...`.
- Changes: `render_compilation(parts, out, cfg, cancel=None, mix_tracks: bool = False)` — counts tracks per part only when `mix_tracks`, else passes `[1] * len(parts)` (compilations unchanged).
- Changes: `render_short(sources, segs, out, cfg, cancel=None, mix_tracks: bool = False)` — same rule for each segment's audio in `build_filter` (add a `tracks: list[int] | None = None` parameter to `build_filter`).

- [ ] **Step 1: Write the failing tests**

```python
import subprocess
import av
from owae.renderer import FFMPEG, audio_tracks, compilation_graph, render_compilation

CFG = {"loudness_lufs": -14, "encoder": "libx264"}

def _two_track(path, seconds=4):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=60:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=f=440:duration={seconds}", "-f", "lavfi", "-i", f"sine=f=880:duration={seconds}",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-c:a", "aac", str(path)], check=True)
    return path

def test_audio_tracks(tmp_path):
    assert audio_tracks(_two_track(tmp_path / "a.mp4")) == 2
    assert audio_tracks(tmp_path / "missing.mp4") == 0

def test_graph_mixes_only_two_track_parts():
    g = compilation_graph([("a.mp4", 0, 2), ("b.mp4", 1, 3)], CFG, [2, 1])
    assert "[0:a:0][0:a:1]amix=inputs=2:duration=longest:normalize=0" in g
    assert "[1:a]aresample" in g and "[1:a:0]" not in g

def test_render_long_from_two_track_source(tmp_path):
    src = _two_track(tmp_path / "m.mp4")
    out = tmp_path / "o.mp4"
    secs = render_compilation([(src, 0.5, 1.5), (src, 2.0, 3.5)], out, CFG, mix_tracks=True)
    assert secs == 2.5
    with av.open(str(out)) as f:
        assert len(f.streams.audio) == 1 and f.streams.video[0].width == 1920
        assert abs(float(f.duration) / 1e6 - 2.5) < 0.2
```

- [ ] **Step 2: Run to see them fail** — `.venv/Scripts/python -m pytest tests/test_renderer.py -q` — Expected: ImportError (`audio_tracks`).
- [ ] **Step 3: Implement.** Keep the compilation output byte-for-byte the same for `mix_tracks=False` (graph string identical to today's).
- [ ] **Step 4: Run the suite** — Expected: all pass.

---

### Task 3: Long-video planning (pure)

**Files:**
- Create: `owae/longform.py`
- Test: `tests/test_longform.py` (new)

**Interfaces:**
- Produces:

```python
def recorded_at(path: str) -> float | None:
    """Start time (epoch s) from an NVIDIA name like 'Overwatch 2 2026.11.25 - 00.16.00.02.mp4'."""

@dataclass
class MatchInfo:
    source_id: int
    path: str
    duration: float
    cut_seconds: float          # total of its cut_list

def plan_long_videos(matches: list[MatchInfo], now: float, join_under: float = 300.0,
                     join_within: float = 900.0) -> list[list[int]]:
    """Groups of source ids, each becoming one long video, in recording order. A match whose cut is
    shorter than `join_under` joins the next one if that started within `join_within` s of its end.
    A short match that is last in line waits (is left out) until `join_within` s after its end have passed."""

def match_parts(source_id: int, events: dict, lf: dict) -> list[tuple[int, float, float]]:
    """cut_list(events['hud'], kills + deaths + grapples, duration, lf pad/min_gap/min_keep) as (source_id, start, end)."""

def to_cut_time(source_id: int, t: float, parts: list[list]) -> float | None:
    """Where moment t of a recording lands in the long video (None if it was cut)."""

def chapters(parts: list[list], highlights: list[tuple[int, float, str]]) -> list[tuple[float, str]]:
    """YouTube chapters: (0, 'Start') first, then one per highlight (cut time, label), dropping any
    within 10 s of the previous; returns [] if fewer than 3 chapters remain."""

def fmt_ts(seconds: float) -> str:      # 0 -> '0:00', 754 -> '12:34', 3725 -> '1:02:05'
```

When a match has no recorded-at time (other file names), it never joins and never waits.

- [ ] **Step 1: Write the failing tests**

```python
from owae.longform import MatchInfo, chapters, fmt_ts, plan_long_videos, recorded_at, to_cut_time

T0 = recorded_at("x/Overwatch 2 2026.11.25 - 00.16.00.02.mp4")

def m(sid, hhmmss, dur, cut):
    return MatchInfo(sid, f"Overwatch 2 2026.11.25 - {hhmmss}.01.mp4", dur, cut)

def test_recorded_at():
    assert recorded_at("Overwatch 2 2026.11.25 - 00.27.39.03.mp4") - T0 == 11 * 60 + 39
    assert recorded_at("clip.mp4") is None

def test_one_per_match():
    assert plan_long_videos([m(1, "00.03.22", 500, 460), m(2, "00.16.00", 684, 618)], now=T0 + 9999) == [[1], [2]]

def test_short_match_joins_next_in_same_session():
    # 2.8 min match ends 00.30.29; next starts 00.35.01 (4.5 min later)
    assert plan_long_videos([m(3, "00.27.39", 169, 132), m(4, "00.35.01", 595, 564)], now=T0 + 9999) == [[3, 4]]

def test_short_match_far_from_next_stays_alone():
    assert plan_long_videos([m(3, "00.27.39", 169, 132), m(4, "01.08.12", 503, 438)], now=T0 + 9999) == [[3], [4]]

def test_short_last_match_waits_for_a_partner():
    assert plan_long_videos([m(3, "00.27.39", 169, 132)], now=recorded_at("Overwatch 2 2026.11.25 - 00.35.00.01.mp4")) == []
    assert plan_long_videos([m(3, "00.27.39", 169, 132)], now=T0 + 3600) == [[3]]

def test_to_cut_time_and_chapters():
    parts = [[1, 10.0, 20.0], [1, 30.0, 60.0], [2, 0.0, 40.0]]
    assert to_cut_time(1, 15.0, parts) == 5.0 and to_cut_time(1, 25.0, parts) is None
    assert to_cut_time(2, 5.0, parts) == 45.0
    ch = chapters(parts, [(1, 12.0, "2 KILLS"), (1, 35.0, "GRAPPLE KILL"), (1, 38.0, "x"), (2, 30.0, "3 KILLS")])
    assert ch == [(0.0, "Start"), (15.0, "GRAPPLE KILL"), (70.0, "3 KILLS")]

def test_fmt_ts():
    assert [fmt_ts(0), fmt_ts(754), fmt_ts(3725)] == ["0:00", "12:34", "1:02:05"]
```

(Chapter at 2.0 for "2 KILLS" is dropped because it is within 10 s of `Start`; "x" lands at 18.0, within 10 s of 15.0.)

- [ ] **Step 2: Run to see them fail** — Expected: `ModuleNotFoundError: owae.longform`.
- [ ] **Step 3: Implement** (pure; imports `cut_list` only).
- [ ] **Step 4: Run the suite** — Expected: all pass.

---

### Task 4: Pipeline makes long videos automatically

**Files:**
- Modify: `owae/pipeline.py` (new `queue_long_videos`, `make_long_video`, `_render_long`; hook after `process` and in `start`; `_make`/`_compile_all` finally blocks), `owae/titles.py` (`long_meta`), `config.yaml` (`folders.full_matches`, `long_form.join_under_min`, `join_within_min`, `long_titles`)
- Test: `tests/test_pipeline.py`, `tests/test_titles.py`

**Interfaces:**
- Consumes: `longform.plan_long_videos`, `match_parts`, `chapters`, `fmt_ts`; `render_compilation(..., mix_tracks=True)`; `DB.children`.
- Produces: `titles.long_meta(info: dict, cfg: dict, seed: int | None = None) -> dict` with `titles` (list, from `cfg["long_titles"]` or built-ins), `description`, `tags`. `info` keys: `hero` (main hero by HUD time, may be None), `kills`, `deaths`, `matches`, `date` ("26 Nov 2026"), `map` (None until Plan 3), `chapters` (list of (t, label)). Templates with an unknown placeholder are skipped. Built-ins (spec 9): `"How my {hero} took over the whole lobby | Overwatch"`, `"{kills} kills on {hero} | Overwatch 2"`, `"POV: You DESTROY a full lobby on {hero}... | Overwatch"`, `"{kills} kills on {hero} | {map} | Overwatch 2"`, `"Full match · {date} | Overwatch 2"` (always usable). Description: first line the chosen title's idea is not needed; it is `"Full match, {date}. {kills} kills."` then a blank line and the chapter lines `"{fmt_ts(t)} {label}"` when there are chapters, then `#overwatch2 #overwatch` plus `#{hashtag(hero)}` when known.
- Produces: `Pipeline.queue_long_videos() -> int` — finds analysed matches (`status == "done"`, `kind == "match"`, file exists) not used by any `kind == "long"` video and not in `self.long_failed`, plans groups with `plan_long_videos(now=time.time())`, and appends them to `self.long_queue` (no duplicates); starts the making thread if idle. Returns how many groups were added.
- Produces: `Pipeline.make_long_video(source_ids: list[int]) -> None` — queue one group now (the "Make long video" button); clears those ids from `long_failed`.
- Produces: `Pipeline._render_long(group: list[int], which: str) -> int | None` — parts = `match_parts` per source in order; renders `long_<first sid>_<stamp>.mp4` to `self.folder("full_matches")` with `mix_tracks=True` and `cancel=self.make_cancel`; thumbnail = frame of the long video at the cut time of the highest-score highlight (or 30 s); adds `kind="long"`, `status="library"`, `source_id=group[0]`, `sources=group`, `parts=[[sid, s, e], ...]`, `duration`, title/description/tags from `long_meta`, `privacy=cfg.youtube.privacy`, `audio_fixed=1`, `highlights=[]`; `making_now = {"label": "<n> match(es)", "stage": f"Making long video {which}"}`. On any exception: log, add the group's ids to `self.long_failed` (in memory) and set `events.long_error` on each source (so the card can show it), append to `make_errors`, return None.
- The making thread: `_make`, `_compile_all` and a new `_long_all` all end by calling `self._next_long()` in their `finally`, which starts `_long_all` if `long_queue` is non-empty and nothing else is making. `process()` calls `queue_long_videos()` after storing a match; `start()` calls it once after `requeue_old_matches()`.
- `self.making` holds the group's source ids while it renders (so Clips/Make Shorts conflicts behave as today).

- [ ] **Step 1: Write the failing tests** (rendering is faked: monkeypatch `owae.pipeline.render_compilation` to write `b"x"` and return the parts' total; `extract_frame` is already faked by the fixture)

```python
def add_match(pipe, name, duration=600.0, kills=(100.0, 103.0), hud=((5.0, 590.0),), status="done"):
    f = pipe.tmp / "clips" / f"Overwatch 2 {name}.mp4"
    f.write_bytes(b"v")
    sid = pipe.db.add_source(str(f), 1, 1)
    pipe.db.update_source(sid, status=status, events={
        "duration": duration, "fps": 60, "kills": list(kills), "deaths": [], "grapples": [], "is_widow": False,
        "kind": "match", "hud": [list(h) for h in hud], "heroes": [{"start": 5.0, "end": 590.0, "hero": "Ashe"}]})
    return sid

def test_long_video_made_for_each_match(pipe, monkeypatch):
    monkeypatch.setattr("owae.pipeline.render_compilation", lambda parts, out, cfg, cancel=None, mix_tracks=False:
                        out.write_bytes(b"x") or round(sum(e - s for _, s, e in parts), 2))
    a = add_match(pipe, "2026.11.25 - 00.03.22.01")
    b = add_match(pipe, "2026.11.25 - 01.03.22.01")
    assert pipe.queue_long_videos() == 2
    wait(pipe)
    longs = [v for v in pipe.db.list_videos() if v["kind"] == "long"]
    assert sorted(v["sources"] for v in longs) == [[a], [b]]
    v = longs[0]
    assert v["status"] == "library" and v["parts"][0][0] in (a, b) and v["title"]
    assert pipe.queue_long_videos() == 0                     # not made twice

def test_long_video_skips_matches_being_analysed(pipe):
    add_match(pipe, "2026.11.25 - 00.03.22.01", status="analyzing")
    assert pipe.queue_long_videos() == 0

def test_failed_long_render_is_not_retried_automatically(pipe, monkeypatch):
    def boom(*a, **k): raise RuntimeError("ffmpeg failed")
    monkeypatch.setattr("owae.pipeline.render_compilation", boom)
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    pipe.queue_long_videos(); wait(pipe)
    assert pipe.queue_long_videos() == 0
    assert "ffmpeg failed" in pipe.db.get_source(sid)["events"]["long_error"]
    pipe.make_long_video([sid])                              # the button still works
    wait(pipe)
```

Add `wait(pipe)` support for the long thread (join `pipe._make_thread` in a loop until `pipe.making` is empty and `pipe.long_queue` is empty, max 5 s).

```python
# tests/test_titles.py
def test_long_meta_skips_unknown_placeholders():
    info = {"hero": None, "kills": 12, "deaths": 3, "matches": 1, "date": "26 Nov 2026", "map": None,
            "chapters": [(0.0, "Start"), (95.0, "3 KILLS"), (300.0, "GRAPPLE KILL")]}
    meta = long_meta(info, {}, seed=1)
    assert meta["titles"] and all("{" not in t for t in meta["titles"])
    assert all("hero" not in t.lower() for t in meta["titles"])
    assert "0:00 Start\n1:35 3 KILLS\n5:00 GRAPPLE KILL" in meta["description"]
```

- [ ] **Step 2: Run to see them fail** — Expected: `AttributeError: 'Pipeline' object has no attribute 'queue_long_videos'`, ImportError `long_meta`.
- [ ] **Step 3: Implement.** `config.yaml`: `folders.full_matches: "E:/Husny/Youtube/Full matches"` (comment "long videos made from full matches"), `long_form.join_under_min: 5`, `long_form.join_within_min: 15`, and a commented `long_titles:` example list. The conftest `pipe` fixture builds `folders` from a fixed key list: add `"full_matches"` there.
- [ ] **Step 4: Run the suite** — Expected: all pass.

---

### Task 5: Match Shorts, review lock, upload rules, deleting a long video

**Files:**
- Modify: `owae/pipeline.py` (`make_match_shorts`, `_render_plan` gains `parent_id`/`mix`), `owae/web/app.py` (`MatchShorts` body, `/api/matches/{vid}/shorts`, `/review` lock, `approve` changes, `delete` clears children), `owae/youtube.py` (`friendly_error`)
- Test: `tests/test_pipeline.py`, `tests/test_library.py`, `tests/test_api.py`

**Interfaces:**
- Produces: `Pipeline.match_highlights(long_vid: int) -> list[dict]` — for each source of the long video, `find_highlights` on its events (current settings), each as `{"index", "source_id", "start", "end", "label", "kills", "hero"}`; `hero` = the `events.heroes` stretch containing `start` (None if none); `index` is the position in this combined list (recording order).
- Produces: `Pipeline.make_match_shorts(long_vid: int, indexes: list[int]) -> PlanResult` — picked highlights grouped into pseudo-clips per (source, hero) (`Clip(source_id, path, hero, [highlights])`), planned with `plan_shorts(clips, [], 0, short.max_seconds)`, rendered like `make_shorts` with `parent_id=long_vid` and `mix_tracks=True`. Highlights whose hero is unknown are skipped with reason "hero not recognised" (as Clips does). Raises `RuntimeError("already making something")` when busy.
- `_render_plan(p, parent_id: int | None = None, mix: bool = False)`.
- API: `POST /api/matches/{vid}/shorts` body `{"indexes": [int]}` → same response shape as `/api/clips/make`. 404 unless the video is `kind == "long"`.
- API `/api/videos/{vid}/review`: if `parent_id` is set and the parent isn't `status == "uploaded"` with `privacy == "public"` → 409 "Waiting for the full match to be public".
- API `approve`: allowed from `library` when `kind == "long"` (still `review`/`failed` for Shorts); for a Short with a parent that has a `youtube_id`, uploads with `description + "\n\nFull match: https://youtu.be/<parent youtube_id>"` (and stores that description); after upload, recycles only sources that are not matches (`not pipe.is_match(source events)`), and never for `kind == "long"`.
- API `delete` of a `kind == "long"` video calls `db.clear_parent(vid)` before deleting.
- Produces: `youtube.friendly_error(e: Exception) -> str` — "YouTube's daily upload limit is used up. Try again tomorrow." when the error text contains `quotaExceeded` or `uploadLimitExceeded`; otherwise `str(e)`. `approve` stores `friendly_error(e)[:2000]` as the error.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_pipeline.py
def test_match_shorts_one_hero_each_and_linked(pipe, monkeypatch):
    sid = add_match(pipe, "2026.11.25 - 00.03.22.01", kills=(100.0, 103.0, 300.0, 302.0))
    pipe.db.update_source(sid, events={**pipe.db.get_source(sid)["events"], "heroes": [
        {"start": 5.0, "end": 200.0, "hero": "Ashe"}, {"start": 200.0, "end": 590.0, "hero": "Kiriko"}]})
    long = pipe.db.add_video(path="l.mp4", kind="long", status="library", source_id=sid, sources=[sid],
                             parts=[[sid, 5.0, 590.0]])
    hls = pipe.match_highlights(long)
    assert [h["hero"] for h in hls] == ["Ashe", "Kiriko"]
    res = pipe.make_match_shorts(long, [0, 1]); wait(pipe)
    assert sorted(p.hero for p in res.shorts) == ["Ashe", "Kiriko"]
    kids = pipe.db.children(long)
    assert len(kids) == 2 and all(k["status"] == "library" and k["parent_id"] == long for k in kids)
```

```python
# tests/test_api.py
def test_match_short_review_locked_until_full_match_public(client, pipe):
    long = pipe.db.add_video(path="l.mp4", kind="long", status="library")
    short = pipe.db.add_video(path="s.mp4", kind="short", status="library", parent_id=long)
    r = client.post(f"/api/videos/{short}/review")
    assert r.status_code == 409 and "full match" in r.json()["detail"]
    pipe.db.update_video(long, status="uploaded", privacy="public", youtube_id="abc")
    assert client.post(f"/api/videos/{short}/review").status_code == 200

def test_deleting_long_video_unlinks_its_shorts(client, pipe):
    (pipe.tmp / "l.mp4").write_bytes(b"x")
    long = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="library")
    short = pipe.db.add_video(path="s.mp4", kind="short", status="library", parent_id=long)
    assert client.post(f"/api/videos/{long}/delete").status_code == 200
    assert pipe.db.get_video(short)["parent_id"] is None
```

```python
# tests/test_library.py  (reuse the module's existing upload test pattern: fake youtube.upload)
def test_uploading_match_short_keeps_the_match_recording(client, pipe, monkeypatch):
    # a match source (duration 600, kind match), a long video uploaded, a review Short with parent_id
    # -> after approve finishes: the match source still exists, the Short's description ends with
    #    "Full match: https://youtu.be/LONGID"

def test_quota_error_is_friendly():
    from owae.youtube import friendly_error
    assert "Try again tomorrow" in friendly_error(Exception('<HttpError 403 ... "reason": "quotaExceeded">'))
    assert friendly_error(Exception("boom")) == "boom"
```

Write the `test_uploading_match_short_keeps_the_match_recording` body with the same fakes `tests/test_library.py` already uses for its upload test (monkeypatch `youtube.upload` to return `"SHORTID"` and capture the description; set the parent's `youtube_id="LONGID"`; wait for the upload thread the way that test does).

- [ ] **Step 2: Run to see them fail** — Expected: AttributeError `match_highlights`, 200 instead of 409, `parent_id` still set, source recycled, ImportError `friendly_error`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the suite** — Expected: all pass.

---

### Task 6: `/api/matches` and the Matches page

**Files:**
- Modify: `owae/web/app.py` (`GET /api/matches`, `POST /api/matches/{sid}/long`, `POST /api/videos/{vid}/related-done`), `owae/web/index.html` (sidebar button, `openMatches`, `refreshMatches`, `matchCard`, Make Shorts dialog, routing, `setView`, `refreshStatus` count)
- Test: `tests/test_api.py`

**Interfaces:**
- Produces `GET /api/matches` → list, newest recording first, one item per long video plus one per analysed match with no long video:

```json
{"key": "v12" | "s63", "long": <public(video)> | null,
 "sources": [{"id", "name", "recorded_at", "duration", "kills", "deaths", "heroes": ["Ashe"], "status",
              "progress": <0..1 while analysing, else null>, "long_error": <str|null>, "exists": bool}],
 "cuts": [{"source_id", "start", "end"}],            // removed stretches (gaps between parts, plus head/tail)
 "highlights": [ ...match_highlights... ],
 "shorts": [<public(child)>...],
 "rendering": bool,                                  // its group is in long_queue or being made
 "all_done": bool}                                   // long uploaded or absent AND every child uploaded or deleted
```

  Analysing/queued matches appear as soon as their duration is known to be a match (from `events`), with `progress` from `pipe.current` when it is that file.
- `POST /api/matches/{sid}/long` → `pipe.make_long_video([sid])`, 409 when the source isn't an analysed match.
- `POST /api/videos/{vid}/related-done` → sets `related_done=1`.
- UI (follow the existing patterns: `setToolbar`, `segctl`, `sortDropdown`, `playerHtml`, `details.more`, `ask`, `toast`, `api`):
  - Sidebar: `<button id="matchesBtn" data-view="matches">` after `compBtn`; label "Matches" with the count of matches not uploaded; icon: reuse `I.film` or add `I.match` (a simple monitor glyph).
  - `setView("matches")` shows `<div id="matchesPage">`; `#herobar` toolbar: `segctl([All n | To upload n | Uploaded n])` (state stored as `store` "matchFilter"); `setHeadTools(sortDropdown("matches"))` when 2+ items (Latest default).
  - `matchCard(m)` per the spec section 10 sketch, without the Thumbnail row (Plan 3):
    - `playerHtml` of the long video (wide) with marks: kills and deaths at their cut times, `cut` marks at each part join; while `rendering` or analysing: a progress line instead ("Analysing 42%", "Making long video", "Waiting for the next match (joins short matches)").
    - Title input + Privacy select saved with the existing retitle/privacy endpoints (`/api/videos/{vid}/retitle`; add privacy to it if it isn't there).
    - Facts line: `26 Nov · 11:24 → 10:18 after cuts · 19 kills · Widowmaker, Ashe`.
    - `<details class="cutbox">` "Cuts (n)" listing each cut `0:41–1:12` with a reason (`death` if a death is within it, `start` for the head, `end` for the tail, else `no HUD`) and **Put back** / **Undo** toggles; **Re-render** appears when something is toggled (Task 7 endpoint).
    - "Shorts from this match (n)": small 9:16 tiles (thumbnail, length, badge) opening the Shorts viewer (`openShorts(id)`); **Make Shorts** opens a dialog listing `highlights` as ticked rows (`label · hero · 0:12`), confirm → `POST /api/matches/{vid}/shorts`, toast with counts and skipped reasons.
    - Footer: ⋯ (Open file location → existing endpoint if present, else omit; Delete long video; Delete original recording) and **Upload to YouTube** (opens the existing upload window for this video). Uploaded: YouTube link `youtu.be/<id>` and the PRIVACY badge instead of the button.
    - `long_error`: red line with the error and **Make long video**.
    - `all_done` and an original still exists: a quiet banner "All done. Delete the original recording (1.4 GB)?" with a button → same flow as ⋯ Delete original recording.
  - Delete original recording: `ask` (danger) naming the Shorts that can't be re-cut after, then `POST /api/videos/{vid}/delete-originals` (works for long videos; for a match without a long video, use the existing clip delete endpoint `POST /api/clips/{sid}/delete`).

- [ ] **Step 1: Write the failing tests**

```python
def test_matches_lists_long_and_pending(client, pipe):
    a = add_match(pipe, "2026.11.25 - 00.03.22.01")
    b = add_match(pipe, "2026.11.25 - 01.03.22.01")
    long = pipe.db.add_video(path="l.mp4", kind="long", status="library", source_id=a, sources=[a],
                             parts=[[a, 4.0, 591.0]], duration=587.0)
    out = client.get("/api/matches").json()
    assert [m["key"] for m in out] == [f"s{b}", f"v{long}"]          # newest recording first
    m = out[1]
    assert m["long"]["id"] == long and m["sources"][0]["kills"] == 2
    assert m["cuts"] == [{"source_id": a, "start": 0.0, "end": 4.0}, {"source_id": a, "start": 591.0, "end": 600.0}]
    assert m["all_done"] is False

def test_make_long_needs_an_analysed_match(client, pipe):
    clip = add_clip(pipe, "2023.01.01", "Mercy")
    assert client.post(f"/api/matches/{clip}/long").status_code == 409
```

(`add_match` moves to `tests/conftest.py` so both test files use it.)

- [ ] **Step 2: Run to see them fail** — Expected: 404 for `/api/matches`.
- [ ] **Step 3: Implement the API**, run the tests to green.
- [ ] **Step 4: Implement the UI.** Then check it in the browser: stop the exe, `preview_start` "ow-autoeditor" (run.py on 8765), open Matches, and confirm with JS/clicks: the 10 matches render; filter and sort work; a card's player plays; Cuts list opens; Make Shorts dialog lists highlights (cancel it). `preview_stop` after.
- [ ] **Step 5: Run the suite** — Expected: all pass.

---

### Task 7: Put back cuts and re-render a long video

**Files:**
- Modify: `owae/web/app.py` (`POST /api/videos/{vid}/long-parts`), `owae/pipeline.py` (`rerender_long`), `owae/web/index.html` (card's Re-render)
- Test: `tests/test_api.py`

**Interfaces:**
- `POST /api/videos/{vid}/long-parts` body `{"parts": [[source_id, start, end], ...]}`: 404 unless `kind == "long"`; 409 if uploading/uploaded or busy; 400 unless every source id is one of the video's `sources`, each `0 <= start < end <= duration` of that source, and parts are in the video's source order and non-overlapping within a source. On success: `state["busy"][vid] = "re-rendering"` (shows in the Re-rendering box) and `pipe.rerender_long(vid, parts)` in a thread.
- `Pipeline.rerender_long(vid: int, parts: list[list]) -> None`: renders to a temp file next to the old one with `render_compilation(..., mix_tracks=True)`, then replaces the file, updates `parts`, `duration`, the thumbnail, and rebuilds the description's chapter lines; on failure keeps the old file and stores `error`.
- UI: Put back toggles turn a cut into kept time (the card computes the new parts by merging the cut stretch into its neighbours), Re-render posts them, the card reloads its player when `busy` clears.

- [ ] **Step 1: Write the failing tests**

```python
def test_long_parts_validated(client, pipe):
    a = add_match(pipe, "2026.11.25 - 00.03.22.01")
    long = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="library", source_id=a,
                             sources=[a], parts=[[a, 4.0, 300.0], [a, 320.0, 591.0]], duration=567.0)
    bad = [[[a, 300.0, 200.0]], [[a, 0.0, 700.0]], [[999, 0.0, 10.0]], [[a, 0.0, 100.0], [a, 50.0, 200.0]]]
    for parts in bad:
        assert client.post(f"/api/videos/{long}/long-parts", json={"parts": parts}).status_code == 400

def test_long_parts_rerenders(client, pipe, monkeypatch):
    called = {}
    monkeypatch.setattr(pipe, "rerender_long", lambda vid, parts: called.setdefault("parts", parts))
    a = add_match(pipe, "2026.11.25 - 00.03.22.01")
    long = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="library", source_id=a,
                             sources=[a], parts=[[a, 4.0, 300.0], [a, 320.0, 591.0]], duration=567.0)
    assert client.post(f"/api/videos/{long}/long-parts", json={"parts": [[a, 4.0, 591.0]]}).status_code == 200
    time.sleep(0.2)
    assert called["parts"] == [[a, 4.0, 591.0]]
```

- [ ] **Step 2: Run to see them fail** — Expected: 404.
- [ ] **Step 3: Implement**; browser-check Put back → Re-render shows in the Re-rendering box (cancel by restoring the DB backup copy if a real re-render is started; prefer testing on a match whose long video you are willing to re-render — they are all new).
- [ ] **Step 4: Run the suite** — Expected: all pass.

---

### Task 8: Shorts, Uploaded, Failed and Settings changes

**Files:**
- Modify: `owae/web/index.html` (Shorts page filter, `shortMenu`, Uploaded list/filter/row, list tabs, Settings Long videos group), `owae/web/app.py` (`SettingsPatch`, `settings_view`, `put_settings`)
- Test: `tests/test_api.py`

**Interfaces:**
- Shorts page and Library counts: exclude `kind === "long"` everywhere `kind !== "compilation"` is used today (lines ~710, ~1906, ~2008 in `index.html`).
- `shortMenu(v)`: a Short with `parent_id` shows the badge "From a match" on its tile; "Add to review" is shown disabled with title "Waiting for the full match to be public" until the parent (found in `allVideos`) is uploaded and public.
- List view: the Failed tab hides `kind === "long"` (they show on their match card); Uploading shows them as today.
- Uploaded: a `segctl` `[All n | Videos n | Shorts n]` in `#herobar` (state `store` "upFilter"); long rows link to `https://youtu.be/<id>` (Open on YouTube / Copy link use it); a match Short row with `related_done == 0` and a parent with a `youtube_id` shows **Link full match** (copies `https://youtu.be/<parent id>`, opens `https://studio.youtube.com/video/<short id>/edit` with `window.open`, toasts "Link copied. Paste it into Related video, then Save"), plus a small **Done** button that posts `/related-done`; until then the sub line ends with " · Related video not set".
- Settings: a **Long videos** section with: `numField("min_minutes", "Count as a full match if longer than (min)")`, `join_under_min`, `join_within_min`, `pad_s` ("Padding around kept parts (s)"); the Full matches folder (same control as the Compilations folder); long title templates (same editor as the Short templates, stored in `long_titles`). API: `SettingsPatch` gains `long_form: dict | None` (keys `min_minutes` 1–30, `join_under_min` 0–30, `join_within_min` 0–120, `pad_s` 0–5, `min_gap_s` 0–10, `min_keep_s` 0–20; out of range → 400) and `long_titles: list[str] | None`; `put_settings` folder loop gains `("full_matches_folder", "full_matches")`.

- [ ] **Step 1: Write the failing tests**

```python
def test_long_form_settings(client):
    assert client.put("/api/settings", json={"long_form": {"min_minutes": 0.5}}).status_code == 400
    assert client.put("/api/settings", json={"long_form": {"min_minutes": 4, "pad_s": 1.5}}).status_code == 200
    s = client.get("/api/settings").json()
    assert s["long_form"]["min_minutes"] == 4 and s["long_form"]["pad_s"] == 1.5

def test_full_matches_folder_setting(client, tmp_path):
    d = tmp_path / "fm"
    assert client.put("/api/settings", json={"full_matches_folder": str(d)}).status_code == 200
    assert d.exists()
```

- [ ] **Step 2: Run to see them fail.**
- [ ] **Step 3: Implement the API, then the UI.** Browser-check: Shorts page hides long videos; Uploaded filter switches; Settings shows the Long videos group and saving a value round-trips.
- [ ] **Step 4: Run the suite** — Expected: all pass.

---

### Task 9: Real run and rebuild

- [ ] **Step 1:** Stop the exe. Back up `data/owae.db` to the scratchpad. Start from source (`.venv/Scripts/python run.py`), press Start: the 10 matches should queue long videos (the 25 Nov 00:27 match, 2.2 min after cuts, joins 00:35 if within 15 min of its end; 00:27 ends 00:30:28, 00:35 starts 00:35:01 → joins).
- [ ] **Step 2:** Watch one long video in the Matches page end to end at 4× in the browser preview: cuts land on deaths/killcams/hero select/end screens, audio has both game and voice, no pops at cuts. Record render time per match.
- [ ] **Step 3:** Make Shorts from one match (2 highlights), check they appear in Library → Shorts with "From a match", Add to review is disabled, and play with mixed audio.
- [ ] **Step 4:** Do **not** upload anything (uploads are the user's call).
- [ ] **Step 5:** `.venv/Scripts/python build_exe.py`, relaunch the exe, confirm Matches lists the long videos.
- [ ] **Step 6:** Run the suite — Expected: all pass.

## Results

(Filled in by Task 9: render time per match, kept lengths, anything tuned.)

Results (Task 9): 8 long videos from 10 matches (00:27 joined 00:35; 26 Nov 15:39 joined 15:53). Render ≈ 90–115 s per video (HEVC NVENC). Kept after cuts: 62 444 s, 63 588 s, 64+65 674 s, 66 326 s, 67 531 s, 68 426 s, 316+317 584 s, 319 396 s. Cut rules tuned on real frames: lead pad 0.3 s, death ends its part 2 s after when the HUD would end within 12 s, HUD blips under 1 s ignored.
