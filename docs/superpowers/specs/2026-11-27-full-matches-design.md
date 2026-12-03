# Full matches: pick, review and edit (Phase 3)

Builds on Phase 2 (`2026-11-25-long-form-design.md`). Nothing from Phase 1 or 2 is removed.

## Why

The user now records whole Overwatch matches. Phase 2 made a long video automatically for every
match. That turned out to be the wrong default: most matches have nothing worth posting, and the user
wants to choose which ones become a video. The user also wants long videos handled like Shorts
(their own To review / Uploading / Uploaded / Failed), a library that looks like YouTube Studio,
a proper cut editor, and a punchier opening.

Success: the user ticks the good matches in Clips, presses one button, reviews and fine-tunes the
result in Full matches, and uploads, without the app making videos nobody asked for.

## Goals

1. **Clips lists full matches**, unedited, each with kill count and heroes played. The user ticks
   up to 3 and presses **Make matches**.
2. **One joined video** per Make matches. The ticked match with the most kills plays first, then
   the rest by kills (most first).
3. **A "Full matches" sidebar section** (below Shorts) with To review, Uploading, Uploaded, Failed,
   working like the Shorts section.
4. **Library → Matches** becomes a YouTube-style grid of every made match video (thumbnail, title,
   length, status badge). Clicking one opens it in its Full matches tab.
5. **The Cuts editor works like the Shorts "Adjust cut points" editor:** one timeline per match,
   several orange kept ranges per timeline, drag the edges or the whole range, then Re-render.
6. **Intro:** the video opens on a short multi-kill clip, fades to black and fades into the start
   of the first match.
7. **Start trim:** each match starts once the "PREPARE TO ATTACK" timer box has gone.

## Non-goals / anti-goals

- No automatic long videos any more. A video that appears without the user pressing Make matches is
  a failure, even if it is a good video.
- No automatic joining of short matches by recording time (the Phase 2 15-minute rule goes).
- Instant-replay Shorts, compilations and Phase 2 thumbnails/titles/match Shorts are untouched apart
  from where they are shown.
- No rank emblem, no comment posting (unchanged from Phase 2).

## Approaches (chosen with the user)

- **Where a made match lives.** Chosen: reuse the Phase 2 long-video row (`kind="long"`), which
  already holds parts, sources, thumbnails, title, upload, Related-video state and child Shorts.
  New fields are added; the 3 existing long videos (ids 81, 83, 84) keep working with no
  conversion. Rejected: a separate "match project" table, which duplicates all of that and needs a
  migration of existing videos.
- **Intro and fade.** Chosen: built inside the same ffmpeg filter graph that joins the parts
  (every long video is re-encoded anyway, so the fade is free and both audio tracks stay in sync).
  Rejected: rendering the intro as its own file and concatenating, which adds a render and a place
  for audio drift.
- **Spotting the timer box.** Chosen: an image template of the dark panel (same method as the
  existing "RESPAWN IN" banner, `analyzer.load_mask_template` / `respawn_banner`) plus a check for the
  orange countdown digits, so "PREPARE TO DEFEND" (and any other label in the same box) also counts.
  Rejected: OCR of the words on every frame: slow over a 15-minute match and tied to one wording.

## Design

### 1. Making stops being automatic

- `pipeline.queue_long_videos` no longer runs after analysis or on the scan timer. The long-video
  queue (`long_queue`, `_next_long`, `_long_all`, `_render_long`) stays and is fed only by Make
  matches.
- `plan_long_videos` grouping by recording time is no longer used to decide what is made. It may
  stay in the code for tests; nothing calls it at runtime.
- `requeue_old_matches` and analysis of match recordings are unchanged: matches still get analysed
  (kills, deaths, HUD, heroes, chat, map) as soon as they are found.
- The existing "Make long video" button on today's Matches card goes away with that card (see 4).

### 2. Clips: picking matches

- Clips gets a two-way filter at the top: **Instant replays** | **Full matches** (my call; it keeps
  the two kinds apart and the existing Edited/hero/highlight filters keep working inside each).
  The choice is remembered per viewer.
- A full-match card shows: thumbnail and length, map (from OCR, else the file name), recorded date
  and time, **kill count**, **heroes played**, and the analysis state while it is still running.
- Ticking: up to **3** matches. A 4th tick is refused with a short toast ("Up to 3 matches per
  video"). Ticked cards show their play order ("1st · most kills", "2nd", "3rd"), recomputed live.
  Ties in kill count: the earlier recording goes first.
- Only analysed matches whose recording still exists can be ticked. A match already used in a made
  video shows an **Edited** badge (same as clips today) and can still be ticked again.
- **Make matches** (shown when 1–3 are ticked) queues one joined video and clears the ticks. Instant
  replay clips keep their existing Make Shorts / compile buttons; the two never mix in one action.

### 3. The made video (data)

New fields on the long-video row (migrations in `db.py`, added to `JSON_FIELDS` where JSON):

- `order`: the source ids in play order (most kills first).
- `intro`: `{source_id, start, end}` in recording time, or null when there is no intro.
- `manual`: true for videos made by Make matches (old auto videos stay false; the app treats both
  the same everywhere else).

`sources` and `parts` keep their Phase 2 meaning; `parts` are listed in play order.

### 4. Screens

**Sidebar.** New group **Full matches** under Shorts with To review, Uploading, Uploaded, Failed
and counts, built from the same `TABS` list. Long videos leave the Shorts tabs (today the Uploaded
tab mixes them in with a Videos/Shorts filter; that filter goes, and Shorts tabs show Shorts only).

**Full matches → To review.** One card per video, like the mockup the user approved:

- player (thumbnail before play), editable title, privacy;
- an "Opens with" line naming the intro (e.g. "4 kills in 9s · Gibraltar 6:12, then fades to the
  start"), or "No intro: no multi-kill in these matches";
- the Cuts editor (5);
- thumbnail ideas row and Edit dialog (Phase 2, unchanged);
- Shorts from this match + Make Shorts (Phase 2, unchanged, including the "unlocks once public"
  rule);
- Undo changes, Re-render, Upload to YouTube; a menu with Delete video and Delete original
  recordings.

**Uploading / Uploaded / Failed** show the same card in its read-only form (Uploaded keeps the
youtu.be link, privacy, and the Link full match / Related-video flow for its Shorts). Failed shows
the error and Retry upload. A render that failed (today's `long_error`) is listed in Failed with
**Try again**.

**Library → Matches.** A YouTube Studio–style grid of every made match video, newest first:
thumbnail, length, title, "N matches · date", and a badge: **Making 42%**, **In review**,
**Uploading**, **Public / Unlisted / Private**, **Failed**. A filter bar: All, In review, Uploaded.
Clicking a tile opens that video in its Full matches tab, scrolled to it. No editing on this page.

### 5. Cuts editor

- One track per match, in play order, labelled with map name and "14:02 → 10:31 kept".
- Each kept part is an orange range. Drag an edge to trim, drag the middle to move; ranges cannot
  overlap or cross a neighbour, and stay inside the recording. Minimum range 1 s.
- Kill ticks (white) and death ticks (red) from analysis are drawn on the track. The intro moment is
  shown as a blue band.
- Ways to change the set of ranges (my call, needed to get "multiple indicators" right):
  - **Remove** a range: its × button.
  - **Add** a range: double-click an empty part of the track adds a 10 s range there (clamped to
    the gap).
  - Removed stretches stay listed under the track as today ("Death, killcam and respawn",
    "No HUD on screen", "Start (hero select)"…) with **Put back**, so the Phase 2 put-back flow
    keeps working.
- Undo changes / Re-render appear only when something changed. Re-render sends the new parts to the
  existing `POST /api/videos/{vid}/long-parts` and runs `rerender_long` (which already re-makes the
  chosen thumbnail and chapters).
- Locked (read-only, no handles) while uploading or uploaded, while a render is running, or when a
  recording was deleted (same rules as today's `cutsBox`).
- The intro is not editable in this version; it follows the parts (see 6).

### 6. Intro clip

- Chosen from all matches in the video: the highlight with the most kills; ties go to the one with
  the shortest time between first and last kill, then the earliest. Only highlights with **2 or
  more kills** qualify.
- Span: 1 s before the first kill to 1 s after the last, capped at 10 s (if longer, keep the last
  10 s ending 1 s after the last kill).
- Join: the intro plays, then a 0.5 s fade to black, then 0.5 s fade up into the first kept part of
  the first match. Audio fades with the picture. Both audio tracks are mixed as in Phase 2
  (`mix_tracks=True`).
- No qualifying highlight: no intro, the video starts at the first kept part.
- The moment also plays again at its normal place in the match.
- Chapters shift by the intro length; the first chapter starts at 0:00 and is titled after the
  intro ("Best moment") with the match chapters after it. Kill/death marks on the player shift too.
- On Re-render the intro is chosen again from the same matches (it can only change if the user cut
  away all of its kills, in which case the next best is used).

### 7. Start trim at the timer box

- **What to detect:** the dark rounded panel with white text on the left and an orange countdown
  number on the right, shown during the setup phase (the user's screenshot shows
  "PREPARE TO ATTACK 9.4"). The builder takes the template from a real frame of one of the user's
  recordings at native resolution (the screenshot is a crop at unknown scale) and stores it in
  `tests/fixtures` and the templates folder, with a `config.yaml` entry like the existing
  `respawn_template`.
- **Where:** a search region around the top-centre of the screen (the builder sets it from real
  frames).
- **Rule (my call, after the builder check):** take the *first run* of sightings that starts within
  the first 4 minutes, where sightings less than 3 s apart count as one run. The match starts
  0.5 s after the last sighting of that run. All earlier time is cut ("Start: hero select and
  setup"). A box that reappears later (a second round on Control/Clash, an attack/defence swap)
  never moves the start, so a quick first round is never cut away.
- **Fallback:** no box found: keep the Phase 2 rule (cut until the HUD first appears).
- Detection runs during analysis and is stored with the source (`setup_end`, null when no box), so making and
  re-making never re-scan the video. Already-analysed matches get it on the next re-read (the
  existing `requeue_old_matches` mechanism, keyed on `setup_end` being missing).
- Later rounds' setup phases (mid-match) are not cut by this rule in this version.

### 8. Existing videos

Long videos 81, 83, 84 show up in Library → Matches and in Full matches → To review. They keep
their Phase 2 cuts and order and have no intro (`intro` null).

**Re-render keeps the ranges exactly as the user left them (my call, after the builder check).**
The start trim and kills order are applied only when the parts are first built by Make matches;
the server never clamps or re-sorts edited parts, and the editor lets a range be dragged back over
the setup phase. "Changed" (for Undo / Re-render) compares against the parts last rendered.
On Re-render the intro is still re-chosen from the kept parts (6), so an edited video can gain an
intro. To give an old video the full new style, tick its matches in Clips and press Make matches;
the old video stays until the user deletes it.

New videos from Make matches get status `review` (they land in Full matches → To review). While
one is still being made it shows in Library → Matches as a **Making** tile from the queue state,
before its row exists. A failed render is shown in Full matches → Failed from the sources'
`long_error`, with Try again re-queuing the same ordered group.

## Constraints

- Windows, the existing stack: Python 3.10, FastAPI, SQLite, pywebview, PyAV/OpenCV, ffmpeg with
  the NVENC fallback chain, PyInstaller exe. No new dependencies.
- Shorts stay ≤ 30 s (global rule from Phase 2).
- All 190 existing tests keep passing; new behaviour gets tests in the same style (fixtures are real
  frames).
- SQLite reuses ids: anything cached per video keys on created/rev as in Phase 2.

## Left to the builder

- Exact template crop, search region and match threshold for the timer box (tune on the user's 3
  remaining recordings).
- ffmpeg graph details for the fade (`fade`/`afade` on the intro tail and first part head, or
  `xfade` through black), as long as audio and picture stay in sync and the mixing-off graph for
  Shorts is byte-identical to today.
- Endpoint names for Make matches and the Full matches listing; reuse `/api/matches` shapes where
  they fit.
- Visual details of the YouTube-style grid and the editor beyond the approved mockup.
