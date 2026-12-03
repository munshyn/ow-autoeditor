# Shorts library, To review, Compilation, confirm modal: design

Date: 2026-11-26. Status: waiting for approval.

## Why

The user wants the app to be a place to rewatch their gameplay for fun, not only a pipeline to
YouTube:

- made Shorts are kept in a library you browse like YouTube Shorts;
- only the ones picked for YouTube go to a review queue;
- clips can be thrown together into a quick 16:9 compilation.

The originals are cleaned up once they have served their purpose.

## Decided with the user

- **Make Shorts** puts a new Short in **Library → Shorts** only. The ⋯ menu there has **Add to
  review**, which puts it in **To review**.
- **Library → Shorts** shows every Short. Shorts in review or uploaded carry a badge; uploaded ones
  link to YouTube.
- **To review** (under the Shorts heading) is today's Edited page:
  - player and facts;
  - Adjust cut points (re-order, remove);
  - Fix audio sync;
  - Upload to YouTube.
- **After a successful upload**, the Short's original clips go to the **Recycle Bin**.
- **Compile video** is a new button in the Clips selection bar:
  - It takes the last 30 s of each ticked clip (the whole clip if it's shorter), oldest first, up
    to 5 minutes. That's at most 10 clips; the rest stay ticked and untouched.
  - The result is 1920×1080 with game audio.
  - Once it has rendered, the clips it used go to the **Recycle Bin**.
  - The result appears under **Library → Compilation**, a simple page for watching.
- **One confirm window** for the whole app (delete, upload, re-render, stop, compile, and so on)
  replaces the browser's plain `confirm()` pop-ups.

## Approaches

There is one sensible way to build this; it extends what's there.

- A Short's place is its `status`: `library`, `review`, `uploading`, `uploaded` or `failed`.
  Compilations are videos with `kind = "compilation"` and status `compilation`.
- Keeping a separate "in library" flag was considered. It's redundant, because every Short is in
  the library.

## Design

### Statuses and storage

- New Shorts get status `library`.
- **Add to review** changes it to `review`; **Remove from review** in the To review card's ⋯ menu
  changes it back.
- Uploads go `review → uploading → uploaded`, as today.
- The 11 Shorts in Edited today become `library`. The 1 uploaded Short stays uploaded.
- A clip counts as **Edited** while any Short using it is `library`, `review`, `uploading`,
  `uploaded` or `failed`.
- Shorts stay in the Edited folder (`E:/Husny/Youtube/Edited`) and move to Uploaded after upload,
  as today.
- Compilations go to a new folder, `E:/Husny/Youtube/Compilations`, which can be changed in
  Settings.

### Deleting

| What | Where | Effect |
|---|---|---|
| A Short | Library ⋯ → **Delete** | File and thumbnail go to the Recycle Bin, the record is removed, its clips become unedited |
| A compilation | Compilation ⋯ → **Delete** | File goes to the Recycle Bin |
| Clips after an upload | automatic | Every source clip of the uploaded Short goes to the Recycle Bin, and is gone from Clips |
| Clips after a compilation | automatic | The clips it used go to the Recycle Bin |

**My call:** if a clip that's about to be deleted is also used by another Short in the library, it
is deleted anyway. That other Short keeps playing, but can no longer be re-cut. The confirm window
says so before an upload or compile.

### Compile video

- The clips are put in recording order, and the oldest are taken while the total stays within 5
  minutes. Each piece is `max(0, duration − 30)` to `duration`.
- **Rendering:** one ffmpeg run, the same encoder chain as Shorts (HEVC on the GPU, with fallbacks),
  1920×1080 at 60 fps. It uses the gap-safe audio handling and a short audio fade at each join. It
  is cancellable with **Stop making**.
- It shares the "making" slot with Make Shorts, so only one runs at a time. Progress shows in the
  Processing panel: "Making compilation".
- **Title:** "Compilation · 26 Nov 2026 · 10 clips". It can be renamed in the viewer.

### Library → Shorts (YouTube Shorts style)

- **Grid:** a grid of 9:16 tiles with the thumbnail, the hero, the length and a status badge (In
  review / Uploaded). Hovering plays it muted. The hero filter bar stays.
- **Viewer:** clicking a tile opens a full-height viewer on a dark backdrop.
  - The vertical video plays with sound.
  - The title and hero are on the bottom left.
  - Up/down buttons, the mouse wheel and the arrow keys move to the previous or next Short.
  - Esc closes it.
  - The ⋯ menu has Add to review (or Open in To review), Delete, and the YouTube link if uploaded.

### Library → Compilation

- A simple grid of 16:9 cards: thumbnail, title, length, number of clips and date.
- Clicking one plays it in the custom player, large.
- The ⋯ menu has Rename and Delete.

### Confirm window

`ask({title, body, confirm, danger, cancel})` returns a promise of true/false.

- It's a `<dialog>` in the app's style, like the upload window.
- Enter confirms; Esc or Cancel closes it.
- Destructive actions use a red confirm button.
- It replaces every `confirm()`:
  - delete clip, bulk delete, delete Short, delete compilation;
  - Mark unedited;
  - re-render with removed clips or under 30 s;
  - Stop making;
  - forget hero, reset templates, sign out of YouTube;
  - leave Settings unsaved;
  - compile, which names the clips that will be deleted.
- Approve and upload keeps its own window. The upload window's button becomes the final step:
  before uploading it asks "Upload as Public? The N original clips go to the Recycle Bin once it's
  up."

### Sidebar

- **Library:** Clips, Shorts, Compilation.
- **Shorts:** To review, Uploading, Uploaded, Failed.

## Left to the builder

- The tile and viewer styling, keeping the unslop look: graphite, the orange accent only for the
  main action.
- Thumbnail for compilations: a frame from 3 s in.
