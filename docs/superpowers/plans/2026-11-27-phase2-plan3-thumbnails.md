# Phase 2, Plan 3: thumbnails, chat lines, map names Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every long video gets 4 thumbnail suggestions in the reference style (hero art from the user's folder, chat bar, headline, stat card); the user picks or edits one on the match card and it is uploaded with the video. Chat lines and the map name are read from the recording to feed thumbnails and titles.

**Architecture:** Two new pure-ish modules: `owae/art.py` (find hero images in the art folder, make cut-outs, cache) and `owae/thumbs.py` (compose a 1280×720 thumbnail from a spec, and build 4 suggestion specs). `owae/ocr.py` wraps Windows' built-in OCR engine (offline, no model download). The analyzer keeps changed chat-box crops during its single pass; the pipeline OCRs them afterwards and reads the map name from the death-screen scoreboard. The app gets thumbnail endpoints, the match card a Thumbnail row and Edit dialog, and upload calls `thumbnails.set`.

**Tech Stack:** Python 3.10 (`.venv`), Pillow (new), `winrt-*` Windows OCR bindings (new), optional `rembg` (new, only with the user's yes), OpenCV, FastAPI, single-file UI, pytest (`.venv/Scripts/python -m pytest -q`, 141 passing at start).

**Spec:** `docs/superpowers/specs/2026-11-25-long-form-design.md` section 7 (thumbnails), section 3 (`chat`, `map`), section 9 (`{map}` in titles), the thumbnail line of section 13 (art folder, headline bank). Plans 1–2 are done; their results are at the end of their plan files.

**Not a git repo:** where a task would commit, run the whole suite instead and keep it green.

## Global Constraints

- Nothing paid and nothing online: thumbnails are made with Pillow; OCR is Windows' own engine; background removal only runs locally, and only if `rembg` is installed.
- **Installing packages downloads files:** ask the user before each `pip install` (Pillow and the winrt OCR bindings in Task 1/7; rembg in Task 9 is optional), stating the package names and rough size.
- Thumbnail: 1280×720 JPEG under 2 MB. No rank emblem.
- Hero art folder: setting `thumbnails.art_folder`, default `E:/Husny/Youtube/Hero art`. File names `Widowmaker.png`, `Widowmaker - Talon.png`, or a subfolder `Widowmaker/`; matching ignores case, spaces and punctuation. Images with transparency are used as they are; others get their background removed by rembg when installed, else a soft vignette. Cut-outs are cached in `data/art_cache`.
- An empty art folder is not an error: suggestions use a frame from the biggest highlight instead of art, and the card says "Add hero art to <folder> for character thumbnails".
- 4 suggestions per long video, in this order: (1) chat bar alone, hero large; (2) headline + stat card; (3) chat bar + stat card; (4) big headline alone, hero centred. Each uses the main hero's art (a different image or palette each when there are several).
- Chat bar: dark translucent box along the bottom, a small diamond (orange = enemy chat, blue = team chat), then `[Name]: text` in large white type. Profanity masked with `****`.
- Headline: 1–3 words, heavy italic condensed (Impact, sheared), yellow-to-orange, dark outline, top left. Editable bank, default `LOCKED IN`, `1V5`, `TOO EASY`, `NEW SKIN`, `CLEAN`, `UNSTOPPABLE`.
- Stat card: dark panel with one big number and a label (`19 FINAL BLOWS`, `19-3`).
- The chosen thumbnail is saved as `thumb_<id>.jpg` next to the long video, becomes its thumbnail in the app, and is uploaded right after the video with `thumbnails.set` (current `youtube.upload` scope). A failure doesn't fail the upload: the card says "Thumbnail not set" with Retry.
- Chat reading costs no extra pass over the file: crops are kept during analysis (only when the chat box changed, at most one per second) and read afterwards.
- The map name is read from at most 3 single frames per match (the death-screen scoreboard), matched against a known map list; unknown → None, and `{map}` titles are skipped.

## Facts measured for this plan (2026-11-27)

- Pillow, rembg and any OCR package are **not** installed. Windows OCR (`Windows.Media.Ocr`) is available with `en-GB` and `en-US`.
- Fonts available: `C:/Windows/Fonts/impact.ttf`, `segoeuib.ttf`, `bahnschrift.ttf`, `ariblk.ttf`. **My call:** use Impact (headline, stat numbers) and Segoe UI Bold (chat, stat label) instead of bundling a font: no download, and the spec allows Impact as the fallback.
- Chat in the 2026 UI sits at the bottom centre: about y 985–1060, x 740–1180 at 1080p; lines look like `[DRACULAINE (ANA)] Getting drowsy?` (enemy, red) or `[SAMMARIABAE (JETPACK CAT)] (happy meows)` (team, cyan); system lines start with `[ATHENA]` (white). Fixtures: `tests/fixtures/feed2026_200.jpg` (enemy line + system line), `feed2026_99.jpg` (team line).
- The death-screen scoreboard shows `ESCORT | WATCHPOINT: GIBRALTAR` across its top (fixture `tests/fixtures/feed2026_death.jpg`, 146.5 s of the 25 Nov 00:16 match).
- The death screen also shows a FINAL BLOWS card; the app's own kill count (kill-feed entries with the player as killer) is the same number, so stats come from `events.kills`.
- The user's art folder doesn't exist yet; every test uses generated images.

## Review Focus

1. A hero name with punctuation or a skin with spaces (`Soldier: 76 - Daybreak.png`, `D.Va/`) must still match; an image without transparency and no rembg must not leave a hard rectangle. Tests in Task 1.
2. Very long chat lines and headlines must shrink or wrap to fit, never run off the 1280×720 canvas. Test in Task 2.
3. A long video with no chat, no art and 0 kills must still get 4 valid suggestions (frame background, headline, "FULL MATCH" stat fallback). Test in Task 3.
4. Choosing a thumbnail while the video is uploading or uploaded: allowed before upload; after upload, choosing re-sends it with Retry semantics (same endpoint). Thumbnail upload failure must leave the video `uploaded`. Tests in Task 5.
5. OCR unavailable (bindings missing, or not Windows): analysis still succeeds with `chat: []` and `map: None`. Test in Task 7.

---

### Task 1: Pillow and the hero art library

**Files:**
- Modify: `requirements.txt` (add `Pillow`), `build_exe.py` (nothing needed for Pillow; check the build still runs), `config.yaml` (`thumbnails:` block)
- Create: `owae/art.py`
- Test: `tests/test_art.py`

**Interfaces:**
- Produces:

```python
@dataclass
class ArtImage:
    path: Path
    hero: str          # the hero it belongs to (as given)
    skin: str          # "" or the part after " - " / the file stem inside a hero subfolder

def norm(name: str) -> str:                       # "Soldier: 76" -> "soldier76", "D.Va" -> "dva"
def find_art(hero: str, folder: str | Path) -> list[ArtImage]:   # sorted by path; [] if folder missing
def cutout(img: ArtImage, cache: Path) -> "PIL.Image.Image":     # RGBA, trimmed to its visible pixels
```

  `cutout`: images with a real alpha channel (any pixel alpha < 250) are used as they are; else rembg (`from rembg import remove`, imported lazily; ImportError → skip) on the image; else an elliptical feathered alpha (centre-weighted vignette). The result is trimmed to the alpha bounding box and cached as `cache/<sha1 of path+mtime>.png`.
- `config.yaml`: `thumbnails: {art_folder: "E:/Husny/Youtube/Hero art", headlines: [LOCKED IN, 1V5, TOO EASY, NEW SKIN, CLEAN, UNSTOPPABLE]}`.

- [ ] **Step 1: Ask the user** to install Pillow (`pip install Pillow`, about 3 MB). On yes: `.venv/Scripts/python -m pip install Pillow` and add it to `requirements.txt`.
- [ ] **Step 2: Write the failing tests**

```python
from PIL import Image
from owae.art import cutout, find_art, norm

def _png(p, rgba=True, size=(200, 400)):
    p.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGBA" if rgba else "RGB", size, (0, 0, 0, 0) if rgba else (40, 80, 160))
    if rgba:
        im.paste((220, 60, 60, 255), (50, 50, 150, 350))
    im.save(p)
    return p

def test_norm():
    assert [norm("Soldier: 76"), norm("D.Va"), norm("Lúcio")] == ["soldier76", "dva", "lucio"]

def test_find_art_by_file_and_folder(tmp_path):
    _png(tmp_path / "Widowmaker.png"); _png(tmp_path / "widowmaker - Talon.png")
    _png(tmp_path / "D.Va" / "Nano Cola.png"); _png(tmp_path / "Ashe.png")
    w = find_art("Widowmaker", tmp_path)
    assert sorted(a.skin for a in w) == ["", "Talon"]
    assert [a.skin for a in find_art("D.Va", tmp_path)] == ["Nano Cola"]
    assert find_art("Mercy", tmp_path) == [] and find_art("Mercy", tmp_path / "missing") == []

def test_cutout_keeps_alpha_and_trims(tmp_path):
    _png(tmp_path / "Ashe.png")
    im = cutout(find_art("Ashe", tmp_path)[0], tmp_path / "cache")
    assert im.mode == "RGBA" and im.size == (100, 300)

def test_cutout_without_alpha_has_soft_edges(tmp_path, monkeypatch):
    import builtins
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", lambda n, *a, **k: (_ for _ in ()).throw(ImportError()) if n == "rembg" else real(n, *a, **k))
    _png(tmp_path / "Mei.png", rgba=False)
    im = cutout(find_art("Mei", tmp_path)[0], tmp_path / "cache")
    assert im.getpixel((0, 0))[3] == 0 and im.getpixel((im.width // 2, im.height // 2))[3] == 255
```

- [ ] **Step 3: Run to see them fail** — Expected: `ModuleNotFoundError: owae.art`.
- [ ] **Step 4: Implement** `owae/art.py` (normalise with `unicodedata` NFKD + keep `[a-z0-9]`).
- [ ] **Step 5: Run the suite** — Expected: all pass.

---

### Task 2: The compositor

**Files:**
- Create: `owae/thumbs.py` (compose part)
- Test: `tests/test_thumbs.py`

**Interfaces:**
- Produces:

```python
PALETTES = {"purple": ((88, 38, 168), (230, 120, 255)), "gold": ((150, 90, 10), (255, 214, 90)),
            "red": ((140, 20, 30), (255, 110, 80)), "blue": ((20, 60, 150), (90, 190, 255))}   # (outer, centre)

@dataclass
class ThumbSpec:
    layout: str                 # "chat" | "headline_stat" | "chat_stat" | "headline"
    palette: str = "purple"
    art: str | None = None      # path of the hero image (None: use the frame)
    chat_name: str = ""
    chat_text: str = ""
    chat_team: bool = False     # True: blue diamond (team chat), False: orange (enemy)
    headline: str = ""
    stat_value: str = ""
    stat_label: str = ""
    frame: str | None = None    # a frame of the video, used as the background when there's no art

    def to_dict(self) -> dict: ...
    @staticmethod
    def from_dict(d: dict) -> "ThumbSpec": ...   # unknown keys ignored, bad layout -> "chat"

def compose(spec: ThumbSpec, cache: Path) -> "PIL.Image.Image":   # RGB 1280x720
def save_jpeg(img, path: Path) -> Path:                           # quality 90, lowered until < 2 MB
```

  Drawing order: background (radial burst in the palette with ~16 soft rays from the centre; or, with no art, the frame scaled to cover 1280×720, slightly blurred and colour-graded towards the palette) → hero cut-out (height 115 % of the canvas, cropped at the bottom; right-aligned with its centre at x≈820 for `chat`/`headline_stat`/`chat_stat`, centred at x≈640 for `headline`; 6 px dark outline from a dilated alpha) → elements per layout. Chat bar: rounded box `(40, 560)–(1240, 680)`, fill `(12, 12, 18, 200)`, 2 px border `(255, 255, 255, 60)`, a 22 px diamond at x 76, text Segoe UI Bold sized to fit (max 54 px, min 28 px; longer text is cut with "…"). Headline: Impact, max 190 px, sized to fit 760 px width, sheared −0.2 (italic), vertical gradient `(255, 236, 90)` → `(255, 140, 20)`, 10 px stroke `(20, 10, 0)`, at (40, 30). Stat card: rounded box `(40, 330)–(380, 520)` fill `(10, 12, 20, 210)`, value Impact sized to fit 300 px (max 130 px), label Segoe UI Bold 30 px uppercase under it; for `headline_stat` the card sits under the headline, for `chat_stat` at the top left.

- [ ] **Step 1: Write the failing tests**

```python
from PIL import Image
from owae.thumbs import ThumbSpec, compose, save_jpeg

def _art(tmp_path):
    p = tmp_path / "Ashe.png"
    im = Image.new("RGBA", (300, 600), (0, 0, 0, 0)); im.paste((240, 240, 240, 255), (60, 40, 240, 600)); im.save(p)
    return str(p)

def test_every_layout_is_1280x720(tmp_path):
    for lay in ("chat", "headline_stat", "chat_stat", "headline"):
        im = compose(ThumbSpec(layout=lay, art=_art(tmp_path), chat_name="Kenzo", chat_text="gg artemis",
                               headline="LOCKED IN", stat_value="19", stat_label="final blows"), tmp_path / "c")
        assert im.size == (1280, 720) and im.mode == "RGB"

def test_chat_bar_is_dark_at_the_bottom(tmp_path):
    im = compose(ThumbSpec(layout="chat", palette="gold", chat_name="Kenzo", chat_text="gg"), tmp_path / "c")
    r, g, b = im.getpixel((1180, 640))
    assert r + g + b < 200                               # the bar, not the bright gold background

def test_headline_is_yellow_orange(tmp_path):
    im = compose(ThumbSpec(layout="headline", palette="blue", headline="TOO EASY"), tmp_path / "c")
    px = [im.getpixel((x, y)) for x in range(60, 700, 8) for y in range(60, 200, 8)]
    assert any(r > 220 and 120 < g < 245 and b < 90 for r, g, b in px)

def test_long_text_stays_on_canvas(tmp_path):
    spec = ThumbSpec(layout="chat_stat", chat_name="AVERYLONGBATTLETAG", chat_text="w" * 300,
                     headline="UNSTOPPABLE MONSTER MODE", stat_value="1234567", stat_label="final blows")
    im = compose(spec, tmp_path / "c")
    assert im.size == (1280, 720)

def test_frame_background_without_art(tmp_path):
    f = tmp_path / "f.jpg"; Image.new("RGB", (1920, 1080), (10, 200, 10)).save(f)
    im = compose(ThumbSpec(layout="headline", headline="CLEAN", frame=str(f)), tmp_path / "c")
    assert im.getpixel((1200, 700))[1] > im.getpixel((1200, 700))[0]   # the green frame shows through

def test_jpeg_under_2mb(tmp_path):
    im = compose(ThumbSpec(layout="chat", art=_art(tmp_path), chat_text="hi"), tmp_path / "c")
    p = save_jpeg(im, tmp_path / "t.jpg")
    assert p.stat().st_size < 2_000_000
```

- [ ] **Step 2: Run to see them fail** — Expected: ImportError.
- [ ] **Step 3: Implement** `compose` and `save_jpeg`.
- [ ] **Step 4: Look at the result.** Write the 4 layouts with a generated art image to the scratchpad and view them next to the reference images the user shared (in the conversation): layout, contrast, outline, text weight. Adjust sizes/colours in `thumbs.py` only.
- [ ] **Step 5: Run the suite** — Expected: all pass.

---

### Task 3: Suggestions

**Files:**
- Modify: `owae/thumbs.py` (suggest part)
- Test: `tests/test_thumbs.py`

**Interfaces:**
- Produces:

```python
BAD_WORDS = ["fuck", "shit", "bitch", "cunt", "dick", "ass", "nigg", "fag", "retard", "whore"]   # masked as ****
def mask(text: str) -> str:                    # whole words containing a bad word -> "****"
def best_chat(chat: list[dict]) -> dict | None:  # chat items {"t","name","text","team"}; enemy first, then longest text (3..60 chars); None if none
def suggest_thumbs(info: dict, art: list[str], frame: str | None, headlines: list[str], seed: int) -> list[ThumbSpec]:
```

  `info` keys: `kills`, `deaths`, `chat` (list as above). Rules: always 4 specs in the fixed layout order; palettes rotate from `["purple", "gold", "red", "blue"]` starting at `seed % 4`; art rotates through `art` (None for all when `art` is empty, with `frame` set); headline = `headlines[(seed + i) % len]` (default bank when empty); stat = `(str(kills), "FINAL BLOWS")` when kills ≥ 1, `(f"{kills}-{deaths}", "K-D")` for the chat_stat layout when deaths ≥ 1, else `("FULL", "MATCH")`; chat from `best_chat` (masked); with no chat, the chat layouts become `headline_stat` / `headline` with the next headline so the 4 still differ.

- [ ] **Step 1: Write the failing tests**

```python
from owae.thumbs import best_chat, mask, suggest_thumbs

CHAT = [{"t": 10, "name": "ATHENA", "text": "Minor perk unlocked.", "team": True},
        {"t": 20, "name": "DRACULAINE", "text": "Getting drowsy?", "team": False},
        {"t": 30, "name": "SAMMARIABAE", "text": "(happy meows)", "team": True}]

def test_mask():
    assert mask("what the fuck dude") == "what the **** dude" and mask("classic") == "classic"

def test_best_chat_prefers_enemy():
    assert best_chat(CHAT)["name"] == "DRACULAINE" and best_chat([]) is None

def test_four_suggestions_in_order():
    s = suggest_thumbs({"kills": 19, "deaths": 3, "chat": CHAT}, ["a.png", "b.png"], None, [], seed=1)
    assert [x.layout for x in s] == ["chat", "headline_stat", "chat_stat", "headline"]
    assert s[0].chat_text == "Getting drowsy?" and not s[0].chat_team
    assert s[1].stat_value == "19" and s[2].stat_value == "19-3"
    assert len({x.palette for x in s}) == 4 and {x.art for x in s} == {"a.png", "b.png"}

def test_nothing_known_still_gives_four():
    s = suggest_thumbs({"kills": 0, "deaths": 0, "chat": []}, [], "f.jpg", [], seed=0)
    assert len(s) == 4 and all(x.frame == "f.jpg" and x.art is None for x in s)
    assert all(x.layout in ("headline_stat", "headline") for x in s) and len({(x.layout, x.headline) for x in s}) == 4
    assert s[1].stat_value == "FULL"
```

- [ ] **Step 2: Run to see them fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Run the suite.**

---

### Task 4: Storage, API, automatic suggestions, settings

**Files:**
- Modify: `owae/db.py` (migrations `thumb_options TEXT`, `thumb_choice TEXT`, `thumb_error TEXT`; JSON fields), `owae/pipeline.py` (`make_thumb_options`, call at the end of `_render_long` and `rerender_long`), `owae/web/app.py` (endpoints, settings), `config.yaml`
- Test: `tests/test_api.py`, `tests/test_pipeline.py`

**Interfaces:**
- Produces: `Pipeline.make_thumb_options(vid: int, seed: int | None = None) -> list[dict]` — main hero = the hero with most HUD time across the video's sources (as `_render_long` computes; factor it out as `_main_hero(group) -> str | None`), art = `[str(a.path) for a in find_art(hero, art_folder)]` when hero is known, frame = `extract_frame(video, t, data/thumbs/long_<id>_bg.jpg, 1920)` at the biggest highlight (reuse `_render_long`'s choice; factor out `_best_moment(vid) -> float`), chat = concatenated `events.chat` of the sources; stores `thumb_options = [spec.to_dict() ...]` and renders each to `data/thumbs/opt_<vid>_<i>.jpg`; seed defaults to the video id. Called at the end of `_render_long` (errors only logged).
- API:
  - `GET /api/videos/{vid}/thumbs` → `{"options": [spec dicts], "choice": spec dict | null, "art_folder": str, "art_count": int, "hero": str | null}`; creates options if missing.
  - `GET /media/thumbopt/{vid}/{i}` → the option JPEG.
  - `POST /api/videos/{vid}/thumbs/more` → new options with seed `+ 1000 * n` (n = how many times asked, stored implicitly by bumping a counter in `thumb_options` meta: store `{"seed": s, "items": [...]}`).
  - `POST /api/thumbs/preview` body `{"vid": int, "spec": dict}` → `image/jpeg` (rendered to a temp file).
  - `POST /api/videos/{vid}/thumb` body `{"spec": dict}` → renders to `<video folder>/thumb_<vid>.jpg` (next to the long video), sets `thumb` to it (so `/media/thumb/{vid}` and the card show it), stores `thumb_choice`, clears `thumb_error`; if the video is already uploaded, uploads the thumbnail now (Task 5's function) in a thread.
  - `GET /api/videos/{vid}/art` → `[{"path", "skin"}]` for the Edit dialog's art picker (all images of the main hero, then all other images).
- Settings: `SettingsPatch.art_folder: str | None` (absolute path, created if missing), `headlines: list[str] | None`; `settings_view` adds both.

- [ ] **Step 1: Write the failing tests.** Add to `tests/conftest.py`: `_long_video(pipe, chosen=False) -> int` — `add_match`, a fake `long_<sid>.mp4` in the temp `full_matches` folder, a `kind="long"`, `status="library"` row with `sources=[sid]`, `parts=[[sid, 4.0, 591.0]]`, `duration=587.0` and a real JPEG `thumb`; with `chosen=True` it also writes `thumb_<vid>.jpg` next to the video and sets `thumb` to it and `thumb_choice` to a headline spec. Monkeypatch `owae.pipeline.extract_frame` (the `pipe` fixture already fakes it) so it writes a real 1920×1080 JPEG with Pillow, since the compositor opens it.

```python
def test_thumb_options_created_and_served(client, pipe):
    long = _long_video(pipe)                                   # helper in conftest: add_match + long row + files
    r = client.get(f"/api/videos/{long}/thumbs").json()
    assert len(r["options"]) == 4 and r["choice"] is None and r["art_count"] == 0
    img = client.get(f"/media/thumbopt/{long}/0")
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"

def test_more_gives_different_options(client, pipe):
    long = _long_video(pipe)
    a = client.get(f"/api/videos/{long}/thumbs").json()["options"]
    b = client.post(f"/api/videos/{long}/thumbs/more").json()["options"]
    assert a != b

def test_choose_thumb_sets_file_next_to_video(client, pipe):
    long = _long_video(pipe)
    spec = client.get(f"/api/videos/{long}/thumbs").json()["options"][3]
    spec["headline"] = "MY OWN"
    v = client.post(f"/api/videos/{long}/thumb", json={"spec": spec}).json()
    row = pipe.db.get_video(long)
    assert row["thumb"].endswith(f"thumb_{long}.jpg") and Path(row["thumb"]).parent == Path(row["path"]).parent
    assert row["thumb_choice"]["headline"] == "MY OWN"

def test_preview_returns_jpeg(client, pipe):
    long = _long_video(pipe)
    r = client.post("/api/thumbs/preview", json={"vid": long, "spec": {"layout": "headline", "headline": "X"}})
    assert r.status_code == 200 and r.content[:2] == b"\xff\xd8"

def test_art_folder_setting(client, tmp_path):
    d = tmp_path / "art"
    assert client.put("/api/settings", json={"art_folder": str(d), "headlines": ["GG", " "]}).status_code == 200
    s = client.get("/api/settings").json()
    assert d.exists() and s["headlines"] == ["GG"]
```

- [ ] **Step 2: Run to see them fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Run the suite.**

---

### Task 5: Upload the chosen thumbnail

**Files:**
- Modify: `owae/youtube.py` (`set_thumbnail`), `owae/web/app.py` (approve hook, `POST /api/videos/{vid}/thumb-upload`)
- Test: `tests/test_library.py`

**Interfaces:**
- Produces: `youtube.set_thumbnail(video_id: str, path: Path, client_secret: Path, token: Path) -> None` — `yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(path), mimetype="image/jpeg")).execute()`, using the same credentials helper as `upload`.
- `approve`: after a successful upload of a `kind == "long"` video with `thumb_choice`, calls `set_thumbnail` with its `thumb`; on failure stores `thumb_error = friendly_error(e)` (the video stays `uploaded`).
- `POST /api/videos/{vid}/thumb-upload` → 409 unless uploaded with a `youtube_id` and a chosen thumbnail; runs `set_thumbnail` in a thread, clears `thumb_error` on success.

- [ ] **Step 1: Write the failing tests**

```python
def test_long_upload_sends_chosen_thumbnail(client, pipe, monkeypatch):
    long = _long_video(pipe, chosen=True)
    sent = {}
    monkeypatch.setattr("owae.web.app.youtube.upload", lambda *a, **k: "LONGID")
    monkeypatch.setattr("owae.web.app.youtube.set_thumbnail", lambda vid, path, *a: sent.update(vid=vid, path=str(path)))
    assert client.post(f"/api/videos/{long}/approve").status_code == 200
    assert wait_for(lambda: sent.get("vid") == "LONGID")
    assert sent["path"].endswith(f"thumb_{long}.jpg")

def test_thumbnail_failure_keeps_upload(client, pipe, monkeypatch):
    long = _long_video(pipe, chosen=True)
    monkeypatch.setattr("owae.web.app.youtube.upload", lambda *a, **k: "LONGID")
    def boom(*a): raise Exception("The authenticated user doesn't have permissions to upload and set custom video thumbnails")
    monkeypatch.setattr("owae.web.app.youtube.set_thumbnail", boom)
    client.post(f"/api/videos/{long}/approve")
    assert wait_for(lambda: pipe.db.get_video(long)["thumb_error"])
    assert pipe.db.get_video(long)["status"] == "uploaded"
    monkeypatch.setattr("owae.web.app.youtube.set_thumbnail", lambda *a: None)
    assert client.post(f"/api/videos/{long}/thumb-upload").status_code == 200
    assert wait_for(lambda: not pipe.db.get_video(long)["thumb_error"])
```

- [ ] **Step 2: Run to see them fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Run the suite.**

---

### Task 6: Thumbnail row and Edit dialog on the match card; Settings

**Files:**
- Modify: `owae/web/index.html`

**Interfaces (UI):**
- `matchCard`: a row between the facts line and the cuts: "Thumbnail" label, 4 option images (`/media/thumbopt/{vid}/{i}?s=<seed>`, 16:9, 160 px wide, the chosen one outlined in the accent colour with a ✓), then **Edit** and **More suggestions** buttons. Clicking an option posts `/api/videos/{vid}/thumb` with that spec. When `art_count == 0`: a hint under the row "Add hero art to <folder> for character thumbnails". When `thumb_error`: a red line "Thumbnail not set: <error>" and **Retry** (`/thumb-upload`).
- Thumbnail data comes from `GET /api/videos/{vid}/thumbs`, fetched once per card and cached in a `thumbCache[vid]`, refreshed after More/choose.
- **Edit** opens `<dialog id="thumbModal">`: a live preview `<img>` (debounced 300 ms `POST /api/thumbs/preview`, shown via a blob URL), and fields: Layout (4 named options), Hero art (select from `/api/videos/{vid}/art`, plus "Gameplay frame"), Chat name, Chat text, Team chat (checkbox), Headline, Stat number, Stat label, Palette (4). **Use this thumbnail** posts `/thumb` and closes.
- Settings, Long videos section: `pathField("art_folder", "Hero art", "Images named after the hero, like Widowmaker - Talon.png, or a folder per hero")` and a "Headlines" textarea (one per line) saved as `headlines`.
- The Uploaded page shows long videos' thumbnails 16:9 (`.up-thumb.wide`: 160×90).

- [ ] **Step 1: Implement**, then `node --check` the page script.
- [ ] **Step 2: Browser check** (stop the exe, `preview_start` "ow-autoeditor", afterwards `preview_stop`): a card shows 4 options; choosing one outlines it and the card's player poster changes; Edit preview updates when the headline changes; More suggestions changes the images; Settings shows the art folder and headlines and saving round-trips. Leave the user's real choices as they were (choose, then restore by choosing option 1 again only if one had been chosen before).
- [ ] **Step 3: Run the suite** — Expected: all pass.

---

### Task 7: Chat lines (Windows OCR)

**Files:**
- Create: `owae/ocr.py`
- Modify: `owae/analyzer.py` (keep chat crops), `owae/pipeline.py` (OCR after analysis, `events.chat`; re-queue matches without `chat`), `requirements.txt`, `build_exe.py` (collect winrt)
- Test: `tests/test_ocr.py`, `tests/test_analyzer.py`, `tests/test_pipeline.py`

**Interfaces:**
- Produces in `owae/ocr.py`:

```python
def available() -> bool:                                   # Windows OCR usable (bindings import, engine for en)
def read_lines(img_bgr: np.ndarray) -> list[str]:          # OCR text lines, top to bottom; [] when unavailable
CHAT_LINE = re.compile(r"^\[(?P<name>[^\]\(]+?)(?:\s*\((?P<hero>[^)]*)\))?\]\s*(?P<text>.+)$")
def parse_chat(lines: list[tuple[str, tuple[int, int, int]]], t: float) -> list[dict]:
    """(text, BGR colour of the bracketed name) -> [{"t","name","text","team"}]; drops system lines
    ([ATHENA], [SYSTEM]) and lines that don't match CHAT_LINE; team = the name colour is blue/cyan."""
```

  `read_lines` upscales the crop 2× and makes it greyscale before OCR (better on small UI text). The engine is created once (`OcrEngine.try_create_from_language(Language("en-US"))`). For colour, `read_lines_with_colour(img) -> list[tuple[str, (b,g,r)]]` takes each OCR line's bounding box and the median colour of its saturated pixels.
- `analyzer.CHAT_AREA = (975, 1065, 700, 1220)` (y0, y1, x0, x1); during the pass, once per second, if the chat area has text-like pixels (enough bright, high-contrast pixels) and differs from the last kept crop (mean absolute difference > 6), keep `(t, crop)` in `Analysis.chat_crops` (not saved), at most 600.
- `pipeline.process` for a match: `events.chat = dedupe(parse_chat(read_lines_with_colour(crop), t) for each crop)` (same name + text within 20 s → one), only when `ocr.available()`; else `[]`. `requeue_old_matches` also re-queues matches with `"chat" not in events` (once; the field is always written after this).
- **Ask the user** before installing the bindings: `winrt-runtime winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Globalization winrt-Windows.Graphics.Imaging winrt-Windows.Media.Ocr winrt-Windows.Storage.Streams` (a few MB in total, no models).

- [ ] **Step 1: Ask, install, check** `ocr.available()` is True on this PC.
- [ ] **Step 2: Write the failing tests**

```python
import cv2, pytest
from owae import ocr
F = ROOT / "tests" / "fixtures"
needs_ocr = pytest.mark.skipif(not ocr.available(), reason="Windows OCR not available")

def test_parse_chat():
    red, cyan, white = (60, 60, 230), (230, 200, 60), (240, 240, 240)
    out = ocr.parse_chat([("[DRACULAINE (ANA)] Getting drowsy?", red), ("[ATHENA] Minor perk unlocked.", white),
                          ("[SAMMARIABAE (JETPACK CAT)] (happy meows)", cyan), ("garbage", white)], 200.0)
    assert out == [{"t": 200.0, "name": "DRACULAINE", "text": "Getting drowsy?", "team": False},
                   {"t": 200.0, "name": "SAMMARIABAE", "text": "(happy meows)", "team": True}]

@needs_ocr
def test_reads_enemy_chat_from_frame():
    from owae.analyzer import CHAT_AREA
    y0, y1, x0, x1 = CHAT_AREA
    crop = cv2.imread(str(F / "feed2026_200.jpg"))[y0:y1, x0:x1]
    chat = ocr.parse_chat(ocr.read_lines_with_colour(crop), 200.0)
    assert any(c["name"].upper().startswith("DRACULAINE") and "drowsy" in c["text"].lower() and not c["team"] for c in chat)

def test_no_ocr_still_analyses(pipe, monkeypatch):
    from owae.analyzer import Analysis
    monkeypatch.setattr("owae.ocr.available", lambda: False)
    monkeypatch.setattr("owae.pipeline.analyze", lambda *a, **k: Analysis(duration=600, fps=60, hud=[[5, 590]]))
    pipe.long_paused = True                                   # no long-video render in this test
    f = pipe.tmp / "clips" / "Overwatch 2 2026.11.25 - 00.03.22.01.mp4"
    f.write_bytes(b"v")
    sid = pipe.db.add_source(str(f), 1, 1)
    pipe.process(sid)
    ev = pipe.db.get_source(sid)["events"]
    assert ev["kind"] == "match" and ev["chat"] == [] and ev["map"] is None
```

  Plus in `tests/test_analyzer.py`: a 4 s video of the 200 s frame keeps exactly 1 chat crop (the frame doesn't change); a video alternating two different chat frames each second keeps one per change.
- [ ] **Step 3: Run to see them fail.** - [ ] **Step 4: Implement.**
- [ ] **Step 5: Real check:** analyse the 25 Nov 00:16 match from source and print `events.chat`; expected: a handful of lines including `DRACULAINE: Getting drowsy?`. Note OCR time per match.
- [ ] **Step 6:** `build_exe.py`: add `--collect-all winrt` (or the specific `winrt.windows.*` packages); rebuild later in Task 9.
- [ ] **Step 7: Run the suite.**

---

### Task 8: Map name

**Files:**
- Modify: `owae/ocr.py` (`MAPS`, `match_map`), `owae/pipeline.py` (`_read_map(path, deaths)`; `events.map`), `owae/titles.py` usage via `_render_long` info (`"map": events.map` of the first source)
- Test: `tests/test_ocr.py`, `tests/test_titles.py`

**Interfaces:**
- `MAPS`: the current Overwatch 2 maps, written as shown in game (upper case), e.g. `"WATCHPOINT: GIBRALTAR"`, `"KING'S ROW"`, `"NUMBANI"`, `"PARAÍSO"`, `"ILIOS"`, `"OASIS"`, `"BUSAN"`, `"LIJIANG TOWER"`, `"NEPAL"`, `"ANTARCTIC PENINSULA"`, `"SAMOA"`, `"CIRCUIT ROYAL"`, `"DORADO"`, `"HAVANA"`, `"JUNKERTOWN"`, `"RIALTO"`, `"ROUTE 66"`, `"SHAMBALI MONASTERY"`, `"BLIZZARD WORLD"`, `"EICHENWALDE"`, `"HOLLYWOOD"`, `"MIDTOWN"`, `"COLOSSEO"`, `"ESPERANÇA"`, `"NEW QUEEN STREET"`, `"RUNASAPI"`, `"NEW JUNK CITY"`, `"SURAVASA"`, `"AATLIS"`, `"HANAOKA"`, `"THRONE OF ANUBIS"` (extend if OCR shows a name not in the list).
- `match_map(text: str) -> str | None` — splits the OCR'd header on `|` and spaces, fuzzy-matches each candidate span against `MAPS` with `difflib.SequenceMatcher` ratio ≥ 0.8; returns the title-cased display name (`"Watchpoint: Gibraltar"`, `"King's Row"`).
- `Pipeline._read_map(path, deaths) -> str | None` — for up to 3 deaths, grabs the frame at `death + 1.5` (single seek with PyAV), OCRs the scoreboard header band `MAP_AREA = (40, 95, 400, 1500)` (tune on the fixture), returns the first match.

- [ ] **Step 1: Write the failing tests**

```python
def test_match_map():
    assert ocr.match_map("ESCORT | WATCHPOINT: GIBRALTAR  TIME 7:20") == "Watchpoint: Gibraltar"
    assert ocr.match_map("HYBRID | KINGS ROW") == "King's Row"
    assert ocr.match_map("SCOREBOARD") is None

@needs_ocr
def test_reads_map_from_death_screen():
    from owae.ocr import MAP_AREA
    y0, y1, x0, x1 = MAP_AREA
    img = cv2.imread(str(F / "feed2026_death.jpg"))[y0:y1, x0:x1]
    assert ocr.match_map(" ".join(ocr.read_lines(img))) == "Watchpoint: Gibraltar"

def test_long_titles_use_map():
    from owae.titles import long_meta
    m = long_meta({"hero": "Widowmaker", "kills": 19, "deaths": 3, "matches": 1, "date": "25 Nov 2026",
                   "map": "Watchpoint: Gibraltar", "chapters": []}, {"long_titles": ["{kills} kills on {hero} | {map} | Overwatch 2"]}, seed=1)
    assert m["titles"][0] == "19 kills on Widowmaker | Watchpoint: Gibraltar | Overwatch 2"
```

- [ ] **Step 2: Run to see them fail.** - [ ] **Step 3: Implement**; the map is read in `process` for matches (after the pass, only when `ocr.available()`), stored as `events.map`.
- [ ] **Step 4: Run the suite.**

---

### Task 9: Real run, optional rembg, rebuild

- [ ] **Step 1:** Ask the user whether to install **rembg** for background removal (`pip install rembg onnxruntime`, about 60 MB, plus a ~170 MB model downloaded on first use). Explain it's only needed for hero images without transparency. Install only on yes; otherwise the vignette is used.
- [ ] **Step 2:** Stop the exe, back up `data/owae.db`, start from source, press Start: the 10 matches re-analyse once for chat/map (≈ 2 min each), then the long videos get thumbnail options. (Long videos themselves are not re-rendered: their parts are unchanged.) Check `events.chat` and `events.map` for 3 matches, and that titles now offer `{map}` versions where the template is used.
- [ ] **Step 3:** View the 4 options of two long videos (no art yet, so frame backgrounds) and one with a temporary test art image placed in a scratch art folder (then switch the setting back). Compare with the reference images; fix anything that looks generated (halo edges, unreadable text).
- [ ] **Step 4:** Do **not** upload anything.
- [ ] **Step 5:** Rebuild the exe (stop the running one first, with the user's OK if it's one they opened), relaunch, confirm the Matches cards show thumbnails.
- [ ] **Step 6:** Run the suite — Expected: all pass. Fill in Results below.

## Results

(Filled in by Task 9: OCR time per match, chat lines found, maps found, how the thumbnails compare with the references.)

Results (Task 9): the user deleted 8 of the 11 recordings (no content); their 5 long videos were deleted on request. The 3 remaining matches re-read in 449 s (chat + map), about 2.5 min each. Map found for 25 Nov 00:16 (Watchpoint: Gibraltar), not for 00:46/00:54. The 'chat' area holds hero voice-line subtitles, not typed chat (none in these recordings): 128–211 lines per match after filtering. Thumbnail ideas use gameplay frames until hero art is added; layout matches the references. Windows OCR confirmed working inside the packaged exe (/api/status ocr: true). rembg not installed.
