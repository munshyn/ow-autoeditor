# Phase 3: Full matches (pick, review, edit) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Full matches stop becoming long videos on their own. The user ticks up to 3 in Clips and presses Make matches. That makes one joined video (most kills first) with a multi-kill intro and a fade, starting where the "PREPARE TO …" timer box ends. It is reviewed in a new Full matches sidebar section with a multi-range cut editor, and listed in a YouTube-style Library → Matches grid.

**Architecture:**
- The Phase 2 long-video row (`kind="long"`) stays the one record of a made match. `sources` already holds the play order. Two columns are added: `intro` and `manual`.
- The pure logic goes in `owae/longform.py`: play order, start trim, intro choice and chapters.
- The analyzer gains one more template check, run only during the first 4 minutes.
- The renderer gains an optional intro with a fade through black in the same filter graph.
- The pipeline's long queue is fed only by Make matches.
- The UI (single `owae/web/index.html`) gets:
  - a match mode in Clips;
  - a Full matches tab group;
  - a grid version of Library → Matches;
  - the cut editor rebuilt on the Shorts timeline code.

**Tech Stack:** Python 3.10 (`.venv`), FastAPI, SQLite, OpenCV, ffmpeg (NVENC chain), single-file UI, pytest (`.venv/Scripts/python -m pytest -q`, 190 passing at start), PyInstaller (`build_exe.py`).

**Spec:** `docs/superpowers/specs/2026-11-27-full-matches-design.md` (approved 2026-11-27). It builds on `2026-11-25-long-form-design.md`.

**Not a git repo:** where a task would commit, run the whole suite instead and keep it green.

## Global Constraints

- No new dependencies. Windows, Python 3.10, the existing stack.
- Nothing from Phase 1 or 2 is removed except the automatic long videos and the time-based joining (spec "Non-goals").
- **No video may be made without the user pressing Make matches** (or Try again / Re-render on an existing one).
- Up to **3** matches per video. Play order is most kills first; ties go to the earlier recording (`recorded_at`, then path).
- **Intro:**
  - Uses the highlight with the most kills (≥ 2) across the video's matches. Ties go to the shortest first-to-last kill gap, then the earliest.
  - Span: 1 s before the first kill to 1 s after the last, capped at 10 s (when capped, it ends 1 s after the last kill).
  - Join: 0.5 s fade to black at the intro's end, then 0.5 s fade up into the first part. Audio fades with the picture.
- **Start trim:** the first run of timer-box sightings that starts within the first **240 s**. Sightings less than **3 s** apart count as one run. The match starts **0.5 s** after that run's last sighting. No box found: the Phase 2 rule applies.
- **Re-render keeps the user's parts exactly.** The start trim and the order apply only when Make matches builds the parts. The intro is chosen again from the kept parts on every render.
- **Statuses:** new long videos get status `review`. The existing long videos with `library` move to `review` (migration). Shorts statuses are unchanged.
- **Reused ids:** SQLite reuses ids, so anything cached per video keys on `created`/rev, as in Phase 2.
- **Byte-identical Shorts:** the Shorts render graph (mixing off, no intro) stays byte-identical to today.

## Rulings made while planning (spec conflicts)

- **The play order lives in `sources`, not a new `order` column.**
  - Why: `sources` is already an ordered list that `long-parts` validation and `rerender_long` read.
  - Cost if wrong: none for users. An `order` column could be added later.
- **The first chapter stays "Start" at 0:00, with every other chapter shifted by the intro length.** There is no separate "Best moment" chapter.
  - Why: YouTube rejects all chapters when one is shorter than 10 s, and the intro is ≤ 10 s.
  - Cost if wrong: the intro has no chapter name of its own.
- **Library → Matches shows "Making" and "Waiting", with no percentage.**
  - Why: `render_compilation` reports no progress. Adding ffmpeg `-progress` parsing would be extra scope.
  - Cost if wrong: the user can't see how far along a render is.
- **A failed render remembers its group.** `long_error` is stored with `long_group` (the ordered ids) on each source, so **Try again** re-queues the same group in the same order.

## Review Focus

1. A match ticked again after it was already used: Make matches must still make a new video (Phase 2's `make_long_video` skips sources that already have one; that check must go). Test in Task 4.
2. A 2nd-round "PREPARE" box inside 4 minutes (Control/Clash) must not move the start past the first round. Test in Task 1 (`setup_end` with two runs).
3. An intro whose kills were all cut away by the user: the next best highlight inside the kept parts is used, or no intro. Test in Task 2.
4. Long-parts validation with play order (match 2 recorded before match 1): parts listed in `sources` order must pass. Test in Task 5.
5. Re-rendering an old Phase 2 video (no `intro`, no `setup_end`): it works, and its parts are not re-trimmed. Test in Task 4.

---

### Task 1: Spot the "PREPARE TO …" timer box

**Files:**
- Modify: `owae/analyzer.py` (constants next to `RESPAWN_AREA`, `Analysis`, `analyze`)
- Modify: `owae/pipeline.py` (`process`, `requeue_old_matches`)
- Modify: `config.yaml` (add `setup_template`)
- Create: `assets/setup_2026.png` (template), `tests/fixtures/setup_2026.jpg` (a frame with the box), `tests/fixtures/setup_defend_2026.jpg` if a defend frame exists in the recordings
- Test: `tests/test_analyzer.py`, `tests/test_pipeline.py`

**Interfaces:**
- Produces:
  - `analyzer.SETUP_AREA: tuple[int, int, int, int]` (y0, y1, x0, x1 at 1920×1080)
  - `analyzer.SETUP_MATCH: float`
  - `analyzer.load_setup_template(path) -> np.ndarray` (grayscale)
  - `analyzer.setup_box(frame_bgr, tpl) -> bool`
  - `analyzer.setup_end(seen: list[float], limit: float = 240.0, gap: float = 3.0, pad: float = 0.5) -> float | None`
  - `Analysis.setup_seen: list[float]`, saved in `to_dict`
  - `events["setup_end"]: float | None`, set on full matches only

- [ ] **Step 1: Make the template from a real frame.**
  1. Use `av` or `cv2` to read the first 90 s of one of the 3 remaining recordings in `E:\Husny\Captures\Videos\Overwatch` (sources still in the DB with `exists`). Save the top half of a frame every 2 s to the scratchpad and look at them.
  2. Find a frame showing the dark panel ("PREPARE TO ATTACK" / "DEFEND" + orange countdown).
  3. Save that frame as `tests/fixtures/setup_2026.jpg` (1920×1080 JPEG).
  4. Crop **only the words "PREPARE TO"** (shared by both sides) as grayscale to `assets/setup_2026.png`.
  5. Set `SETUP_AREA` to the panel's bounding box plus about 40 px margin.
  6. Check whether the box also appears for the defend side in these recordings. If it does, save `setup_defend_2026.jpg`.

- [ ] **Step 2: Write the failing tests** in `tests/test_analyzer.py`:

```python
def test_setup_box_seen_on_setup_frame():
    tpl = load_setup_template(ROOT / "assets/setup_2026.png")
    assert setup_box(cv2.imread(str(FIX / "setup_2026.jpg")), tpl)

def test_setup_box_not_seen_in_play_or_respawn():
    tpl = load_setup_template(ROOT / "assets/setup_2026.png")
    for f in ("feed2026_99.jpg", "feed2026_200.jpg", "respawn_2026.jpg", "killcam_2026.jpg", "hud_off_death.jpg"):
        assert not setup_box(cv2.imread(str(FIX / f)), tpl), f

def test_setup_end_first_run_only():
    assert setup_end([10.0, 11.0, 12.5, 14.0]) == 14.5
    assert setup_end([10.0, 12.0, 150.0, 152.0]) == 12.5          # a 2nd-round box later never moves it
    assert setup_end([]) is None and setup_end([250.0, 251.0]) is None
    assert setup_end([200.0, 202.0, 204.0, 260.0]) == 204.5       # run starts inside 240 s, runs on
```

Add the defend frame to the first test when it exists. Run: `.venv/Scripts/python -m pytest tests/test_analyzer.py -q -k setup`. Expected: FAIL (ImportError).

- [ ] **Step 3: Implement.**
  - `setup_box`: `cv2.matchTemplate` (TM_CCOEFF_NORMED) of the grayscale `SETUP_AREA` crop against `tpl`, at or above `SETUP_MATCH`. Then confirm orange digits: `_orange_mask` covers more than 2% of the strip right of the match location (the countdown). Set `SETUP_MATCH` from the measured scores, with the box frame clearly above it and every negative fixture clearly below (write both scores in a comment, like `RESPAWN_MATCH`).
  - `setup_end`: group the sorted times into runs (gap < `gap`). Take the first run whose first time is ≤ `limit` and return its last time + `pad`, rounded to 2 places.
  - In `analyze`:
    - add a keyword `setup_tpl_path: str | Path | None = None`;
    - at the HUD cadence (`(n - 1) % hud_every == 0`), while `t <= 240`, append `t` to `setup_seen` when `setup_box` is true;
    - pass `setup_seen` into `Analysis`.

- [ ] **Step 4: Pipeline.**
  - `process` passes `setup_tpl_path=cfg.path(cfg["setup_template"]) if cfg.get("setup_template") else None`.
  - For full matches, set `events["setup_end"] = setup_end(a.setup_seen)`.
  - `requeue_old_matches` also requeues a match whose events lack the `"setup_end"` key.
  - `config.yaml`: `setup_template: "assets/setup_2026.png"   # "PREPARE TO …" timer box: match setup, cut from the start`.

  Test in `tests/test_pipeline.py`: `test_requeue_old_matches_when_setup_end_missing`. A done match with `chat` but no `setup_end` is requeued once; with `setup_end: None` present, it is not.

- [ ] **Step 5: Run.** `.venv/Scripts/python -m pytest -q`. Expected: all pass.

---

### Task 2: Order, start trim, intro and chapters (pure logic)

**Files:**
- Modify: `owae/longform.py`
- Test: `tests/test_longform.py`

**Interfaces:**
- Consumes: `events["setup_end"]` (Task 1), `Highlight` (`owae/highlights.py`: start, end, kills, label, score).
- Produces:
  - `match_order(sources: list[dict]) -> list[int]`: sources are DB rows. Sorted by `len(events.kills)` descending, then `recorded_at(path)` (None last), then lower-cased path.
  - `match_parts(source_id, events, lf)`: unchanged signature. When `events.get("setup_end")` is a number, kept parts are clipped to start at or after it (parts ending at or before it are dropped).
  - `pick_intro(hls: list[tuple[int, Highlight]], kills: dict[int, list[float]], parts: list) -> dict | None`: returns `{"source_id", "start", "end"}` or None.
  - `intro_len(intro: dict | None) -> float`: 0.0 when None.
  - `to_cut_time(source_id, t, parts, offset: float = 0.0)`: the result plus `offset`.
  - `chapters(parts, highlights, offset: float = 0.0)`: chapter times shifted by `offset`. The first chapter stays `(0.0, "Start")`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_match_order_most_kills_then_earliest():
    rows = [src(1, "2026.11.25 - 00.46.00.01", kills=5), src(2, "2026.11.25 - 00.16.00.01", kills=9),
            src(3, "2026.11.25 - 00.10.00.01", kills=5)]
    assert match_order(rows) == [2, 3, 1]

def test_match_parts_start_after_setup():
    ev = {"duration": 600, "hud": [[5.0, 590.0]], "kills": [100.0], "deaths": [], "grapples": [], "setup_end": 42.5}
    parts = match_parts(7, ev, {})
    assert parts[0][1] == 42.5 and all(a >= 42.5 for _, a, _ in parts)
    assert match_parts(7, {**ev, "setup_end": None}, {})[0][1] < 42.5        # no box: Phase 2 rule

def test_pick_intro_most_kills_inside_kept_parts():
    hls = [(1, hl(100, 112, 3)), (2, hl(50, 60, 4)), (2, hl(300, 305, 2))]
    kills = {1: [101.0, 104.0, 110.0], 2: [51.0, 53.0, 55.0, 58.0, 301.0, 303.0]}
    parts = [[2, 0.0, 400.0], [1, 0.0, 200.0]]
    assert pick_intro(hls, kills, parts) == {"source_id": 2, "start": 50.0, "end": 59.0}

def test_pick_intro_capped_at_10s_and_needs_two_kills():
    hls = [(1, hl(10, 40, 3))]
    assert pick_intro(hls, {1: [11.0, 20.0, 35.0]}, [[1, 0.0, 60.0]]) == {"source_id": 1, "start": 26.0, "end": 36.0}
    assert pick_intro([(1, hl(10, 20, 1))], {1: [12.0]}, [[1, 0.0, 60.0]]) is None

def test_pick_intro_ignores_kills_cut_away():
    hls = [(1, hl(50, 60, 4)), (1, hl(300, 305, 2))]
    kills = {1: [51.0, 53.0, 55.0, 58.0, 301.0, 303.0]}
    assert pick_intro(hls, kills, [[1, 200.0, 400.0]]) == {"source_id": 1, "start": 300.0, "end": 304.0}
    assert pick_intro(hls, kills, [[1, 100.0, 200.0]]) is None

def test_chapters_shift_by_intro():
    parts = [[1, 0.0, 300.0]]
    ch = chapters(parts, [(1, 100.0, "3 kills"), (1, 200.0, "2 kills")], offset=8.0)
    assert ch == [(0.0, "Start"), (108.0, "3 kills"), (208.0, "2 kills")]
```

Write the `src`/`hl` helpers in the test file. A highlight's kills are counted from `kills[source_id]` within `[h.start, h.end]` that also fall inside a kept part; ties use the shortest first-to-last gap, then the earliest. Run `-k "order or setup or intro or chapters"`. Expected: FAIL.

- [ ] **Step 2: Implement** the interfaces above. `plan_long_videos` stays, unused at runtime.
- [ ] **Step 3: Run.** `.venv/Scripts/python -m pytest -q`. Expected: all pass.

---

### Task 3: Intro and fade in the render

**Files:**
- Modify: `owae/renderer.py` (`compilation_graph`, `render_compilation`)
- Test: `tests/test_renderer.py`

**Interfaces:**
- Produces:
  - `compilation_graph(parts, cfg, tracks, fade_after_first: bool = False) -> str`
  - `render_compilation(parts, out, cfg, cancel=None, mix_tracks=False, intro: tuple[str | Path, float, float] | None = None) -> float`
  - With an intro, the intro is input 0 and the returned duration includes it.

- [ ] **Step 1: Write the failing tests:**

```python
def test_graph_unchanged_without_fade():
    parts = [("a.mp4", 0.0, 5.0), ("b.mp4", 10.0, 20.0)]
    assert compilation_graph(parts, CFG, [1, 1]) == compilation_graph(parts, CFG, [1, 1], fade_after_first=False)
    assert "fade=t=out" not in compilation_graph(parts, CFG, [1, 1])

def test_graph_fades_intro_into_first_part():
    g = compilation_graph([("a.mp4", 50.0, 59.0), ("b.mp4", 42.5, 300.0)], CFG, [2, 2], fade_after_first=True)
    v0, v1 = g.split(";\n")[0], g.split(";\n")[2]
    assert "fade=t=out:st=8.50:d=0.5" in v0 and "fade=t=in:st=0:d=0.5" in v1
    assert "afade=t=out:st=8.50:d=0.5" in g.split(";\n")[1] and "afade=t=in:d=0.5" in g.split(";\n")[3]

def test_render_compilation_with_intro_puts_it_first(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(renderer, "_encode", lambda inputs, graph, out, cfg, cancel: seen.update(inputs=inputs, graph=graph))
    d = render_compilation([("m.mp4", 42.5, 100.0)], tmp_path / "o.mp4", CFG, intro=("m.mp4", 50.0, 59.0))
    assert d == 66.5 and seen["inputs"][:4] == ["-ss", "50.00", "-t", "9.00"] and "fade=t=out" in seen["graph"]
```

Also keep the existing test that pins the Shorts graph. Use `CFG` as the existing tests do (an existing test cfg with `loudness_lufs`). Run `tests/test_renderer.py -q`. Expected: FAIL.

- [ ] **Step 2: Implement.**
  - Fade on: chunk 0's video gets `,fade=t=out:st={n0-0.5:.2f}:d=0.5` before `[v0]`, and its audio's closing `afade=t=out…` becomes `afade=t=out:st={n0-0.5:.2f}:d=0.5`. Chunk 1's video gets `,fade=t=in:st=0:d=0.5`, and its audio's opening `afade=t=in:d=0.08` becomes `afade=t=in:d=0.5`.
  - Fade off: the strings are byte-identical to today.
  - `render_compilation` prepends the intro to `parts` (and its track count) and passes `fade_after_first=intro is not None`.
- [ ] **Step 3: Run.** The whole suite. Expected: all pass.

---

### Task 4: Pipeline: Make matches only, intro, review status

**Files:**
- Modify: `owae/db.py` (MIGRATIONS, JSON_FIELDS)
- Modify: `owae/pipeline.py` (`__init__`, `start_processing`, worker loop around line 151, `process`, `make_long_video` → `make_matches`, `dismiss_long`, `_render_long`, `rerender_long`)
- Test: `tests/test_pipeline.py`, `tests/test_db.py`, `tests/conftest.py` (`long_video` fixture status → `review`)

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces:
  - DB columns `videos.intro TEXT` (JSON) and `videos.manual INTEGER DEFAULT 0`. A migration `UPDATE videos SET status='review' WHERE kind='long' AND status='library'` runs once (as a MIGRATIONS entry).
  - `Pipeline.make_matches(source_ids: list[int]) -> list[int]` returns the play order. It raises `ValueError` for 0 or more than 3 ids, or for any id that isn't an analysed match whose file exists.
  - `Pipeline.long_waiting() -> list[dict]`: `[{"sources": [...], "state": "making" | "waiting"}]` from `making` and `long_queue`.
  - On failure, each source's events get `long_error` and `long_group` (ordered ids).
  - `Pipeline.retry_long(source_ids)` is `make_matches` after clearing `long_error`/`long_group`.

- [ ] **Step 1: Write the failing tests** (replace the Phase 2 auto tests). Delete `test_long_video_made_for_each_match`, `test_long_video_skips_matches_being_analysed`, `test_failed_long_render_is_not_retried_automatically`, `test_deleted_long_video_is_not_made_again` and `test_make_long_video_refuses_a_match_that_has_one`. Add:

```python
def test_analysis_never_makes_a_long_video(pipe, monkeypatch):
    called = []
    monkeypatch.setattr(pipe, "_next_long", lambda: called.append(1))
    add_match(pipe, "2026.11.25 - 00.10.00.01")
    pipe.start_processing(); pipe.stop_processing()
    assert not called and pipe.long_queue == []

def test_make_matches_orders_by_kills_and_marks_review(pipe, fake_compilation):
    a = add_match(pipe, "2026.11.25 - 00.10.00.01", kills=(100.0, 103.0))
    b = add_match(pipe, "2026.11.25 - 00.30.00.01", kills=(100.0, 103.0, 106.0, 300.0))
    assert pipe.make_matches([a, b]) == [b, a]
    wait_making(pipe)
    v = [x for x in pipe.db.list_videos() if x["kind"] == "long"][0]
    assert v["sources"] == [b, a] and v["status"] == "review" and v["manual"] == 1
    assert v["parts"][0][0] == b and v["intro"]["source_id"] == b

def test_make_matches_limits_and_validation(pipe):
    ids = [add_match(pipe, f"2026.11.25 - 00.{m}0.00.01") for m in range(1, 5)]
    for bad in ([], ids):
        with pytest.raises(ValueError):
            pipe.make_matches(bad)

def test_match_used_before_can_be_made_again(pipe, fake_compilation):
    vid = long_video(pipe)
    sid = pipe.db.get_video(vid)["source_id"]
    pipe.make_matches([sid]); wait_making(pipe)
    assert len([x for x in pipe.db.list_videos() if x["kind"] == "long"]) == 2

def test_failed_render_remembers_group_and_retries(pipe, monkeypatch):
    ...  # render raises once: both sources get long_error + long_group == [b, a]; retry_long([b, a]) queues [b, a]

def test_rerender_old_video_keeps_parts_and_picks_intro(pipe, fake_compilation):
    vid = long_video(pipe)                       # Phase 2 style: no intro, no setup_end
    pipe.rerender_long(vid, [[pipe.db.get_video(vid)["source_id"], 4.0, 591.0]])
    v = pipe.db.get_video(vid)
    assert v["parts"] == [[v["source_id"], 4.0, 591.0]] and v["intro"] is not None   # kills at 100/103
```

`fake_compilation` and `wait_making` are new helpers in `conftest.py`:
- `fake_compilation` monkeypatches `pipeline.render_compilation` to write a stub file, record its args (including `intro`) and return `sum(parts) + intro length`, as a tuple-returning fake (see the Phase 2 lesson). It also stubs `extract_frame`.
- `wait_making` joins `pipe._make_thread` with a timeout.

Write the failing-render test body in full: monkeypatch the render to raise `RuntimeError("boom")`, call `make_matches`, wait, then assert the events. Then assert `pipe.retry_long([b, a])` puts `[b, a]` into `long_queue` (with `_next_long` stubbed). Run `tests/test_pipeline.py -q`. Expected: FAIL.

- [ ] **Step 2: Implement.**
  - **Remove automatic making.** Remove the `queue_long_videos()` calls at `start_processing`, the 60 s timer in the worker loop and the end of `process`. Delete `queue_long_videos`, `_long_checked` and the `long_paused` uses tied to it. Keep `long_paused` only if Stop making still needs it.
  - **`make_matches`:**
    1. Validate the ids.
    2. Skip none for "already has a video". Refuse only ids that are currently in `making` or `long_queue`, raising `ValueError("already being made")`.
    3. Order them with `match_order`.
    4. Clear `long_error`/`long_group`.
    5. Append the group to `long_queue` and call `_next_long()`.
  - **`dismiss_long`:** remove it and its `long_skip` use (nothing automatic is left to suppress). Update the delete endpoint call in Task 5.
  - **`_render_long(group)`:**
    1. Parts come from `match_parts` per source in group order (already the case).
    2. `intro = pick_intro(hls, {sid: kills}, parts)`.
    3. Call `render_compilation(..., intro=(path_of(intro), start, end) if intro else None)`.
    4. Thumbnail time and chapters use `offset=intro_len(intro)`.
    5. `add_video(..., status="review", manual=1, intro=intro)`.
    6. On failure, write `long_error` and `long_group=group`.
  - **`rerender_long`:**
    1. Compute `intro` from the given parts the same way and pass it to `render_compilation`.
    2. Rebuild chapters with the offset.
    3. Store `intro`.
    4. Never change the parts it was given.
  - **`db.py`:** add `intro` to `JSON_FIELDS`. `long_video` in conftest uses `status="review"`.
  - **Test in `test_db.py`:** `test_long_library_becomes_review_on_migrate`. Insert a long video with `library` through raw SQL into a DB created without the last migrations, re-open it, and the status is `review`. Follow how existing migration tests set this up. If there are none, open `DB(path)` twice and write the row between the opens with an `UPDATE` of status back to `library` plus a reset of the migrations marker. Copy the approach already used for the existing MIGRATIONS (read `db.py` first).
- [ ] **Step 3: Run.** The whole suite. Fix any test that still expects `library` for long videos or calls a removed function. Each one goes in the ledger as a ruling, saying which spec line made the change. Expected: all pass.

---

### Task 5: API for Clips matches, Make matches, Full matches and the grid

**Files:**
- Modify: `owae/web/app.py`
- Test: `tests/test_api.py`, `tests/test_library.py`

**Interfaces:**
- Consumes: Task 4.
- Produces:
  - `GET /api/clips?kind=match` → full-match rows: `{id, name, map, recorded_at, duration, kills, heroes, status, progress, exists, edited_by: <latest long video id using it or null>, making: bool}`, newest first. Without `kind`, the output is unchanged (instant replays only).
  - `POST /api/matches/make {"sources": [ids]}` → `{"order": [...]}`. Returns 400 for 0 or more than 3 ids ("Up to 3 matches per video") and 409 for not-analysed, missing or already being made.
  - `POST /api/matches/retry {"sources": [ids]}` → same shape (Try again).
  - `GET /api/matches` → `{"videos": [<today's per-long-video item, plus "intro": v.intro, "intro_len": float>], "waiting": pipe.long_waiting() with source names, "failed": [{"sources": group, "names": [...], "error": str}]}`. `failed` holds one entry per distinct `long_group` whose sources have `long_error`.
  - `public(v)` adds `intro_len`.
  - Remove `POST /api/matches/{sid}/long` (and its test).
  - `/api/videos/{vid}/delete` no longer calls `dismiss_long`.
  - `long-parts` validation is unchanged (it already orders by `sources`).

- [ ] **Step 1: Write the failing tests:**

```python
def test_clips_match_mode_lists_full_matches(client, pipe):
    a = add_match(pipe, "2026.11.25 - 00.10.00.01", kills=(1.0, 2.0, 3.0))
    rows = client.get("/api/clips?kind=match").json()
    assert [(r["id"], r["kills"], r["heroes"]) for r in rows] == [(a, 3, ["Ashe"])]
    assert all(r["id"] != a for r in client.get("/api/clips").json())

def test_make_matches_endpoint_limits(client, pipe, monkeypatch):
    ids = [add_match(pipe, f"2026.11.25 - 00.{m}0.00.01") for m in range(1, 5)]
    monkeypatch.setattr(pipe, "_next_long", lambda: None)
    assert client.post("/api/matches/make", json={"sources": ids}).status_code == 400
    assert client.post("/api/matches/make", json={"sources": []}).status_code == 400
    assert client.post("/api/matches/make", json={"sources": ids[:2]}).json()["order"] == ids[:2]
    assert client.post("/api/matches/make", json={"sources": ids[:1]}).status_code == 409   # already queued

def test_matches_lists_videos_waiting_and_failed(client, pipe, monkeypatch):
    ...  # one long video, one queued group, one source pair with long_error+long_group -> each in its list

def test_long_parts_accepts_play_order(client, pipe, monkeypatch):
    a = add_match(pipe, "2026.11.25 - 00.10.00.01"); b = add_match(pipe, "2026.11.25 - 00.30.00.01")
    vid = pipe.db.add_video(path=str(pipe.tmp / "l.mp4"), kind="long", status="review", source_id=b, sources=[b, a],
                            parts=[[b, 5.0, 590.0], [a, 5.0, 590.0]], duration=1170.0, title="t")
    monkeypatch.setattr(pipe, "rerender_long", lambda vid, parts: None)
    r = client.post(f"/api/videos/{vid}/long-parts", json={"parts": [[b, 50.0, 100.0], [b, 200.0, 300.0], [a, 10.0, 20.0]]})
    assert r.status_code == 200
```

Write the third test body in full along the lines of the comment. Update `test_matches_lists_long_and_pending` to the new shape (sources with no video are no longer listed). Update `test_long_video_uploads_from_library_and_keeps_recording` to start from `review`. Run `tests/test_api.py tests/test_library.py -q`. Expected: FAIL.

- [ ] **Step 2: Implement** the interfaces. Approve already accepts `review` for long videos, so keep the `library` branch for safety.
- [ ] **Step 3: Run.** The whole suite. Expected: all pass.

---

### Task 6: UI: Clips match mode and Make matches

**Files:**
- Modify: `owae/web/index.html` (`refreshClips`, `clipCard`, `updateClipBar`, click handlers)

**Interfaces:**
- Consumes: `GET /api/clips?kind=match`, `POST /api/matches/make`.
- Produces: `clipKind` ("replay" | "match", stored as `clipKind` via `store`), `matchPicked: Set<number>`, `matchOrder(rows, picked) -> number[]` (same rule as `longform.match_order`: kills descending, then `recorded_at`, then name).

- [ ] **Step 1: Build it.**
  - **Toolbar:** a first segment control "Instant replays | Full matches".
  - **Replay mode:** works exactly as today.
  - **Match mode:**
    - Fetch `?kind=match` and render a `matchClipCard(r)`: thumbnail (`/media/clipthumb/{id}`), length, title = map or file name, sub-line `"25 Nov 00:16 · 23 kills · Widowmaker, Ashe"`, the analysis state while waiting, and badges "Edited" (`edited_by`) / "Making".
    - Checkbox only when `status === "done" && exists && !making`.
    - A 4th tick shows toast "Up to 3 matches per video" and stays unticked.
    - Ticked cards show `"1st · most kills"`, `"2nd"`, `"3rd"` from `matchOrder`.
  - **Bottom bar:** "N of 3 ticked" plus **Make matches** (primary). It posts, clears the ticks, shows toast "Making 1 video from N matches", and refreshes.
  - **Hidden in match mode:** the hero / highlights / edited filters (my call: the spec doesn't ask for them, and matches have several heroes).
- [ ] **Step 2: Verify in the app.** Start the dev server (`.claude/launch.json` entry used in Phase 2) and open Clips → Full matches. Check that:
  - the 3 matches show their kills and heroes;
  - ticking shows the order labels;
  - a 4th tick is refused (only 3 matches exist, so check the limit code path with a console call to the tick handler, or skip it and say so);
  - Make matches queues and the Making badge appears.

  Read console errors. The full suite stays green.

---

### Task 7: UI: Full matches section and Library → Matches grid

**Files:**
- Modify: `owae/web/index.html` (sidebar markup, `TABS` use, `renderNav`, list refresh, `refreshMatches`, `matchCard`)

**Interfaces:**
- Consumes: `GET /api/matches` (Task 5 shape), the existing per-video endpoints.
- Produces:
  - view `"fm"` with `fmTab` ∈ `review | uploading | uploaded | failed` (stored);
  - `#fmTabs` nav built from `TABS`;
  - `fmCard(item)` (today's `matchCard`, minus the no-video branches, plus the "Opens with" line);
  - `matchGrid(items)` for Library → Matches;
  - `openFullMatch(vid)` (switches to `fm`, picks the tab from the status, scrolls to and briefly highlights the card).

- [ ] **Step 1: Sidebar.** Add a group under Shorts:

  ```html
  <div><div class="navlabel">Full matches</div><nav id="fmTabs"></nav></div>
  ```

  Counts come from `/api/matches` `videos` by status. Failed counts the failed long videos plus the `failed` render groups. The Shorts tabs and their counts exclude `kind === "long"` everywhere. Remove `UP_FILTERS` and its toolbar (Uploaded shows Shorts only).
- [ ] **Step 2: Full matches pages.**
  - **To review:** `fmCard` for each `review` video, with player, title, privacy, the "Opens with" line, Cuts (Task 8), thumbnails, Shorts row, Undo / Re-render / Upload, and a ⋯ menu (Delete video, Delete original recording).
    - "Opens with" text: `Opens with: ${intro kills} kills in ${gap}s · ${map or "match " + n} ${fmt(start)}, then fades to the start`, or `No intro: no multi-kill in these matches`. The kills and gap are computed client-side from `sources[].kills_at`.
    - Player marks shift by `intro_len` (`matchMarks` and `cutT` get an `off` argument), with a blue "Intro" mark at 0.
  - **Uploading / Uploaded:** the same card read-only, including Uploaded's link, privacy and the Shorts Link-full-match flow.
  - **Failed:** failed uploads (Retry upload), plus `failed` render groups as small cards (names, error, **Try again** → `POST /api/matches/retry`).
  - Empty states: "Nothing to review. Tick matches in Clips → Full matches and press Make matches" / "Nothing here".
- [ ] **Step 3: Library → Matches grid.** `matchGrid` shows `waiting` first, then `videos` newest first, in a 3-column (responsive) grid.
  - Each tile: thumbnail (`/media/thumb/{id}?…&v=thumb_v`), length, title, `"N matches · 25 Nov"`, and a badge: Making / Waiting / In review / Uploading / Public / Unlisted / Private / Failed.
  - Filter bar: All / In review / Uploaded (stored).
  - Clicking a video tile calls `openFullMatch(id)`. Waiting tiles are not clickable.
  - Remove today's Matches cards and the `s…` (no video) items.
- [ ] **Step 4: Verify in the app.** Check that:
  - long videos 81/83/84 show in Library → Matches as "In review" and in Full matches → To review;
  - the Shorts → To review count no longer includes them;
  - clicking a tile lands on its card;
  - the Failed tab shows a forced failure. Set `long_error` + `long_group` on a source in a DB copy, or skip this check and say so.

  No console errors. The full suite stays green.

---

### Task 8: UI: multi-range cut editor

**Files:**
- Modify: `owae/web/index.html` (replace `cutsBox`, reuse `pct`/`fmtT`/`.tl-*` CSS from `cutsHtml`)

**Interfaces:**
- Consumes: `m.long.parts` (play order), `m.sources[].kills_at/deaths_at/duration`, `m.long.intro`, `POST /api/videos/{vid}/long-parts`.
- Produces:
  - `fmCuts(m)` renders the editor;
  - `fmEdit[key]`: working parts per video, `{sid: [[a, b], ...]}`;
  - `fmPartsOut(m) -> [[sid, a, b], ...]`: the body for long-parts, in `sources` order, each source's ranges sorted.

- [ ] **Step 1: Build it.**
  - **Tracks:** one track per source in `sources` order. Header: map or file name, plus `"14:02 → 10:31 kept"` (live).
  - **Ranges:** each kept range is an orange `.tl-clip` with `cut-h l/r` handles (the same pointer and keyboard code as the Shorts editor, generalised to an index within the track).
    - Clamped between its neighbours and inside `[0, duration]`, minimum 1 s.
    - The middle drags to move, the edges trim.
    - × removes a range. A track may end up empty, but the whole video needs at least one range: Re-render is disabled with a hint when there are none.
    - Double-click on an empty spot adds a 10 s range centred there, clamped to the gap. Gaps under 1 s are ignored.
  - **Track marks:** kill ticks (white) and death ticks (red). The intro is a blue band at `[intro.start, intro.end]` on its source's track.
  - **Removed list:** under each track, today's removed-stretch list with reasons and **Put back**. Put back adds that stretch as a range (merged with touching ones).
  - **Undo / Re-render:**
    - Undo changes and Re-render show only when `fmPartsOut(m)` differs from `m.long.parts` (compared after rounding to 0.1 s).
    - Re-render posts long-parts, shows toast "Re-rendering. The player reloads when it's done", and clears `fmEdit[key]`.
    - Locked (no handles, no ×, no double-click) under the same conditions as today's `cutsBox`.
- [ ] **Step 2: Verify in the app** on video 84 (or whichever is in review). Check that:
  - dragging an edge updates the times and shows Re-render;
  - removing and adding a range works;
  - Put back works;
  - Undo restores;
  - Re-render starts and the player reloads when done.

  Check that the long-parts request body is in `sources` order (network panel). No console errors. The full suite stays green.

---

### Task 9: Real-recording check, exe rebuild

**Files:**
- Modify: `docs/superpowers/plans/2026-11-27-phase3-full-matches.md` (Results section)

- [ ] **Step 1: Re-read the matches.** Start processing in the dev app. The 3 matches are requeued (no `setup_end`), and each gets a `setup_end`. Check each value by extracting frames at `setup_end - 1` (box visible) and `setup_end + 1` (box gone) and looking at them.
- [ ] **Step 2: Make one joined video** from 2 of the matches with Make matches. Then check that:
  - it lands in Full matches → To review;
  - the order is most kills first;
  - the intro plays and fades through black into the first match;
  - match 1 starts right after the timer box;
  - chapters are shifted;
  - audio has game + mic.

  Write the measured `setup_end` values, the intro, and the durations in Results.
- [ ] **Step 3: Rebuild the exe.** This needs the user's OK to close a running exe, as before. Run `.venv/Scripts/python build_exe.py` and check that the exe starts and lists the matches.
- [ ] **Step 4: Run the whole suite** one last time and record the count.

## Results

- Suite: 214 passed (190 at start).
- Timer box: template = the words "PREPARE TO" plus >= 40 orange countdown pixels. Re-read of the 3 real matches: setup_end 63 = 67.04 s, 66 = 57.53 s, 67 = 40.51 s; frames 1 s before show the box, 1 s after it's gone. All recordings are attack side: DEFEND is untested.
- Make matches (UI) with matches 66 + 63 -> video 89, order [63, 66], status review, intro 63 @ 277.15-283.35 (2 kills, 6.2 s), 830.8 s, chapters shifted, 1 mixed audio track; frames: dim 5.9 s, black 6.2 s, fade-up 6.5 s.
- Re-render from the editor (last range of match 2 removed) -> 710.7 s, intro re-picked, no error.
- Final review: no critical; 3 important fixed (later PREPARE box after play, restyle/discard on long videos, Stop dropping queued videos); 10 minors deferred (ledger).
- Exe: rebuild pending (needs the running exe closed).
