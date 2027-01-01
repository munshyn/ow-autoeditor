<div align="center">

<img src="docs/images/icon.png" width="96" alt="OW AutoEditor icon">

# OW AutoEditor

**Turns raw Overwatch recordings into YouTube Shorts and full-match videos, automatically.**

It reads the game's HUD to find your kills, cuts them into vertical Shorts, writes the titles,
makes the thumbnails and uploads to YouTube. Everything runs on your own PC.

[![Download](https://img.shields.io/badge/Download-Windows%20.exe-2ea44f?style=for-the-badge&logo=windows)](../../releases/latest)
[![Website](https://img.shields.io/badge/Website-See%20it%20work-f99e1a?style=for-the-badge)](https://munshyn.github.io/ow-autoeditor/)

![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.10-3776AB?logo=python&logoColor=white)
![OpenCV](https://img.shields.io/badge/OpenCV-computer%20vision-5C3EE8?logo=opencv&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-local%20API-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL-003B57?logo=sqlite&logoColor=white)
![Tests](https://img.shields.io/badge/tests-304%20passing-brightgreen)
[![License: MIT](https://img.shields.io/badge/license-MIT-yellow)](LICENSE)

</div>

<p align="center">
  <img src="docs/images/review.png" alt="Reviewing a full-match video: player, title, thumbnail choices, cuts and Shorts from the match">
</p>

<table>
  <tr>
    <td width="50%"><img src="docs/images/clips.png" alt="Clips page: every analysed recording with its map, kills and heroes"></td>
    <td width="50%"><img src="docs/images/shorts.png" alt="Shorts library: every Short the app has made"></td>
  </tr>
  <tr>
    <td align="center"><b>Clips</b>: every recording, with map, kills and heroes</td>
    <td align="center"><b>Shorts</b>: everything it has made, uploaded or not</td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/images/matches.png" alt="Match videos library with generated thumbnails"></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><b>Match videos</b>: full matches with generated thumbnails and titles</td>
  </tr>
</table>

---

## Contents

- [What it does](#what-it-does)
- [Download and run](#download-and-run)
- [How it works](#how-it-works)
- [Architecture](#architecture)
- [Run from source](#run-from-source)
- [Configuration](#configuration)
- [Project layout](#project-layout)

## What it does

| | |
|---|---|
| 🎯 **Finds your plays** | Reads the kill feed frame by frame. Your name on the left of an entry is a kill, on the right a death. Also spots Widowmaker grapples from the ability icon. |
| 🦸 **Knows your hero** | Recognises the hero from the weapon icon in the ammo panel, so skins don't confuse it. |
| ✂️ **Makes Shorts** | Packs multi-kills (and, for Widowmaker, every kill) into vertical 1080×1920 Shorts of up to 30 s, one hero each, with the kill feed, gameplay and HUD stacked. |
| 🎬 **Edits full matches** | Cuts a whole match down to the parts where you're playing, opens with your best multi-kill, adds YouTube chapters, and lets you fine-tune the cuts. |
| 🖼️ **Makes thumbnails** | A game frame, your hero art with the background removed, and a chat line read from the match with Windows OCR. |
| ✍️ **Writes titles** | Title, description and tags from what actually happened ("CLEAN 4K", "Widowmaker 3k"). Free templates by default, optionally Claude. |
| ✅ **Review, then upload** | Nothing goes out until you approve it. Approved videos upload to your channel. |
| 🎮 **Stays out of your way** | Pauses analysis while Overwatch is running and works at low priority, so it never costs you frames. |

## Download and run

1. Download **`OW-AutoEditor-<version>-win64.zip`** from the [latest release](../../releases/latest) and unzip it anywhere.
2. Double-click **`OW AutoEditor.exe`**. No install and no Python needed.
3. The setup window asks for two things: the folder your recordings go to, and your in-game name. It looks for your name in the kill feed of your recordings and shows you the line it found. Press **Yes, that's me**.
4. Press **Analyse my recordings**. They appear on the **Clips** page. Tick some and press **Make Shorts**.

If you have no recordings yet, close the window and record a match first. **Start** opens setup again until it's done.

> [!NOTE]
> Keep the unzipped folder together: the `.exe` reads `config.yaml`, `assets\` and `_internal\` from next to itself, and keeps its database, settings and your name in `data\`.
> Hero art for thumbnails needs a one-time ~180 MB download of the background-removal model.

### If it can't find your name

The app tells *your* kills apart by your name in the kill feed. Names it can't read by itself (other alphabets, for example) can be set from a picture: choose **Use a screenshot instead**, open a full-screen screenshot where you get a kill, and drag a box around your name.

You can change your name later in **Settings → Your name**. Finding it needs the 2026 kill feed. For 2022-25 recordings, save a 1080p crop of your name from the old feed as `data\name\2023.png`.

### Connect YouTube (optional)

<details>
<summary>Set up uploads with your own Google project</summary>

1. In [Google Cloud Console](https://console.cloud.google.com), create a project.
2. **APIs & Services → Library**: enable **YouTube Data API v3**.
3. **OAuth consent screen**: choose External and add yourself under **Test users**.
4. **Credentials → Create credentials → OAuth client ID → Desktop app**, and download the JSON.
5. In the app, open **Settings → YouTube**, choose that file, then press **Sign in** and use the account that owns your channel.

Google shows a warning that the app isn't verified, because the project is your own: choose **Advanced** to continue. The default quota allows 100 uploads a day.

`secrets\` holds your Google sign-in. Never share or commit it.
</details>

## How it works

```mermaid
flowchart LR
    A[New recording] --> B[Watcher<br/>waits until the file is complete]
    B --> C[Analyzer<br/>kill feed, grapples, HUD]
    C --> D[Hero + map + chat<br/>templates and Windows OCR]
    D --> E[(SQLite)]
    E --> F[Planner<br/>highlights, Shorts, cuts]
    F --> G[Renderer<br/>ffmpeg]
    G --> H[Titles + thumbnail]
    H --> I{You review}
    I -->|approve| J[YouTube upload]
```

1. **Watch.** New files in your recordings folders are queued once they've stopped growing.
2. **Analyse.** About 10 frames a second are read from the kill feed, the ability bar and the HUD, using OpenCV template matching. Frame decoding runs on its own thread.
3. **Score.** Kills close together become a highlight, scored by kill count, speed and grapples.
4. **Plan.** Highlights are packed into Shorts of up to 30 s with one hero each. For full matches, the cut list keeps the stretches where your HUD is on screen and protects every kill.
5. **Render.** ffmpeg builds the video, with a hardware encoder when available and loudness levelled.
6. **Review and upload.** You approve, edit the title or pick a thumbnail, then it goes to YouTube.

## Architecture

A **local-first desktop app built as a modular monolith**: a Python backend serves a single-page web UI inside a native window, and a background job pipeline does the heavy work.

```mermaid
flowchart TB
    UI["Native window (pywebview)<br/>single-page UI, vanilla JS"] -- "HTTP, 127.0.0.1 only" --> API["FastAPI server<br/>REST API + same-origin guard"]
    API --> P["Pipeline<br/>job queue + worker threads"]
    P --> V["Perception<br/>analyzer · heroes · ocr"]
    P --> L["Decisions (pure logic)<br/>highlights · shortplan · cutlist · longform"]
    P --> O["Output<br/>renderer · thumbs · titles"]
    P --> Y["youtube"]
    P --> DB[("SQLite (WAL)<br/>+ video folders")]
    W["Folder watcher"] --> P
```

**Design decisions**

- **Rule-based computer vision, not machine learning.** The HUD is always in the same place, so template matching is fast, needs no training data and is easy to debug.
- **Pure logic kept apart from side effects.** The planning modules never touch files or the database, which makes them simple and fast to test.
- **SQLite as the store.** No server to install, safe if the app crashes mid-write, and atomic status updates (a video can't be approved or uploaded twice).
- **Built to share the PC with the game.** Analysis pauses while `Overwatch.exe` runs and the process drops to below-normal priority.
- **Fails soft.** No OCR, no hero art or no Claude key just means simpler output, never a crash.
- **Safety.** The local API rejects requests from other websites, deletes go to the Recycle Bin, and files still used by another video can't be removed.

## Run from source

Requires Windows 10/11 and Python 3.10.

```powershell
git clone <this repo>
cd ow-autoeditor
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python run.py
```

| Command | What it does |
|---|---|
| `.venv\Scripts\python run.py` | Open the app |
| `.venv\Scripts\python run.py --no-window` | Run without a window; open http://127.0.0.1:8765 in a browser |
| `.venv\Scripts\python run.py scan` | Analyse every new recording, then exit |
| `.venv\Scripts\python run.py process "<file.mp4>"` | Analyse one recording now |
| `.venv\Scripts\python run.py heroes` | Re-check which hero every recording was played on |
| `.venv\Scripts\python -m pytest -q` | Run the tests |
| `.venv\Scripts\python build_exe.py` | Build `dist\OW AutoEditor\OW AutoEditor.exe` with PyInstaller |

## Configuration

`config.yaml` holds the defaults. Anything you change in the app's **Settings** page is saved to `data\settings.json` and overrides it.

| Setting | Default | Meaning |
|---|---|---|
| `highlights.multikill_min` | `2` | Kills needed for a multi-kill |
| `highlights.multikill_gap_s` | `6.0` | Max seconds between kills in one streak |
| `highlights.min_clip_s` | `7.0` | Shortest highlight (a single Widowmaker pick is stretched to this) |
| `short.max_seconds` | `30` | Longest Short |
| `short.encoder` | `hevc_nvenc` | Falls back to `h264_nvenc`, then `libx264` |
| `titles.provider` | `templates` | `claude` uses the Claude API (needs `ANTHROPIC_API_KEY`) |
| `youtube.privacy` | `public` | `public`, `unlisted` or `private` |

## Project layout

| Path | What |
|---|---|
| `owae/analyzer.py` | Reads the HUD: kills, deaths, grapples, HUD on/off |
| `owae/heroes.py` | Hero recognition from the ability bar |
| `owae/ocr.py` | Windows OCR for chat lines and map names |
| `owae/namefinder.py` | First-time setup: finds your name in the kill feed |
| `owae/highlights.py` | Turns kills into scored highlights |
| `owae/shortplan.py` | Packs highlights into Shorts |
| `owae/cutlist.py`, `owae/longform.py` | What a full-match video keeps, and its chapters |
| `owae/renderer.py` | ffmpeg rendering |
| `owae/thumbs.py`, `owae/art.py` | Thumbnails and hero cut-outs |
| `owae/titles.py` | Titles, descriptions and tags |
| `owae/pipeline.py` | Job queue, workers and video stages |
| `owae/db.py` | SQLite storage |
| `owae/web/` | FastAPI server and the single-page UI |
| `tests/` | pytest suite, with real HUD screenshots as fixtures |
| `docs/` | Design notes, plans and the QA report |

## License

[MIT](LICENSE): free to use, change and share, with the copyright notice kept.

---

<div align="center">
<sub>A personal project. Not affiliated with or endorsed by Blizzard Entertainment. Overwatch is a trademark of Blizzard Entertainment, Inc.</sub>
</div>
