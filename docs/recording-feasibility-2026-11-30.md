# Built-in recording and performance stats: feasibility (30 Nov 2026)

**Question:** can OW AutoEditor record the game itself (instant replay and full matches) and show live performance stats, replacing the NVIDIA overlay, with at least as good performance?

**Short answer:** yes, both are possible without touching the game process.
- **Recording** can use the same kind of GPU path NVIDIA uses (screen capture on the GPU, then the NVENC hardware encoder). The app's own ffmpeg already supports it. I measured it on this PC and built a working instant-replay prototype.
- **Expect similar performance, not much better.** NVIDIA's path is very optimised. The real gains are integration: recording starts with the game, clips land straight in the app, and there is no extra overlay software.
- **One real gap: game audio.** ffmpeg on Windows can't capture system sound by itself, so the app needs a small audio-capture helper.

## How the NVIDIA overlay does it (public information only)

I didn't decompile or inspect NVIDIA's software; this is only what's publicly documented.

- **Encoding:** ShadowPlay / the NVIDIA App encodes with **NVENC**, the separate video-encoder chip on the GPU. That's why recording costs few FPS: the game's rendering cores aren't used for encoding.
- **Capture:** NVIDIA's own capture API is **NvFBC**.
  - It is deprecated on Windows 10 and later.
  - It isn't available to other apps on GeForce cards. NVIDIA restricts it to Quadro/GRID-class GPUs.
  - Sources: [NVIDIA Capture SDK](https://developer.nvidia.com/capture-sdk), [NVIDIA forum: NvFBC on GeForce](https://forums.developer.nvidia.com/t/nvfbc-on-geforce/54460), [Sunshine maintainers](https://github.com/LizardByte/Sunshine/pull/2471).
  - So we can't use NVIDIA's capture path. We use Windows' own GPU capture instead, which is what OBS's Display Capture does.
- **Instant Replay** is a rolling buffer: the last N minutes are kept and saved on a hotkey. NVIDIA doesn't document how it's stored.
- **Performance overlay:** NVIDIA doesn't document where its FPS number comes from.
  - NVIDIA's measuring tool, **FrameView**, is built on Intel's **PresentMon**. PresentMon reads frame timings from Windows event tracing (ETW), with nothing injected into the game.
  - GPU numbers (load, clocks, temperature, power) come from NVIDIA's driver library (NVML/NVAPI).

## What this PC and the app's ffmpeg can do (measured)

**Setup:** RTX 2070 (driver 621.40), 2560×1440 monitor, ffmpeg 9.0.2 (already bundled with the app).

Capture methods available in the bundled ffmpeg:

| Method | What it is | Present |
|---|---|---|
| `ddagrab` | Windows Desktop Duplication. Frames stay on the GPU and go straight to NVENC | Yes |
| `gfxcapture` | Windows.Graphics.Capture, the modern API, which can capture one window | Yes |
| `gdigrab` | Old GDI copy through the CPU | Yes (slow) |
| NVENC H.264 / HEVC / AV1 | Hardware encoders | Yes |

Measured on the desktop (not in a game), 15 s at 60 fps, 1440p, HEVC NVENC:

| Method | ffmpeg CPU | GPU encoder | GPU 3D load | Frames delivered |
|---|---|---|---|---|
| **ddagrab → NVENC (zero-copy)** | **≈11% of one core** | 48–64% | 13–15% | 57 of 60 fps |
| gdigrab → NVENC | ≈47% of one core | 31–39% | 23–35% | 28 of 60 fps |

`ddagrab` is the right path: about 4× less CPU, and it keeps up at 60 fps. The GPU encoder figure is for 1440p HEVC; at 1080p H.264, the format NVIDIA records today, it would be lower.

**Instant replay prototype (works):**
- ffmpeg records in 2-second pieces that recycle (`-f segment -segment_wrap`), so only the last N seconds ever exist on disk.
- Saving a clip joins the newest pieces without re-encoding. That's instant, and the clip is identical to what was recorded.
- Test: 14 s recorded, 5 pieces kept, and a 10.00 s clip saved at 60 fps.

**Your current NVIDIA recordings:** H.264 High, 1920×1080, 60 fps, about 17.6 Mbps, two AAC audio tracks (game + mic).

## Gaps and risks

| Risk | Detail | How to handle it |
|---|---|---|
| **Game audio** | The bundled ffmpeg sees only the headset mic. It has no "what you hear" (WASAPI loopback) capture | A small helper (for example the PyAudioWPatch package, or a few lines of native code) records system audio. It's muxed in as track 1, with the mic as track 2, matching today's files |
| **Audio/video sync** | Audio and video come from two sources | Timestamp both from the same clock, and check sync on a 15-minute match before switching |
| **1080p vs 1440p** | GPU downscaling (`scale_d3d11`) failed in this ffmpeg build. Recording at native 1440p works | Either record at 1440p (bigger files, sharper; the analyzer already rescales to 1080p), or set Overwatch to 1080p, or test other GPU scalers |
| **Exclusive fullscreen** | Desktop Duplication captures what is on screen. Overwatch's borderless and modern fullscreen modes are captured fine. Old-style exclusive fullscreen may show black | Test in your actual display mode. `gfxcapture` (window capture) is the fallback |
| **Anti-cheat** | Hooks or DLLs injected into Overwatch (as some overlays do) carry an unknown ban risk. Blizzard publishes no list of allowed tools | The design injects nothing. It reads the screen like Windows' own Game Bar, reads FPS from Windows event tracing, and draws stats in the app's own window |
| **Stats overlay on top of the game** | A transparent always-on-top window shows over borderless and windowed modes, but not over exclusive fullscreen | Use borderless, or show stats on a second screen or in the app |
| **PresentMon permissions** | PresentMon (MIT licence) needs the user to be in the "Performance Log Users" group, or admin rights | A one-time setup step in Settings |

## Proposed design

All of this runs inside the existing app and needs no changes to the Overwatch process.

**1. Recorder** (replaces NVIDIA recording)
- One ffmpeg process: `ddagrab` → NVENC, writing 2-second pieces.
- **Instant replay:** keep the last 30–60 s. A global hotkey (for example Alt+F10) joins them into `Overwatch 2 <date>.mp4` in the watch folder, so the existing analysis picks it up unchanged.
- **Full match:** the same capture also writes the whole session. Overwatch's start and end can be detected automatically (the game process starts or exits; the existing "Prepare to attack" detection already trims the start).
- Settings: resolution (native or 1080p), bitrate, codec, replay length, hotkey, and whether to auto-start with Overwatch.

**2. Audio:** game sound (loopback) on track 1, mic on track 2, the same layout as now, so renders that use only the first track keep working.

**3. Live stats**
- **FPS, 1% lows, frame time:** PresentMon, with no injection.
- **GPU load, clock, temperature, power, encoder load:** NVML via `nvidia-ml-py`.
- **CPU load and RAM:** psutil. CPU temperature needs LibreHardwareMonitor, which is optional.
- **Display:**
  - a small click-through window over the game (borderless mode);
  - a "Performance" panel in the app;
  - a per-match summary saved with each recording, e.g. "avg 237 fps, 1% low 162, GPU 71 °C", which could feed match video descriptions.

**4. Later:** mark kills live while recording, so Shorts can be made the moment a match ends.

## Before committing to it

The measurements above were on the desktop. Before replacing NVIDIA, the next step is a **side-by-side test in a real Overwatch match**: the same scene with NVIDIA recording vs the app's recorder, comparing FPS (via PresentMon), 1% lows, CPU/GPU load, file quality and audio sync. If the app's recorder is within about 1–2% FPS of NVIDIA's, switch.

**Effort:** the recorder with video, replay and full match, plus Settings, is a moderate piece of work. Audio, stats and the overlay are each about as much again.

## Source quality

These claims are confirmed by sources:
- NvFBC's status (NVIDIA pages linked above).
- PresentMon's MIT licence and its "Performance Log Users" requirement ([PresentMon README](https://github.com/GameTechDev/PresentMon)).

All numbers in "What this PC can do" were measured here.

**Unconfirmed:**
- NVIDIA's own capture internals, its FPS-counter method, and the exact cost of Instant Replay. These aren't publicly documented.
- Whether Blizzard explicitly permits any specific overlay tool.
