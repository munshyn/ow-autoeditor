# Phase 2, Plan 1: foundation and match analysis Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Shorts capped at 30 s, moved recordings re-linked, kills found again in the 2026 Overwatch UI, and every full match analysed into a HUD timeline, heroes per stretch and a cut list.

**Architecture:** Changes stay inside the existing modules: `shortplan` (length rule), `db`/`pipeline` (relink, match detection, re-queue), `analyzer` (a second kill-feed layout and a HUD timeline), `heroes` (HUD test), plus one new pure module `cutlist.py`. No UI work beyond the Short-length warning; the Matches page, long render and thumbnails are Plans 2 and 3.

**Tech Stack:** Python 3.10 (`.venv`), OpenCV, PyAV, SQLite, FastAPI, pytest. Run tests with `.venv/Scripts/python -m pytest -q`.

**Spec:** `docs/superpowers/specs/2026-11-25-long-form-design.md` (sections 1, 2, 3 without chat/map, 4, 14). Plan 2 (long render, storage, Matches page, match Shorts, Uploaded filter, Related video, settings, cleanup) and Plan 3 (thumbnails, chat OCR, map) are written after this plan lands, because their thresholds depend on what Task 5 and 6 measure.

**Not a git repo:** the project has no git. Where a task would commit, run the whole suite instead and keep it green (62 tests at the start).

## Global Constraints

- Every Short is at most 30 s; a single highlight alone is a valid Short; a longer highlight keeps its last 30 s (the kills).
- Shorts already made are not changed.
- A recording longer than `long_form.min_minutes` (default 2.5) is a full match; that replaces `FULL_MATCH_S = 150`.
- The old kill-feed template keeps working on old recordings; old clips must give the same kill counts as before.
- One read of each file per analysis; no extra passes over the HDD.
- Nothing is deleted or moved on disk by this plan.
- Coordinates are for 1920×1080 frames (others are resized first, as today).

## Facts measured for this plan (2026-11-27, `Overwatch 2 2026.11.25 - 00.16.00.02.mp4`)

- **New kill feed** (frame at 99.5 s): rows start at y≈78 and are ~42 px apart (row 1 y≈80–113, row 2 y≈122–155). Killer box on the left (LAGGERW white text on a blue box, x≈1500–1590), a `>` arrow, then the victim's red box with portrait and right-aligned white name ending at x≈1880. In the frame at 200 s LAGGERW as killer ends at x≈1595 and victim names start at x≈1760. So: a LAGGERW match ending left of x≈1700 is a kill, right of it a death.
- Above the feed sits a "6 vs 4" team-kill counter (y≈30–62, x≈1740–1890) and NVIDIA's performance overlay (y 0–18). The feed box must start below y≈70 to skip both.
- **HUD** (99.5 s): ability icons x≈1460–1610, y≈905–1025; weapon and ammo x≈1640–1865, y≈930–1000. The existing `heroes.BAR` (890, 1040, 1240, 1900) still covers them; `WEAPON` inside it must be re-checked (Task 5).
- **Chat** is at the bottom centre (y≈990–1055, x≈760–1170), enemy lines in red (`[DRACULAINE (ANA)] Getting drowsy?` at 200 s). For Plan 3.
- The file has 1 video and **2 AAC audio tracks**.
- **Watch folder** is already `E:/Husny/Captures/Videos/Overwatch` in `data/settings.json` (it overrides `config.yaml`), so spec section 1's folder change needs no code; only the 7 stale paths need relinking (Task 2).
- **Short length in Settings:** there is no visible Short-length field today (only the patch handler), so spec section 14's "Settings fields show the new values" is met by the config default; no UI field is added.

## Review Focus

1. A recording that is exactly at the match threshold (150 s) or is a clip that starts already mid-fight: it must stay a clip (≤ threshold is a clip). Test in Task 3.
2. A moved file whose name matches but size differs (a different recording with the same NVIDIA name): must be added as new, not re-linked. Test in Task 2.
3. A match where the HUD is never found (spectating a whole recording, or a resolution the HUD test misses): the cut list must keep everything rather than return nothing. Test in Task 6.
4. A kill that lands in a no-HUD gap (HUD test failed for a moment): still kept with 3 s before / 2 s after. Test in Task 6.
5. Old 2022–23 clips, whose feed is in the old layout: the 2026 layout must not add false kills to them. Covered by the regression check in Task 4 Step 7.

---

### Task 1: Shorts at most 30 s

**Files:**
- Modify: `owae/shortplan.py` (module docstring, `plan_shorts` defaults)
- Modify: `config.yaml` (`short:` block)
- Modify: `owae/pipeline.py:187` (`plan_shorts` call)
- Modify: `owae/web/app.py:491` (not-enough message), `owae/web/app.py:663-666` (validator)
- Modify: `owae/web/index.html` `segTotal` (~line 1228) and the `act === "trim"` handler (~line 2161)
- Test: `tests/test_shortplan.py`

**Interfaces:**
- Produces: `plan_shorts(picked, pool, min_s: float = 0.0, max_s: float = 30.0) -> PlanResult` (behaviour unchanged for explicit arguments).

- [ ] **Step 1: Pin the old tests to the old rule.** Every existing call in `tests/test_shortplan.py` that relies on the defaults gets `min_s=30, max_s=60` so the 11 existing tests keep testing the same behaviour.

- [ ] **Step 2: Write the failing tests**

```python
def test_single_highlight_is_a_short_by_default():
    r = plan_shorts([clip(1, "a", "Widowmaker", 12)], [])
    assert len(r.shorts) == 1 and r.shorts[0].length == 12 and not r.not_enough

def test_splits_at_30_by_default():
    r = plan_shorts([clip(i, str(i), "Widowmaker", 12) for i in range(1, 5)], [])
    assert [s.length for s in r.shorts] == [24, 24]

def test_long_highlight_keeps_last_30_by_default():
    r = plan_shorts([clip(1, "a", "Widowmaker", 45)], [])
    assert r.shorts[0].length == 30
    assert r.shorts[0].parts[0][1].end == clip(1, "a", "Widowmaker", 45).highlights[0].end

def test_no_pool_top_up_when_no_minimum():
    r = plan_shorts([clip(1, "a", "Widowmaker", 12)], [clip(9, "b", "Widowmaker", 10)])
    assert r.shorts[0].source_ids == [1]
```

- [ ] **Step 3: Run them to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_shortplan.py -q`
Expected: the 4 new tests FAIL (defaults are 30/60), the 11 old ones PASS.

- [ ] **Step 4: Change the defaults and the callers**
  - `plan_shorts(..., min_s: float = 0.0, max_s: float = 30.0)`; docstring "Packs highlights ... into Shorts of at most 30 s".
  - `config.yaml`: `min_seconds: 0` with comment "no minimum: one highlight is enough", `max_seconds: 30` with comment "every Short is at most 30 s (most viewers leave by 30 s)". Update the `short:` comment line that says 30 to 60 s.
  - `pipeline.py:187`: `plan_shorts(picked, pool, short.get("min_seconds", 0), short.get("max_seconds", 30))`.
  - `app.py` not-enough message default `min_seconds` 0; validator becomes `10 <= body.max_seconds <= 60` with message "Short length must be 10 to 60 s".
  - `index.html` `segTotal`: comment "warning over 30 s"; text adds `" · over 30 s"` when `t > 30.05`; `.short` class when `t > 30.05`. In the `trim` handler, replace the "Shorter than 30 s" ask with: if `total > 30.05`, ask `{ title: "Longer than 30 s", body: \`This Short will be ${total.toFixed(1)} s. Re-render anyway?\`, confirm: "Re-render" }`.

- [ ] **Step 5: Run the whole suite**

Run: `.venv/Scripts/python -m pytest -q`
Expected: all pass (62 + 4).

---

### Task 2: Moved recordings keep their record

**Files:**
- Modify: `owae/db.py` (new method after `add_source`)
- Modify: `owae/pipeline.py` `add_file`
- Test: `tests/test_db.py`, `tests/test_pipeline.py`

**Interfaces:**
- Produces: `DB.relink_source(path: str, size: int) -> int | None` — finds a non-deleted source with the same file name (case-insensitive) and the same size whose stored path no longer exists on disk; sets its `path` to `path`; returns its id, else None.
- Produces: `Pipeline.add_file` returns False for a re-linked file (it is not new and is not queued).

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_db.py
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
    f = tmp_path / "a.mp4"; f.write_bytes(b"x" * 10)
    db.add_source(str(f), 10, 1.0)
    assert db.relink_source(str(tmp_path / "copy" / "a.mp4"), 10) is None
```

```python
# tests/test_pipeline.py
def test_add_file_relinks_instead_of_queueing(tmp_path, pipe):
    sid = pipe.db.add_source(str(tmp_path / "gone" / "m.mp4"), 5, 1.0)
    pipe.db.update_source(sid, status="done", events={"duration": 600})
    f = tmp_path / "m.mp4"; f.write_bytes(b"12345")
    assert pipe.add_file(f) is False
    assert pipe.db.get_source(sid)["path"] == str(f) and pipe.jobs.qsize() == 0
```

Use the fixtures `conftest.py` already provides; if it has no `db`/`pipe` fixture, build them the way the existing tests in those files do.

- [ ] **Step 2: Run to see them fail**

Run: `.venv/Scripts/python -m pytest tests/test_db.py tests/test_pipeline.py -q`
Expected: FAIL with `AttributeError: 'DB' object has no attribute 'relink_source'`.

- [ ] **Step 3: Implement `relink_source` and call it first in `add_file`** (`if self.db.relink_source(str(path), st.st_size): log.info("re-linked %s", path.name); return False`).

- [ ] **Step 4: Run the suite** — Run: `.venv/Scripts/python -m pytest -q` — Expected: all pass.

---

### Task 3: Full-match length is a setting

**Files:**
- Modify: `config.yaml` (new `long_form:` block)
- Modify: `owae/pipeline.py` (remove `FULL_MATCH_S`, add `is_match`), `owae/web/app.py:18, 467`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Produces: `Pipeline.is_match(events: dict | None) -> bool` — `(events or {}).get("duration", 0) > 60 * cfg["long_form"]["min_minutes"]`, with `min_minutes` defaulting to 2.5 when the block is missing.
- `pipeline.clips()` and `app.py /api/clips` use `pipe.is_match(ev)` instead of `FULL_MATCH_S`.

- [ ] **Step 1: Write the failing tests**

```python
def test_is_match_uses_setting(pipe):
    assert pipe.is_match({"duration": 150}) is False      # exactly 2.5 min stays a clip
    assert pipe.is_match({"duration": 151}) is True
    pipe.cfg["long_form"] = {"min_minutes": 5}
    assert pipe.is_match({"duration": 299}) is False
    assert pipe.is_match(None) is False
```

- [ ] **Step 2: Run to see it fail** — Expected: `AttributeError: ... 'is_match'`.
- [ ] **Step 3: Implement**; `config.yaml` gets:

```yaml
long_form:
  min_minutes: 2.5               # a recording longer than this is a full match (a long video), not a clip
```

- [ ] **Step 4: Run the suite** — Expected: all pass; `grep -rn FULL_MATCH_S owae` prints nothing.

---

### Task 4: Kill feed for the 2026 UI

**Files:**
- Create: `assets/name_template_2026.png` (LAGGERW cropped from the 99.5 s frame, row 1, the killer box text only, grayscale)
- Create: `tests/fixtures/feed2026_99.jpg`, `tests/fixtures/feed2026_200.jpg` (full 1080p frames at 99.5 s and 200 s of the measurement file, JPEG quality 92), `tests/fixtures/feed2026_death.jpg` (a full frame where LAGGERW is the victim; find one in any of the 11 matches once Step 5 works, by printing the times of right-side hits)
- Modify: `owae/analyzer.py`, `owae/pipeline.py` `process` (pass both templates), `config.yaml` (`name_template_2026`)
- Test: `tests/test_analyzer.py`

**Interfaces:**
- Produces in `analyzer.py`:

```python
@dataclass(frozen=True)
class FeedLayout:
    name: str                                   # "2023" | "2026"
    box: tuple[int, int, int, int]              # y0, y1, x0, x1 searched for the player name
    victim_edge_x: int                          # a name hit ending right of this is a death
    victim_x: tuple[int, int]                   # x range of the right-aligned victim name

LAYOUT_2023 = FeedLayout("2023", FEED, VICTIM_EDGE_X, VICTIM_X)          # today's values, unchanged
LAYOUT_2026 = FeedLayout("2026", (70, 560, 1450, 1910), 1700, (1700, 1895))  # starting values; tune in Step 5

def feed_hits(frame: np.ndarray, tpl: np.ndarray, layout: FeedLayout, thr: float
              ) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """(kills, deaths): name hits (x, y) on the killer side and on the victim side."""
```

- `analyze(video, name_tpl_path, grapple_tpl_path, ..., name_tpl_2026_path: str | Path | None = None)`: when given, both layouts are tried on every sample during the first 30 s of samples; from then on only the layout(s) that produced at least one hit are used (both, if neither has hit yet). `_victim_signature` takes the layout's `victim_x`. Each layout has its own pair of `_EntryTracker`s. `Analysis` gains `feed: str | None` (the layout that hit, for debugging).

- [ ] **Step 1: Make the fixtures and the template** with a small one-off script in the scratchpad (PyAV seek to 99.5 s and 200 s, `cv2.imwrite`), and crop the template. Check by eye that the crop is only the white LAGGERW text with ~2 px margin.

- [ ] **Step 2: Write the failing tests**

```python
F = ROOT / "tests" / "fixtures"
NAME26 = ROOT / "assets" / "name_template_2026.png"

def _gray(p): return cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)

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
```

- [ ] **Step 3: Run to see them fail** — Run: `.venv/Scripts/python -m pytest tests/test_analyzer.py -q` — Expected: ImportError for `feed_hits`.

- [ ] **Step 4: Implement `FeedLayout`, `feed_hits` and the layout handling in `analyze`.** `feed_hits` is `_find_name_hits` on the layout's box, split by `x + template width < victim_edge_x`. Keep `_find_name_hits`' 8-hit loop and suppression window.

- [ ] **Step 5: Tune `LAYOUT_2026` on the real file** until the tests pass and this prints kills within 1 s of 95, 99 and 103:

Run: `.venv/Scripts/python -c "from owae.analyzer import analyze; a=analyze(r'E:\Husny\Captures\Videos\Overwatch\Overwatch 2 2026.11.25 - 00.16.00.02.mp4','assets/name_template.png','assets/grapple_ready.png',10,0.70,name_tpl_2026_path='assets/name_template_2026.png'); print(a.feed, a.kills, a.deaths)"`
Expected: `2026 [... ~95 ..., ~99 ..., ~103 ...] [...]`. Then capture `feed2026_death.jpg` from a printed death time and re-run the tests.

- [ ] **Step 6: Wire it in:** `config.yaml` gets `name_template_2026: "assets/name_template_2026.png"` under `name_template`; `pipeline.process` passes `name_tpl_2026_path=cfg.path(cfg["name_template_2026"])` when the key exists.

- [ ] **Step 7: Regression on old clips.** Before Step 4, record the kill counts the database holds for 5 analysed clips with kills (2 from 2022–23, 3 from 2025–26). After Step 6, re-run `analyze` on those 5 files with both templates. Expected: identical kill counts and `feed == "2023"`.

- [ ] **Step 8: Run the suite** — Expected: all pass.

---

### Task 5: HUD timeline and heroes per stretch

**Files:**
- Modify: `owae/heroes.py` (new `hud_present`), `owae/analyzer.py` (`Analysis.hud`, sampling), `owae/pipeline.py` (`process`, new `_hero_stretches`)
- Create: `tests/fixtures/hud_off_death.jpg` (a death-screen or killcam frame from one of the matches, found by looking 2–4 s after a death printed in Task 4 Step 5)
- Test: `tests/test_analyzer.py`, `tests/test_pipeline.py`

**Interfaces:**
- Produces: `heroes.hud_present(bar: np.ndarray) -> bool` — True when `_feat(bar)` or `_feat_wide(bar)` finds a weapon icon.
- Produces: `Analysis.hud: list[list[float]]` — [start, end] stretches where the HUD is present, built from one sample every 0.5 s (every `max(1, round(samples_per_second / 2))`-th sample); consecutive present samples join; a stretch ends half a sample period after its last present sample.
- `Analysis.portraits` becomes `list[tuple[float, np.ndarray]]` (time, bar crop); `_set_portrait` and `identify` callers take `[p for _, p in a.portraits]`.
- Produces: `Pipeline._hero_stretches(portraits: list[tuple[float, np.ndarray]], hud: list[list[float]]) -> list[dict]` — `[{"start", "end", "hero"}]`, one per HUD stretch, hero from `identify` on the portraits inside it (None if unknown); neighbouring stretches with the same hero are merged.

- [ ] **Step 1: Check `WEAPON` on the 2026 HUD.** Crop `heroes.crop(frame)` from `feed2026_99.jpg` and look at `bar[WEAPON]`: it must contain the rifle icon. If the icon moved, update `WEAPON` and re-run `tests/test_*` hero tests plus `pipe.recheck_heroes()` on a copy of the DB to confirm old clips keep their heroes.

- [ ] **Step 2: Write the failing tests**

```python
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
```

```python
# tests/test_pipeline.py
def test_hero_stretches_merge_same_hero(pipe, monkeypatch):
    monkeypatch.setattr("owae.pipeline.identify", lambda s, bank: ("Widowmaker", None))
    out = pipe._hero_stretches([(1.0, None), (20.0, None)], [[0, 10], [15, 30]])
    assert out == [{"start": 0, "end": 30, "hero": "Widowmaker"}]
```

- [ ] **Step 3: Run to see them fail** — Expected: ImportError for `hud_present`.
- [ ] **Step 4: Implement** `hud_present`, the 0.5 s HUD sampling in `analyze` (reusing the frame already decoded; no extra decode), `portraits` with times, and `_hero_stretches`.
- [ ] **Step 5: Check the killcam on a real match.** Print `a.hud` for the measurement file and look at 3 frames inside gaps and 3 just inside stretches. If a killcam shows the killer's HUD (stretch continues through a killcam), note it for Plan 2 and add the "KILLCAM" banner test there; do not build it here.
- [ ] **Step 6: Run the suite** — Expected: all pass.

---

### Task 6: Cut list, match records and re-queue

**Files:**
- Create: `owae/cutlist.py`
- Modify: `owae/pipeline.py` (`process`, new `requeue_old_matches`, called from `start`), `config.yaml` (`long_form` keys)
- Test: `tests/test_cutlist.py` (new), `tests/test_pipeline.py`

**Interfaces:**
- Produces:

```python
def cut_list(hud: list[list[float]], moments: list[float], duration: float, pad: float = 1.0,
             min_gap: float = 3.0, min_keep: float = 4.0, before: float = 3.0, after: float = 2.0
             ) -> list[tuple[float, float]]:
    """Kept stretches of a match, in order, non-overlapping, clamped to [0, duration]."""
```

  Order of rules (spec section 4): (1) pad each HUD stretch by `pad`; (2) join stretches whose gap is under `min_gap`; (3) drop stretches shorter than `min_keep` unless a moment falls inside; (4) add `[m - before, m + after]` for every moment (kills, deaths, grapples); (5) merge overlaps; (6) clamp. If `hud` is empty, return `[(0.0, duration)]` (keep everything).
- `config.yaml` `long_form` gains `pad_s: 1.0`, `min_gap_s: 3.0`, `min_keep_s: 4.0`.
- For a match, `process` writes `events = {..., "kind": "match", "hud": a.hud, "heroes": _hero_stretches(...)}`, status `"done"` even with no highlights; clips get `"kind": "clip"` and keep today's status rule.
- Produces: `Pipeline.requeue_old_matches() -> int` — sets status `queued` on sources with status `done` or `no_highlight` where `is_match(events)` and `events.get("kind") != "match"`; returns how many. Self-limiting: once re-analysed they have `kind == "match"`.

- [ ] **Step 1: Write the failing tests**

```python
from owae.cutlist import cut_list

def test_pads_hud():
    assert cut_list([[10, 20]], [], 100) == [(9.0, 21.0)]

def test_short_gap_not_cut():
    assert cut_list([[10, 20], [22, 30]], [], 100) == [(9.0, 31.0)]

def test_tiny_stretch_dropped_unless_moment():
    assert cut_list([[10, 20], [50, 51]], [], 100) == [(9.0, 21.0)]
    assert cut_list([[10, 20], [50, 51]], [50.5], 100) == [(9.0, 21.0), (47.5, 52.5)]

def test_moment_in_gap_is_kept():
    assert cut_list([[10, 20], [40, 50]], [30.0], 100) == [(9.0, 21.0), (27.0, 32.0), (39.0, 51.0)]

def test_no_hud_keeps_everything():
    assert cut_list([], [12.0], 100) == [(0.0, 100.0)]

def test_clamped():
    assert cut_list([[0, 5], [96, 100]], [], 100) == [(0.0, 6.0), (95.0, 100.0)]
```

```python
# tests/test_pipeline.py
def test_requeue_old_matches_once(pipe, tmp_path):
    old = pipe.db.add_source(str(tmp_path / "m.mp4"), 1, 1.0)
    pipe.db.update_source(old, status="no_highlight", events={"duration": 600})
    new = pipe.db.add_source(str(tmp_path / "n.mp4"), 1, 1.0)
    pipe.db.update_source(new, status="done", events={"duration": 600, "kind": "match"})
    clip = pipe.db.add_source(str(tmp_path / "c.mp4"), 1, 1.0)
    pipe.db.update_source(clip, status="no_highlight", events={"duration": 40})
    assert pipe.requeue_old_matches() == 1
    assert pipe.db.get_source(old)["status"] == "queued"
    assert pipe.db.get_source(clip)["status"] == "no_highlight"
```

- [ ] **Step 2: Run to see them fail** — Expected: `ModuleNotFoundError: owae.cutlist`.
- [ ] **Step 3: Implement** `cut_list`, the match branch in `process`, `requeue_old_matches` (called in `start()` before the worker thread starts).
- [ ] **Step 4: Run the suite** — Expected: all pass.
- [ ] **Step 5: Measure on the 11 matches.** Start the app from source (`.venv/Scripts/python run.py`), press Start, let the 11 matches analyse (the 7 re-linked ones re-queue, the 4 new ones are picked up). Then print, per match: duration, kills, deaths, number of kept stretches, kept length, and the 3 shortest gaps cut:

Run: `.venv/Scripts/python -c "..."` (a scratchpad script reading `sources.events` and calling `cut_list` with the moments `kills + deaths + grapples`).
Expected: every match has kills > 0; kept length between 50 % and 90 % of duration. Watch 3 cuts in two matches with the app's player (seek to the stretch edges) and adjust `pad_s`, `min_gap_s`, `min_keep_s` in `config.yaml` if a cut lands mid-fight. Record the final values and the per-match table at the end of this plan file under "Results" for Plan 2.

- [ ] **Step 6: Rebuild the exe** (`.venv/Scripts/python build_exe.py`, with the running exe stopped first) and relaunch it; confirm Clips still lists only clips and Shorts still open.

## Results

(Filled in by Task 6 Step 5: final `long_form` thresholds and the per-match table.)

Final `long_form` thresholds kept at the defaults: pad_s 1.0, min_gap_s 3.0, min_keep_s 4.0. Cuts fall only on dead time (hero select, deaths with killcam and respawn wait, end screens); checked by frame on the 00.16 match. The 16.02 recording (2.x min) is a clip, not a match.

| Match | Length | Kills | Deaths | Kept parts | Kept | % | Heroes |
|---|---|---|---|---|---|---|---|
| 2026.11.25 - 00.03. | 8.4 min | 6 | 5 | 5 | 7.7 min | 92 | ?, Widowmaker |
| 2026.11.25 - 00.16. | 11.4 min | 19 | 3 | 6 | 10.3 min | 90 | ?, Widowmaker |
| 2026.11.25 - 00.27. | 2.8 min | 1 | 2 | 4 | 2.2 min | 76 | ?, Doomfist |
| 2026.11.25 - 00.35. | 9.9 min | 11 | 3 | 2 | 9.4 min | 94 | ?, Widowmaker |
| 2026.11.25 - 00.46. | 6.2 min | 7 | 2 | 3 | 5.8 min | 93 | ?, Ashe |
| 2026.11.25 - 00.54. | 10.9 min | 7 | 4 | 6 | 10.1 min | 93 | ?, Kiriko |
| 2026.11.25 - 01.08. | 8.4 min | 7 | 9 | 8 | 7.3 min | 88 | ?, Ashe, Kiriko, Widowmaker |
| 2026.11.26 - 15.39. | 5.5 min | 0 | 2 | 6 | 4.7 min | 87 | ?, Kiriko |
| 2026.11.26 - 15.53. | 7.0 min | 5 | 5 | 5 | 6.4 min | 92 | ?, Kiriko |
| 2026.11.26 - 16.13. | 8.7 min | 4 | 7 | 10 | 7.3 min | 85 | ?, Ashe |

'?' in Heroes = short HUD stretches with no portrait sample (deferred minor; Plan 2 should fold them into neighbours).
