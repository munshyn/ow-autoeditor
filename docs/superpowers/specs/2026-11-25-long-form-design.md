# Phase 2: long videos from full matches: design

Date: 2026-11-25, revised 2026-11-27 (twice). Status: approved 2026-11-27.

## Why

From now on the user will mostly record whole Overwatch 2 matches, not instant replays. Each match
should become a long YouTube video with the dead time cut out, with a thumbnail in the style of
popular Overwatch channels, and with its own Shorts that point viewers to the full match. Today the
app treats a full match like a clip: it looks for one Short's worth of highlights and ignores the
rest. Overwatch also changed its UI, so kills are no longer found in new recordings.

Everything built so far (Clips, Shorts, Compilation, To review, Uploaded) keeps working. Instant
replays may still be used.

## Goals

- A full-match recording becomes a long video: 1080p, landscape, dead time cut, no music, game
  audio plus voices.
- The match's highlights (multi-kill or grapple kill, same rules as today) can be made into
  vertical Shorts in the existing 3-panel layout, linked to the match, when the user asks.
- Every Short, old flow and new, is at most 30 s. Most viewers leave before 30 s.
- Each long video gets 4 automatic thumbnail suggestions in the reference style; the user picks one
  (and can tweak its text), and it is uploaded with the video.
- A new **Library → Matches** page holds everything about each match.
- Kills are detected again on recordings made with the 2026 Overwatch UI.

## Non-goals

- No full timeline editor. Review offers only "put this cut back" plus re-render.
- No hero filter on the Matches page. The user switches heroes mid-match. (The app still works out
  the most-played hero, only to suggest thumbnail art and fill titles; the user can change it.)
- Nothing paid by default. Thumbnails, OCR and background removal run on the PC, offline. Claude
  titles stay optional and off.
- Removing or changing the current clip flow.

## Anti-goals (a failure even if it technically works)

- Cutting gameplay or conversation the user wanted kept. A long video full of jump-cuts mid-fight is
  worse than one with some dead time left in.
- Uploading a Short that points to a long video that isn't public yet.
- Deleting a match recording while its Shorts can still need re-cutting.
- Thumbnails that look generated: stretched art, halo edges around the cut-out, unreadable text.
- Reading or re-encoding more of the HDD than needed. No return of the disk spikes fixed earlier.

## Constraints and facts found

- **Where the recordings are.** Full matches are saved to `E:/Husny/Captures/Videos/Overwatch`. The
  app watches `.../Overwatch 2`, so it lists the 7 matches of 2026-11-25 at a path that no longer
  exists and has not seen the 4 matches of 2026-11-26.
- **Telling matches from clips.** Instant replays are at most 2.0 min; full matches run 2.8 to 11.4
  min. Rule: longer than `long_form.min_minutes` (default 2.5) is a match. Today this is the fixed
  constant `FULL_MATCH_S = 150` in `pipeline.py`; it becomes the setting.
- **The 2026 kill feed broke kill detection.** Entries are now coloured name boxes with hero
  portraits: blue for your team, red for the enemy. The old `LAGGERW` template matches nothing, so
  all 7 matches show 0 kills, while grapples are still found. A kill shows as a blue box on the left
  with a red victim box on the right; examples at 95, 99 and 103 s of
  `Overwatch 2 2026.11.25 - 00.16.00.02.mp4`.
- **Two audio tracks.** The 2026-11-25 recordings carry two audio tracks, very likely game and mic.
  The renderer only uses the first today. Check the 2026-11-26 files too.
- **What the app already has that Phase 2 reuses:**
  - `render_compilation` makes a 1080p60 video from many (source, start, end) pieces in one ffmpeg
    run, with the encoder fallback chain, gap-safe audio, fades at joins and Stop making.
  - Statuses `library → review → uploading → uploaded / failed`, the ⋯ menus, the `ask()` confirm
    window, the shared toolbar (`setToolbar`, `segctl`, `dropdown`, sort), the viewer, the Uploaded
    list, the Processing and Re-rendering boxes.
  - `recycle_source` and the "Delete related original videos" prompt.
  - Hero detection from the ability bar (`heroes.identify`, `BAR`).
- **YouTube.**
  - Custom thumbnails (`thumbnails.set`) work with the current `youtube.upload` scope, but only on a
    phone-verified channel. If it fails, the video still counts as uploaded and the card says
    "thumbnail not set" with Retry. (Since 2026-11-03 the API also takes custom thumbnails for
    Shorts; not used in this phase.)
  - **Related video can't be set by the app** (checked 2026-11-27). The Data API's `videos`
    resource has no property for a Short's Related video, and no method sets one; only YouTube
    Studio or the YouTube app can. Links in Shorts descriptions and comments aren't clickable.
  - So no comments are posted, no extra sign-in is needed, and the scope stays `youtube.upload`.
  - About 10,000 quota units a day: an upload about 1,600, a thumbnail 50. Roughly 6 uploads a day,
    so a match plus its Shorts may take two days. "Quota used up, try tomorrow" is shown clearly.
- **Disk.** Recordings live on a 5,400 rpm HDD; a match is 0.2 to 1.5 GB. Analysis reads each file
  once; the long render reads each kept stretch once.

## Approaches considered

For the cuts (decided earlier):

1. **HUD-based cuts (picked).** Keep every stretch where the player's HUD is on screen; cut death,
   killcam, respawn wait, hero select, spectating, round breaks and end screens. Pad kept stretches
   by about 1 s. Walking back from spawn stays in, so talk between fights isn't lost. Automatic.
2. HUD plus activity: also cut quiet stretches. Tighter, but risks cutting conversation. Rejected.
3. Suggest, then approve every cut before rendering. Too slow per match; declined. A light version
   lives on in review (put a cut back, re-render).

For the hero art in thumbnails (decided 2026-11-27):

1. **The user's own folder (picked).** The user drops hero or skin images in a folder. They choose
   skins (so "new skin" thumbnails are possible) and nothing depends on a website.
2. Auto-download official art. Less work, but default skins only, and breaks when the site changes.
3. Gameplay frames only. Recordings are first-person, so no character, which misses the style.

For the window (my call): one **Matches** page under Library with a card per match, rather than a
separate group of tabs. It matches the Library redesign, and long uploads join the existing
Uploaded page instead of a second one.

## Design

### 1. Recordings: watch folder and moved files

- Add `E:/Husny/Captures/Videos/Overwatch` to `watch_folders` (the user can change it in Settings).
- **Moved files keep their record.** When the scan finds a new file whose name and size match a
  source whose path is gone, it updates that source's path instead of adding a new one. This fixes
  the 7 matches now and future folder moves.
- Matches that were analysed with the old feed (0 kills, `no_highlight`) are queued again after the
  kill-feed update (a one-time migration: re-queue sources longer than `min_minutes`).

### 2. Kill feed for the 2026 UI

- Add a second name template for the new feed, cut from the example frames above. Keep the old
  template for older recordings and try both; each recording keeps whichever matches.
- Kill vs death keeps the rule: LAGGERW on the left of an entry is a kill, on the right (victim side)
  a death. In the new feed the box colour backs it up: a red box opposite LAGGERW is a kill.
- Re-tune `FEED`, `VICTIM_X` and `VICTIM_EDGE_X`. The entry tracker and confirmation rules stay.
- This also fixes Shorts from any new instant replay.
- **Done when:** the 11 matches report kills, the 3 example kills are found within 1 s, and a few
  old clips give the same counts as before.

### 3. Analysis of a match

The existing single pass also records:

- **`hud`**: one sample every 0.5 s, whether the ability bar is present (the white-icon test hero
  detection uses in `heroes.crop` / `BAR`). Check first that `BAR` still covers the abilities in the
  2026 UI. Check on the matches that the bar is gone during killcam, spectating and the death screen;
  if the killcam shows the killer's HUD, also treat the "KILLCAM" banner as "no HUD".
- **`heroes`**: the hero for each HUD stretch, from the samples already taken. The most-played hero
  (by HUD time) is the match's main hero.
- **`chat`**: text-chat lines read from the chat box (bottom left) with local OCR, at most one read
  per second while the chat box is visible, with the time and colour (team or match chat). Only
  lines from other players are kept; duplicates are merged. Used for thumbnail suggestions.
- **`map`** (nice to have): the map name read once from the loading or hero-select screen. Used in
  titles. If it isn't found, titles skip it.

`events` (JSON on the source) gains `kind: "match"`, `hud`, `heroes`, `chat` and `map`.

### 4. Cut list

- Kept stretches are the HUD stretches padded by 1.0 s.
- No-HUD gaps shorter than 3 s are not cut (flashes, ults, menus).
- A kept stretch shorter than 4 s is dropped, unless a kill or grapple happens in it.
- Every kill, death and grapple is forced into a kept stretch, from 3 s before to 2 s after.
- The cut list is stored on the long video, so review can show it and re-render from it.

### 5. Which matches go together

One recording becomes one long video. A match whose cut length is under 5 minutes joins the next
recording if that one started within 15 minutes of this one ending. Both numbers are settings.

### 6. Rendering the long video

- Reuse `render_compilation`: the kept stretches are its pieces. Extend it with:
  - both audio tracks mixed (`amix`, no normalising down) before the gap-safe resample and loudness
    pass, when the source has two tracks;
  - an 80 ms audio fade at each cut (it already fades at joins).
- If many `-ss` inputs turn out slow on the HDD, switch to one input with a `trim` per stretch. The
  builder picks by measured speed; cuts must be frame-accurate.
- Output: `long_<id>_<stamp>.mp4` in a new folder, `E:/Husny/Youtube/Full matches` (a setting).
  The long video is made automatically once analysis finishes. It shares the "making" slot with Make Shorts and Compile; Processing shows
  "Making long video (n/m)".

### 7. Thumbnails

**Hero art folder** (setting `thumbnails.art_folder`, default `E:/Husny/Youtube/Hero art`):

- Images named after the hero, optionally with a skin: `Widowmaker.png`, `Widowmaker - Talon.png`,
  or in a subfolder `Widowmaker/`. Matching ignores case, spaces and punctuation, like hero names.
- Images with transparency are used as they are. Others get their background removed once by a
  small local model (rembg, downloaded on first use, about 170 MB) and the cut-out is cached in
  `data/art_cache`. If the model isn't available, the image is used with a soft vignette.
- No rank emblem: the user mostly plays unranked.
- An empty folder isn't an error: suggestions then use a gameplay frame instead of art, and the
  Matches page says "Add hero art to <folder> for character thumbnails".

**What a thumbnail is made of** (1280×720 JPEG under 2 MB, made with Pillow, no AI):

- Background: a bright radial burst in one of a few palettes (purple, gold, red, blue), or a
  colour-graded, blurred frame from the biggest highlight.
- The hero cut-out, large, right or centre, cropped at the chest or waist, with a thin dark outline
  so it lifts off the background.
- One or two of:
  - **chat bar**: a dark translucent box along the bottom, a small orange (enemy) or blue (team)
    diamond, then `[Name]: text` in large white type;
  - **headline**: 1 to 3 words in a heavy italic condensed font, yellow-to-orange with a dark
    outline, top left (`LOCKED IN`, `1V5`, `TOO EASY`, `NEW SKIN`);
  - **stat card**: a dark panel with one big number from the match (`21 FINAL BLOWS`, `41-8`).
- Font: a free heavy condensed font (OFL licence) bundled in `assets/fonts`, falling back to Impact.

**Suggestions:**

- After the long video renders, the app makes 4 suggestions that differ in layout and content:
  1. chat bar alone, hero large;
  2. headline + stat card;
  3. chat bar + stat card;
  4. big headline alone, hero centred.
  Each uses the main hero's art (a different image or palette each, when there are several).
- Text comes from: the best chat line (enemy chat first, then longest, profanity masked with `****`
  as in the references); headlines from a small editable bank; stats from detected kills and deaths.
- On the match card the user clicks one to choose it. "Edit" opens a small form (hero art, chat
  line, headline, stat, palette) with a live preview; "More suggestions" makes 4 new ones. The
  chosen one is saved as `thumb_<id>.jpg` next to the video and becomes its thumbnail in the app.
- It is uploaded with `thumbnails.set` right after the video upload.

### 8. Shorts from a match

- The match's highlights go through the existing Short planner (`shortplan`), so every Short is
  at most 30 s and one hero (section 14): highlights of the same hero in that match are combined
  in order while they fit. They use the existing layout and renderer, cut from the source
  recording, not the long video.
- They are made only when the user presses **Make Shorts** on the match card. The button opens the
  match's highlights as a ticked list (like Clips), so the user can leave some out.
- **My call:** these Shorts mix both audio tracks; the old clip Shorts stay as they are.
- They are ordinary Library Shorts with `parent_id` set to the long video. No new status:
  - they appear in Library → Shorts as usual (badge "From a match") and inside their match card;
  - **Add to review** is greyed out with "Waiting for the full match to be public" until the long
    video is uploaded as Public;
  - if the long video is deleted, they become ordinary Shorts with no link.
- On upload, the description gets "Full match: https://youtu.be/<id>" (shown as text, not a link).
- **Related video, one step for the user.** After a match Short is uploaded, its row on the
  Uploaded page shows **Link full match**: it copies the full match's link and opens that Short's
  edit page in YouTube Studio (`https://studio.youtube.com/video/<short id>/edit`), where the user
  pastes it into Related video and saves. The user then ticks **Done**, and the button goes away.
  Until then the row shows a small "Related video not set" note.

### 9. Titles

- Long videos get their own templates in Settings, in the style of the reference channels:
  `How my {hero} {verb} a whole lobby | Overwatch`, `{kills} kills on {hero} | {map} | Overwatch 2`,
  `POV: You DESTROY a full lobby on {hero}... | Overwatch`.
  Placeholders: `{hero}`, `{kills}`, `{deaths}`, `{map}`, `{date}`, `{matches}`. No rank (unranked). A template
  whose placeholder is unknown is skipped, as for Shorts.
- The default description has chapter timestamps for each highlight in the cut video's timeline.
- With the Claude provider on, Claude also gets the chat lines and the map, which suits story titles
  best. It stays optional and off.
- Shorts from a match use the Short templates with the hero of their stretch.

### 10. The app window

**Library → Matches**, after Compilation. Title row: `Matches  [Latest ▾]`. Toolbar:
`[All 11 | To upload 8 | Uploaded 3]`.

Each match is a card (newest first):

```
┌───────────────────────────────────────────────────────────────────────┐
│ [ 16:9 player of the long video; scrubber marks kills/deaths/cuts ]   │
│ Title [_____________________________________]   Privacy [Public ▾]   │
│ 26 Nov · 11:24 → 7:02 after cuts · 9 kills · Widowmaker, Ashe         │
│ Thumbnail   [A ✓] [B] [C] [D]   Edit · More suggestions               │
│ ▸ Cuts (14)   0:41–1:12 death/killcam  [Put back]  …   [Re-render]    │
│ Shorts from this match (3)   [tile] [tile] [tile]     [Make Shorts]   │
│                                          ⋯   [Upload to YouTube]      │
└───────────────────────────────────────────────────────────────────────┘
```

- A match still being analysed or rendered shows its progress in the card instead of the player.
- A match with no long video yet (failed, or analysed before the update) has **Make long video**.
- ⋯ menu: Open file location, Delete long video, Delete original recording (see 11).
- **Upload** uses the existing upload window. Uploaded long videos also appear on the existing
  **Uploaded** page, which gains a `[All | Videos | Shorts]` filter; their rows link to
  `youtu.be/<id>` instead of `/shorts/`.
- Long videos don't go to To review; the Matches card is their review.

### 11. Cleaning up the match recording

The current rule (send originals to the Recycle Bin after an upload or compile) does not apply to
match recordings, because every Short of the match is cut from it.

- After the long video **and** all its Shorts are uploaded or deleted, the card shows "All done.
  Delete the original recording (1.4 GB)?" using the existing confirm window.
- **Delete original recording** in ⋯ is always there; the confirm says which Shorts can no longer be
  re-cut.

### 12. Storage

- `sources.events`: `kind`, `hud`, `heroes`, `chat`, `map`.
- `videos`: `kind` "long" (the column exists); new columns `parent_id`, `parts` (JSON: sources and
  kept stretches), `related_done` (the user ticked Done for Related video), `thumb_choice` (JSON: the chosen suggestion's settings, so Edit can
  reopen it). All through the existing `MIGRATIONS` list.

### 13. Settings

A **Long videos** group:

- "Count as a full match if longer than __ min";
- "Join short matches under __ min";
- "Padding around kept parts __ s";
- Full matches folder;
- Hero art folder, headline bank;
- Long title templates;

### 14. Short length: 30 s at most (all Shorts)

Applies to the old clip flow too.

- `short.max_seconds` becomes 30 (was 60) and `short.min_seconds` goes away as a hard rule (was 30).
- The planner still groups one hero's highlights in recording order, adding the next highlight only
  while the total stays at or under 30 s. A single highlight on its own is a fine Short. **My call:**
  a highlight longer than 30 s is trimmed from the front (the lead-up), keeping the kills.
- The To review editor warns over 30 s instead of "under 30 / over 60"; Re-render no longer warns
  about being short.
- Shorts already made stay as they are.
- The Settings fields for Short length show the new values.

## Left to the builder

- The exact ffmpeg approach for many kept stretches (section 6), chosen by speed on the HDD.
- Thresholds in sections 4 and 5, tuned on the 11 matches.
- The OCR library (a small offline one such as RapidOCR) and the chat-box region in the 2026 UI.
  Check on the matches that chat is visible in the recordings; if it isn't, chat lines are typed in
  Edit instead.
- Exact palettes, outline widths and type sizes, checked side by side against the reference images.
- Which free font to bundle.

## Order of work

1. Short length to 30 s (section 14). Watch folder and moved-file relinking (section 1). Then the new kill feed (section 2): it
   unblocks everything else and fixes new instant replays.
2. HUD timeline, heroes per stretch and the cut list (sections 3 and 4), checked on the 11 matches.
3. Long render with mixed audio (section 6).
4. Storage, Shorts from a match, Add-to-review lock (sections 8 and 12).
5. Matches page, Uploaded filter, titles, settings, cleanup (sections 9, 10, 11, 13).
6. Thumbnails: art folder, compositor, suggestions, edit form, upload (section 7). Chat OCR and map
   reading last; thumbnails work without them.
7. YouTube: the full-match line in Short descriptions, Link full match, thumbnail upload and
   quota messages.
8. Rebuild the exe and check it in the user's window.
