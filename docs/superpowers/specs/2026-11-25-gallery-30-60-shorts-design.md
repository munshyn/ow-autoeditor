# Phase 1: clip gallery and 30–60 s one-hero Shorts

Date: 2026-11-25. Status: waiting for approval. Long-form video moves to Phase 2
(`2026-11-25-long-form-design.md`), together with everything for the 2026 Overwatch UI.

## Why

The user has an old collection of instant-replay clips (old Overwatch UI) and wants Shorts that
are long enough to perform: 30 to 60 seconds, one hero each. They also want to choose which clips
get edited, instead of the app making a Short from every clip automatically.

## Decided with the user

- **Length.** Every Short is at least 30 s and at most 60 s long.
- **Gallery.** A new page lists every unedited clip. The user ticks clips and presses
  **Make Shorts**.
- **Filling to 30 s.**
  - When a hero's highlights from the ticked clips add up to less than 30 s, the app adds
    highlights from other ticked clips of the same hero.
  - If that's still not enough, it adds the next unedited clip of that hero.
- **One hero per Short.** Clips are only ever combined with clips of the same hero.
- **Edited marks.** Clips used in a Short are marked **Edited**. Each card has a ⋯ menu with
  **Mark unedited** and **Delete**.
- **Clips with no highlight.** A ticked clip with no detected multi-kill or grapple kill (for
  example a funny clip) is skipped. It stays unedited, and the result says why.
- **The old Shorts.** The 28 Shorts in To review are deleted (sent to the Recycle Bin) and their
  clips are marked unedited again. The 1 uploaded Short is kept, and its clip stays Edited.
- **Clips with no recognised hero.** They show as "Hero not recognised" and can't be ticked until
  the user names the hero on the card.
- Only clips with the old UI are in scope. Detection stays as it is.

## Approaches

There is one sensible way to build this. Highlights are already stored per clip from analysis, so
the gallery and the Short builder can work from the database without reading the videos again.
- Re-analysing on every Make Shorts press would hit the HDD for nothing.
- Padding clips with extra footage to reach 30 s was ruled out by the user's "combine clips" rule.

## Design

### Pipeline change

- Start/Stop still analyses new recordings: kills, grapples, hero and highlights. It **no longer
  renders a Short by itself**. Shorts come only from the gallery.
- Recordings longer than 2.5 min (full matches) are analysed but hidden from the gallery until
  Phase 2.
- The old clip folder `E:/Husny/Captures/Videos/Overwatch 2` is added back to the watched folders.
  Settings currently lists only the Base Profile folder.

### Building Shorts (Make Shorts)

1. **Gather.** Take the ticked clips, ignoring any with no highlight. Group them by hero. For each
   clip, recompute its highlights from its stored events with the current highlight settings.
2. **Pack each hero group into Shorts.** Highlights go in recording order: clip date, then time
   within the clip.
   - Add highlights until the next one would push the Short past 60 s.
   - If the Short has 30 s or more at that point, close it and start a new one.
   - A single highlight longer than 60 s is trimmed to its last 60 s, as today.
3. **Top up a Short that's under 30 s.** Add the next unedited clips of the same hero that have
   highlights. "Next" means the clips recorded after the group's last clip, by date; then the ones
   before it.
4. **If a hero still can't reach 30 s,** nothing is rendered for those clips. They stay unedited,
   and the result says something like "Mercy: 14 s of highlights, not enough for a 30 s Short".
5. **Render** each Short with the existing 3-panel renderer, clips in order. Then mark every clip
   it used as Edited. Rendering runs in the background with the existing progress panel, and Stop
   cancels it.

### Gallery page

- A new **Clips** entry in the sidebar. It reuses the hero bar, plus the filters
  **Unedited / Edited / All**.
- Each clip card shows:
  - thumbnail, date and length;
  - hero, and highlights as "2 highlights · 18 s";
  - a "No highlight" badge where there are none;
  - an **Edited** badge, which links to the Short the clip went into.
- Clicking a card opens it in the custom player. A checkbox ticks it.
- A sticky bar shows "5 clips ticked · ~74 s of Widowmaker" with a **Make Shorts** button.
- **"Hero not recognised" cards** have no checkbox. Instead they show a **Name hero** picker, which
  uses the existing hero naming.
- **⋯ menu:**
  - **Mark unedited** (on Edited clips): the clip can be used again. Its existing Short isn't
    touched.
  - **Delete**: sends the recording to the Windows Recycle Bin and removes it from the gallery,
    after a confirmation that names the file.

### Statuses (my calls)

- **Rejecting a Short** frees its clips (they become unedited again). **Back to review** marks
  them Edited again.
- A Short can now come from several clips. Each highlight records its own source clip, so
  re-cutting, the audio check and the player marks use the right file. The video keeps a list of
  its source clips.
- Hero for the title template: the group's hero.

### Storage

- The edited state is derived: a clip counts as Edited if any Short in review or uploaded uses it.
  "Mark unedited" stores a per-clip override (`sources.unmarked_at`, newer than the Short) rather
  than editing the Short.
- `videos.sources` (a JSON list of source ids) and `source_id` on each highlight are added through
  `MIGRATIONS`. Old Shorts get filled in from their single `source_id`.

## Left to the builder

- Exact card layout and thumbnail generation for clips: one frame per clip, cached in
  `data/thumbs`, made on first view.
- Whether "Name hero" reuses the Settings hero dialog or an inline picker.
