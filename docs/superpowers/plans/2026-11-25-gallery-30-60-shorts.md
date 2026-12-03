# Clip Gallery and 30–60 s One-Hero Shorts Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace "one Short per recording, made automatically" with a Clips gallery. The user ticks
clips there, and the app packs them into one-hero Shorts that last 30 to 60 s.

**Architecture:**
- Analysis stays as it is, but it no longer renders anything.
- A new pure module, `owae/shortplan.py`, turns the ticked clips plus the unedited pool into a
  list of planned Shorts.
- The pipeline renders those plans with a renderer that now takes one source file per segment.
- The "Edited" state is derived from which Shorts use a clip, with a per-clip "unmarked" override.
- A new Clips page in `index.html` drives it all through new `/api/clips*` endpoints.

**Tech Stack:** Python 3.10, FastAPI, SQLite, OpenCV, ffmpeg (imageio-ffmpeg), vanilla JS
page in pywebview. Tests: pytest + FastAPI TestClient (dev-only; installed into `.venv`).

**Spec:** `docs/superpowers/specs/2026-11-25-gallery-30-60-shorts-design.md`

**No git repository:** this project has no git repo, so there are no commit steps. Each task ends
when its tests pass.

## Global Constraints

- A Short is **at least 30 s** and **at most 60 s** long (`short.min_seconds: 30`,
  `short.max_seconds: 60` in `config.yaml`).
- **One hero per Short.** Clips with different heroes are never combined.
- A ticked clip with **no highlight** is skipped and stays unedited. The result says why.
- A clip with **no recognised hero** can't be ticked or used until the user names the hero.
- **Top-up order:** if a hero is still under 30 s, add unedited clips of the same hero that have
  highlights. First the clips recorded after the group's last clip, by date; then the ones before
  it.
- **A hero that can't reach 30 s** gets nothing rendered, and its clips stay unedited. The message
  reads: `"<Hero>: <n> s of highlights, not enough for a 30 s Short"`.
- **Delete** sends the recording to the **Windows Recycle Bin**, never a permanent delete, and
  only after a confirmation that names the file.
- **Full matches** (duration > 150 s) are hidden from the gallery: they belong to Phase 2.
- **Start/Stop** only analyses. Shorts are made only from the gallery.
- **Rejecting** a Short frees its clips; **Back to review** marks them Edited again.
- Desktop window copy follows the existing unslop style: sentence case, no emoji.

## Review Focus

1. **A ticked clip's file is gone** (moved or deleted outside the app). Make Shorts skips that clip
   with "file missing" and doesn't crash. The test is in Task 3.
2. **Make Shorts pressed again while rendering.** The app answers 409 "already making Shorts" and
   creates no duplicate Shorts. The test is in Task 4.
3. **Stop pressed mid-render.** The partial file is removed, the clips of the unfinished Shorts
   stay unedited, and the rest of the plan is dropped. The test is in Task 3.
4. **Old single-source Shorts** (the uploaded one). Highlights without `source_id` fall back to the
   video's `source_id`, so trimming, the audio check and the timeline still work. The tests are in
   Tasks 2 and 3.
5. **Unmarked clip used again.** The clip shows as Edited by the newest Short, and the older Short
   is untouched. The test is in Task 2.

---

### Task 1: Short planner (pure packing logic)

**Files:**
- Create: `owae/shortplan.py`
- Create: `tests/test_shortplan.py`, `tests/conftest.py` (empty), `requirements-dev.txt`
  (`pytest`, `httpx`)

**Interfaces:**
- Consumes: `Highlight` from `owae/highlights.py`.
- Produces:
  ```python
  @dataclass
  class Clip:
      source_id: int
      path: str                      # sort key: NVIDIA names sort by date
      hero: str | None
      highlights: list[Highlight]

  @dataclass
  class PlannedShort:
      hero: str
      parts: list[tuple[int, Highlight]]     # (source_id, segment), in play order
      @property
      def length(self) -> float: ...
      @property
      def source_ids(self) -> list[int]: ...  # unique, in order

  @dataclass
  class PlanResult:
      shorts: list[PlannedShort]
      skipped: list[tuple[int, str]]          # (source_id, reason) e.g. "no highlight"
      not_enough: list[tuple[str, float]]     # (hero, seconds)

  def plan_shorts(picked: list[Clip], pool: list[Clip],
                  min_s: float = 30.0, max_s: float = 60.0) -> PlanResult
  ```
  `pool` holds the unedited, not-ticked clips with highlights (the caller filters them).

- [ ] **Step 1: Install dev deps**: `.venv\Scripts\python -m pip install -r requirements-dev.txt`.
  Expected: pytest is importable.

- [ ] **Step 2: Write the failing tests** in `tests/test_shortplan.py`. Helper:
  `clip(sid, name, hero, *lengths)` builds a Clip whose highlights start at 10, 40, 70, … with the
  given lengths.
  - `test_three_short_clips_make_one_short`: Widow clips of 12 + 12 + 12 s give one Short with
    `length == 36` and `source_ids == [1, 2, 3]`.
  - `test_tops_up_from_later_pool_clip`: ticked Widow clips "a" 12 s and "b" 12 s. The pool holds
    "0" (earlier) 10 s and "c" (later) 10 s. Result: one Short of 34 s, and the source ids include
    "c"'s, not "0"'s.
  - `test_tops_up_from_earlier_when_no_later`: the pool only holds the earlier clip. It's used,
    and its part plays first.
  - `test_not_enough`: one ticked Mercy clip of 14 s and an empty pool give `shorts == []` and
    `not_enough == [("Mercy", 14.0)]`.
  - `test_heroes_never_mixed`: Widow 20 s + Ana 20 s + Widow 15 s give one Widow Short (35 s) and
    `not_enough == [("Ana", 20.0)]`.
  - `test_splits_at_60`: five Widow clips of 20 s each give Shorts of 60 and 40 s.
  - `test_long_highlight_trimmed_to_last_60`: one highlight from 5 to 80 s gives a part from 20 to
    80.
  - `test_skips_no_highlight_and_unknown_hero`: a clip with `highlights=[]` gives the reason
    `"no highlight"`; `hero=None` gives `"hero not recognised"`. Neither ends up in any Short.
  - `test_pool_clip_used_once`: two under-30 heroes groups of the same hero can't both claim the
    same pool clip.

- [ ] **Step 3: Run them**: `.venv\Scripts\python -m pytest tests/test_shortplan.py -q`. Expected:
  they fail with ImportError.

- [ ] **Step 4: Implement `plan_shorts`.** The algorithm:
  ```
  skipped: no highlights -> "no highlight"; hero None -> "hero not recognised"
  group usable picked clips by hero (keep first-seen hero order)
  for each hero:
      parts = [(sid, seg) for clip in sorted(group, key=name) for seg in sorted(clip.highlights, key=start)]
      trim any seg longer than max_s to (end - max_s, end)
      pack greedily: if cur + seg > max_s -> close cur, start new with seg
      for each packed short under min_s (try merging two under-min shorts first if sum <= max_s):
          candidates = pool clips of this hero not yet used, with highlights,
                       names > last picked name (ascending) then names < first picked name (descending)
          add a whole candidate clip only if all its segs still fit under max_s; mark it used
          stop when >= min_s
      shorts still < min_s: drop, add (hero, round(seconds, 1)) to not_enough
      sort each kept short's parts by (clip name, seg.start)
  ```

- [ ] **Step 5: Run the tests**: `.venv\Scripts\python -m pytest tests/test_shortplan.py -q`.
  Expected: all pass.

### Task 2: Storage: multi-source Shorts, edited state, unmark, delete

**Files:**
- Modify: `owae/highlights.py` (`Highlight`)
- Modify: `owae/db.py`
- Create: `tests/test_db.py`

**Interfaces:**
- Produces:
  - `Highlight` gains `source_id: int | None = None` (last field). Old dicts without it still
    load.
  - `MIGRATIONS` gains `ALTER TABLE videos ADD COLUMN sources TEXT` (a JSON list of source ids)
    and `ALTER TABLE sources ADD COLUMN unmarked_at REAL`. Add `"sources"` to `JSON_FIELDS`.
  - `DB.edited_map() -> dict[int, int]`: source_id maps to the id of the newest video using it.
    Only videos with status in `review, uploading, uploaded, failed` count. Use `videos.sources`,
    or `[source_id]` when it's null. A video counts only if `video.created > source.unmarked_at`
    (or `unmarked_at` is null).
  - `DB.unmark_source(sid: int) -> None` sets `unmarked_at = time.time()`.
  - `DB.delete_source(sid: int) -> None` and `DB.delete_video(vid: int) -> None` delete the rows.

- [ ] **Step 1: Write the failing tests** in `tests/test_db.py`. Each uses a `DB(tmp_path/"t.db")`.
  - `test_edited_from_sources_list`: a review video with `sources=[1, 2]` gives `{1: v, 2: v}`.
  - `test_legacy_video_uses_source_id`: a video with only `source_id=3` gives `{3: v}`.
  - `test_rejected_frees`: after setting status to rejected, the map is `{}`.
  - `test_unmark_then_reuse`: video A uses 1, then `unmark_source(1)`, so the map is `{}`. A newer
    video B uses 1, and the map becomes `{1: B}`. A is still in `list_videos("review")`.
  - `test_highlight_without_source_id_loads`: `Highlight(**{"start": 0, "end": 1, "kills": 2,
    "kind": "multikill", "score": 1, "label": "x"}).source_id is None`.
- [ ] **Step 2: Run them**: `.venv\Scripts\python -m pytest tests/test_db.py -q`. Expected: they
  fail.
- [ ] **Step 3: Implement** the fields, migrations and methods above in `owae/db.py` and
  `owae/highlights.py`.
- [ ] **Step 4: Run them**: `.venv\Scripts\python -m pytest tests -q`. Expected: all pass.

### Task 3: Renderer with many sources and pipeline Make Shorts

**Files:**
- Modify: `owae/renderer.py` (`render_short`)
- Modify: `owae/pipeline.py`
- Modify: `owae/__main__.py` (the `restyle` command uses the new signatures)
- Create: `owae/recycle.py`
- Create: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `plan_shorts`, `Clip`, `PlannedShort`, `PlanResult` (Task 1); the DB methods (Task 2).
- Produces:
  - `render_short(sources: list[str | Path], segs, out, cfg, cancel=None) -> float`.
    `sources[i]` feeds `segs[i]`, so the `-ss/-t/-i` input per segment uses its own file. Raise
    `ValueError` if the lengths differ.
  - `send_to_recycle_bin(path: Path) -> None` in `owae/recycle.py`. It uses `ctypes` and
    `SHFileOperationW` with `FO_DELETE` and the flags `FOF_ALLOWUNDO | FOF_NOCONFIRMATION |
    FOF_SILENT | FOF_NOERRORUI`, and raises `OSError` on a non-zero result.
  - Pipeline:
    - `Pipeline.process(sid)` analyses and stores events. It sets status `done` if
      `find_highlights` returns any highlight, otherwise `no_highlight`. It **never renders**.
    - `Pipeline.clips() -> list[Clip]`: every analysed source (status `done` or `no_highlight`)
      with `duration <= 150`. Highlights are recomputed from the stored events with
      `find_highlights(Analysis(duration, fps, kills, deaths, grapples, is_widow), cfg["highlights"])`.
      Each highlight gets `source_id` set.
    - `Pipeline.making: set[int]`: source ids in the running plan.
    - `Pipeline.make_shorts(source_ids: list[int]) -> PlanResult`:
      - Missing files are skipped with the reason `"file missing"`.
      - The pool is the unedited clips not ticked (`db.edited_map()`).
      - Plan with `cfg.short.min_seconds` / `max_seconds`.
      - Start a daemon thread that renders each plan with `_render_plan`, then return the plan
        immediately.
      - Raise `RuntimeError("already making Shorts")` if `making` is non-empty.
    - `Pipeline._render_plan(p: PlannedShort) -> int`: renders the Short, its frames and its titles
      (`suggest(..., hero=p.hero)`), then `db.add_video(..., sources=p.source_ids,
      source_id=p.source_ids[0], highlights=[h.to_dict() ...])`. Stage text:
      `"making Short {i}/{n}"`. On `Cancelled`, stop the rest of the plan. `making` is cleared in
      `finally`.
    - `Pipeline.segment_sources(v: dict, segs: list[Highlight]) -> list[str]`: each segment's
      source path, falling back to `v["source_path"]` when `source_id` is None. Used by `rerender`
      and the audio check.
    - `Pipeline.discard_review_shorts() -> int`: sends every `review` video's file and thumbnail to
      the Recycle Bin, deletes the rows, and returns the count.
  - `config.yaml`: `short.min_seconds: 30`, `short.max_seconds: 60`.

- [ ] **Step 1: Write the failing tests** in `tests/test_pipeline.py`. Use a `Pipeline` on a temp
  DB and config, and monkeypatch `owae.pipeline.render_short` / `extract_frame` with fakes that
  write a tiny file.
  - `test_render_short_rejects_mismatch`: `render_short(["a"], [h1, h2], ...)` raises
    `ValueError`.
  - `test_make_shorts_marks_clips_edited`: three 12 s Widow sources, then `make_shorts`, then join
    the thread. The result is one video with `sources == [1, 2, 3]` and `edited_map()` holds all
    three.
  - `test_missing_file_skipped`: the path of one ticked source is deleted, and `result.skipped`
    contains `(sid, "file missing")`.
  - `test_second_call_while_making_raises`: with the fake render blocking on an Event, a second
    `make_shorts` raises `RuntimeError`.
  - `test_cancel_drops_rest`: the fake render raises `Cancelled` on the first Short. There are no
    videos, `edited_map() == {}`, and `making == set()`.
  - `test_segment_sources_legacy`: a video with `source_path="x.mp4"` and a highlight with no
    `source_id` gives `["x.mp4"]`.
  - `test_recycle_bin`: a temp file, after `send_to_recycle_bin`, no longer exists.
- [ ] **Step 2: Run them**: `.venv\Scripts\python -m pytest tests/test_pipeline.py -q`. Expected:
  they fail.
- [ ] **Step 3: Implement** the pieces above. `rerender` and `restyle` pass
  `segment_sources(v, segs)` to `render_short`.
- [ ] **Step 4: Run them**: `.venv\Scripts\python -m pytest tests -q`. Expected: all pass.

### Task 4: API for clips, Settings with many folders

**Files:**
- Modify: `owae/web/app.py`
- Create: `tests/test_api.py`

**Interfaces:**
- Consumes: the Task 3 pipeline methods; `send_to_recycle_bin`.
- Produces (JSON):
  - `GET /api/clips` returns a list of: `{id, name, duration, hero, status, seconds,
    highlights: [{start, end, label}], edited_by: int|null, making: bool}`. `status` is `done`,
    `no_highlight`, `queued`, `analyzing` or `failed`; the last three can't be ticked. Sources
    over 150 s are left out. The list is sorted newest first by name.
  - `POST /api/clips/make` with `{"sources": [int]}` returns `{"shorts": [{"hero", "length",
    "sources"}], "skipped": [{"id", "name", "reason"}], "not_enough": [{"hero", "seconds",
    "message"}]}`. It answers 409 `"already making Shorts"`.
  - `POST /api/clips/{sid}/unmark` returns `{ok}`.
  - `POST /api/clips/{sid}/delete` returns `{ok}`: it recycles the file and deletes the row. It
    answers 409 while the clip is in `making`.
  - `GET /media/clipthumb/{sid}`: a JPEG cached at `data/thumbs/clip_{sid}.jpg`, width 320, taken
    at the first highlight's start + 2 s (or the middle of the clip).
  - `public(v)` adds `v["clips"] = {source_id: {name, duration, kills, deaths, grapples}}` for
    every source the video uses. `hero` comes from the first source.
  - The audio check groups its ranges by `segment_sources`.
  - Settings: `SettingsPatch.watch_folders: list[str] | None` replaces `watch_folder`. Every
    folder must exist. `settings_view()["watch_folders"]` is the list.
- [ ] **Step 1: Write the failing tests** in `tests/test_api.py`, using a TestClient on
  `create_app(pipe)` with a temp setup.
  - `test_clips_hides_full_matches`: a 300 s source isn't listed; a 60 s one is.
  - `test_make_conflict_409`: with `pipe.making = {1}`, `POST /api/clips/make` answers 409.
  - `test_not_enough_message`: one 14 s Mercy clip gives
    `"Mercy: 14 s of highlights, not enough for a 30 s Short"`.
  - `test_unmark`: after the call, the clip's `edited_by` is null.
  - `test_settings_many_folders`: a PUT with two existing temp dirs is echoed back; a missing dir
    answers 400.
- [ ] **Step 2: Run them**: `.venv\Scripts\python -m pytest tests/test_api.py -q`. Expected: they
  fail.
- [ ] **Step 3: Implement** the endpoints and settings changes.
- [ ] **Step 4: Run them**: `.venv\Scripts\python -m pytest tests -q`. Expected: all pass.

### Task 5: Clips page and review-card updates (UI)

**Files:**
- Modify: `owae/web/index.html`

**Interfaces:**
- Consumes: the Task 4 endpoints.

- [ ] **Step 1: Sidebar.** Add a **Clips** nav item above the Shorts queues, with
  `view = "clips"`. Reuse the hero bar there, plus tabs **Unedited / Edited / All** (default
  Unedited).
- [ ] **Step 2: Clip grid.** Each card shows:
  - the lazy thumbnail `${MEDIA}/media/clipthumb/{id}`, the date from the name, and the length;
  - the hero, and "2 highlights · 18 s";
  - a "No highlight" badge, and "Waiting for analysis" when the status is queued or analyzing.
  It has a checkbox. On cards with an unrecognised hero, the checkbox is replaced by a **Name
  hero** select: an inline `<select>` of `OW_HEROES` that posts `/api/heroes/name`. Clicking the
  thumbnail opens the source in the custom player (`playerHtml`, src
  `${MEDIA}/media/source/{id}`, marks at the highlights).
- [ ] **Step 3: Edited cards** show an **Edited** badge that links to that Short (it switches to
  its queue and scrolls to the card). The ⋯ menu offers **Mark unedited** (only when edited) and
  **Delete**. Delete confirms with `Send "<file name>" to the Recycle Bin?`.
- [ ] **Step 4: Sticky bar.** It reads `"<n> clips ticked · ~<s> s of <Hero>[, <Hero2> …]"` with a
  **Make Shorts** button. The result panel lists the Shorts being made ("Widowmaker · 36 s · 3
  clips"), the skipped clips with their reasons, and the `not_enough` messages. While `making`,
  the button is disabled and those cards show "Making…".
- [ ] **Step 5: Review cards.** For Shorts made from several clips, the trim editor uses each
  segment's own clip (`v.clips[seg.source_id]`) for its timeline.
- [ ] **Step 6: Settings.** Watch folders become a list of rows, each with Choose and Remove, plus
  "Add folder".
- [ ] **Step 7: Verify in the browser pane** (the `ow-test` launch config on port 8766):
  - the Clips page loads, and filters and ticking work;
  - Make Shorts on 3 Widow clips produces a 30–60 s Short in Review;
  - the ⋯ Mark unedited works;
  - Settings saves two folders.
  Check `read_console_messages` for errors.

### Task 6: One-time data changes, rebuild, verify in the user's window

**Files:**
- Modify: `data/settings.json` through `save_settings`; `config.yaml`; `README.md` (a "Clips"
  section)

- [ ] **Step 1:** Add `E:/Husny/Captures/Videos/Overwatch 2` (57 clips, already analysed) and
  `E:/Husny/Shorts/Overwatch 2` (247 clips from 2022–2023, 134 GB, not analysed yet) to
  `watch_folders`, keeping Base Profile. The new folder's clips show in the gallery as "Waiting
  for analysis" until the user presses Start.
- [ ] **Step 2:** Run `pipe.discard_review_shorts()` once. Expected: it returns 28; the 1 uploaded
  Short remains; the 28 files are in the Recycle Bin.
- [ ] **Step 3:** Check that `GET /api/clips` lists the old clips as unedited, except the source of
  the uploaded Short.
- [ ] **Step 4:** Run `python build_exe.py`, restart the user's app, and check in their window:
  - the Clips page lists the old clips;
  - making one Widowmaker Short works end to end (30–60 s, one hero, clips marked Edited).
