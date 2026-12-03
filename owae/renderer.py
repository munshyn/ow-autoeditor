"""Renders a vertical 1080x1920 Short from highlight segments with ffmpeg."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import imageio_ffmpeg

from .highlights import Highlight

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
# the desktop app has no console; without this every ffmpeg run would flash a black window
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


# HEVC on the GPU: about 27% smaller than the old H.264 settings at the same measured quality
# (SSIM 0.991 vs 0.993 on a real Short, both visually identical). YouTube and the app window play it.
ENCODERS = {
    "hevc_nvenc": ["-c:v", "hevc_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "10M", "-maxrate", "12M",
                   "-bufsize", "24M", "-tag:v", "hvc1"],
    "h264_nvenc": ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "12M", "-maxrate", "15M", "-bufsize", "30M"],
    "libx264": ["-c:v", "libx264", "-preset", "medium", "-crf", "20"],
}
FALLBACK = ["hevc_nvenc", "h264_nvenc", "libx264"]


class Cancelled(Exception):
    """Processing was stopped from the app."""

# Layout (1080x1920), three stacked panels:
#   top    1080x416   kill feed                  (source 610x235 at x1300 y30)
#   middle 1080x1124  gameplay incl. ult meter   (source 990x1030 at x465 y15: between the health
#                                                 block on the left and the abilities on the right)
#   bottom 1080x380   hero portrait + health + name (source 390x160 at x40 y860 -> 780x320, centred)
#                     on a darkened blur of the game (blurred at 1/4 size, then enlarged: the same look,
#                     ~2.5 s less per Short)
VERTICAL = (
    "split=4[a][b][c][d];"
    "[a]crop=610:235:1300:30,scale=1080:416[top];"
    "[b]crop=990:1030:465:15,scale=1080:1124[mid];"
    "[c]crop=1920:340:0:740,scale=-2:95,crop=270:95,boxblur=5,scale=1080:380,eq=brightness=-0.28[bot];"
    "[d]crop=390:160:40:860,scale=780:320[hp];"
    "[top][mid][bot]vstack=inputs=3[base];"
    "[base][hp]overlay=(W-w)/2:1540+30"
)


def _font_arg(font: str) -> str:
    # ffmpeg filter syntax needs the drive colon escaped: C\:/Windows/Fonts/impact.ttf
    return font.replace("\\", "/").replace(":", "\\:")


def _caption(text: str, font: str, size: int, y: str, until: float) -> str:
    safe = text.replace("'", "").replace(":", " ").replace("\\", "")
    return (f",drawtext=fontfile='{_font_arg(font)}':text='{safe}':fontsize={size}:fontcolor=white"
            f":borderw=8:bordercolor=black:x=(w-text_w)/2:y={y}:enable='lt(t,{until})'")


def audio_tracks(path: str | Path) -> int:
    """How many audio tracks a recording has (the 2026 recordings: game and mic). 0 if unreadable."""
    try:
        import av

        with av.open(str(path)) as f:
            return len(f.streams.audio)
    except Exception:
        return 0


def _audio_in(i: int, tracks: int) -> str:
    """Input i's audio: its first track only (game sound). A second track (the mic, on older
    recordings) is left out."""
    return f"[{i}:a:0]"


def build_filter(segs: list[Highlight], font: str, hook_text: bool, tracks: list[int] | None = None) -> str:
    tracks = tracks or [1] * len(segs)
    parts, concat_in = [], []
    for i, h in enumerate(segs):
        v = f"[{i}:v]{VERTICAL}"
        if hook_text:
            # big hook caption on the first clip, smaller label on the others
            if i == 0:
                v += _caption(h.label, font, 110, "1500", 2.8)
            else:
                v += _caption(h.label, font, 80, "1540", 1.8)
        n = f"{round(h.length * 60) / 60:.6f}"   # whole 60fps frames, so audio length == video length
        # every clip: video and audio cut to exactly the same length, so concat can't drift
        v += f",setsar=1,fps=60,trim=duration={n},setpts=PTS-STARTPTS[v{i}]"
        # NVIDIA recordings sometimes drop audio packets (holes of 1s+). aresample async fills
        # holes with silence at their real timestamps instead of sliding later audio earlier.
        a = (f"{_audio_in(i, tracks[i])}aresample=48000:async=1:min_hard_comp=0.01:first_pts=0,apad,"
             f"atrim=duration={n},asetpts=PTS-STARTPTS,"
             f"afade=t=in:d=0.08,afade=t=out:st={max(h.length - 0.12, 0):.2f}:d=0.12[a{i}]")
        parts += [v, a]
        concat_in.append(f"[v{i}][a{i}]")
    parts.append(f"{''.join(concat_in)}concat=n={len(segs)}:v=1:a=1[v][acat]")
    return ";\n".join(parts)


def render_short(sources: list[str | Path], segs: list[Highlight], out: str | Path, cfg: dict,
                 cancel: threading.Event | None = None, mix_tracks: bool = False) -> float:
    """Render the Short; segs[i] is cut from sources[i]. Returns its duration in seconds.
    Setting `cancel` stops ffmpeg."""
    if len(sources) != len(segs):
        raise ValueError("render_short needs one source per segment")
    out = Path(out)
    tracks = [audio_tracks(s) for s in sources] if mix_tracks else None
    graph = build_filter(segs, cfg["font"], cfg["hook_text"], tracks)
    graph += f";\n[acat]loudnorm=I={cfg['loudness_lufs']}:TP=-1.5:LRA=11,aresample=48000[a]"
    inputs: list[str] = []
    for src, h in zip(sources, segs):
        inputs += ["-ss", f"{h.start:.2f}", "-t", f"{h.length:.2f}", "-i", str(src)]
    _encode(inputs, graph, out, cfg, cancel)
    return round(sum(h.length for h in segs), 2)


FADE_S = 0.5     # intro: fade to black, then up into the match


def compilation_graph(parts: list[tuple[str | Path, float, float]], cfg: dict, tracks: list[int],
                      fade_after_first: bool = False) -> str:
    """Filter graph for a landscape 1920x1080 video of the parts back to back. `fade_after_first`:
    part 0 is an intro that fades to black (picture and sound), and part 1 fades up from black."""
    chunks, concat_in = [], []
    for i, (_, start, end) in enumerate(parts):
        n = f"{round((end - start) * 60) / 60:.6f}"
        vfade = ""
        afade_in, afade_out = "afade=t=in:d=0.08", f"afade=t=out:st={max(end - start - 0.12, 0):.2f}:d=0.12"
        if fade_after_first and i == 0:
            st = f"{max(end - start - FADE_S, 0):.2f}"
            vfade, afade_out = f",fade=t=out:st={st}:d={FADE_S}", f"afade=t=out:st={st}:d={FADE_S}"
        elif fade_after_first and i == 1:
            vfade, afade_in = f",fade=t=in:st=0:d={FADE_S}", f"afade=t=in:d={FADE_S}"
        chunks.append(f"[{i}:v]scale=1920:1080:force_original_aspect_ratio=decrease,"
                      f"pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=60,trim=duration={n},setpts=PTS-STARTPTS{vfade}[v{i}]")
        chunks.append(f"{_audio_in(i, tracks[i])}aresample=48000:async=1:min_hard_comp=0.01:first_pts=0,apad,atrim=duration={n},"
                      f"asetpts=PTS-STARTPTS,{afade_in},{afade_out}[a{i}]")
        concat_in.append(f"[v{i}][a{i}]")
    chunks.append(f"{''.join(concat_in)}concat=n={len(parts)}:v=1:a=1[v][acat]")
    return ";\n".join(chunks) + f";\n[acat]loudnorm=I={cfg['loudness_lufs']}:TP=-1.5:LRA=11,aresample=48000[a]"


def render_compilation(parts: list[tuple[str | Path, float, float]], out: str | Path, cfg: dict,
                       cancel: threading.Event | None = None, mix_tracks: bool = False,
                       intro: tuple[str | Path, float, float] | None = None) -> float:
    """Landscape 1920x1080 video of the (file, start, end) parts back to back. Returns seconds.
    `mix_tracks`: mix a recording's two audio tracks (game + mic), as long videos do. `intro`: a clip
    played first, fading through black into the first part (its length is in the result)."""
    out = Path(out)
    if intro is not None:
        parts = [intro, *parts]
    tracks = [audio_tracks(src) for src, _, _ in parts] if mix_tracks else [1] * len(parts)
    graph = compilation_graph(parts, cfg, tracks, fade_after_first=intro is not None and len(parts) > 1)
    inputs: list[str] = []
    for src, start, end in parts:
        inputs += ["-ss", f"{start:.2f}", "-t", f"{end - start:.2f}", "-i", str(src)]
    _encode(inputs, graph, out, cfg, cancel)
    return round(sum(e - s for _, s, e in parts), 2)


def _encode(inputs: list[str], graph: str, out: Path, cfg: dict, cancel: threading.Event | None) -> None:
    """Run ffmpeg with the filter graph, trying the configured encoder and then the fallbacks."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tf:
        tf.write(graph)
        graph_file = tf.name

    def run(encoder: str) -> subprocess.CompletedProcess:
        venc = ENCODERS.get(encoder, ENCODERS["libx264"])
        cmd = [FFMPEG, "-hide_banner", "-v", "error", "-y", *inputs,
               "-/filter_complex", graph_file, "-map", "[v]", "-map", "[a]",
               *venc, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
               "-movflags", "+faststart", str(out)]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                creationflags=NO_WINDOW)
        while True:
            try:
                _, err = proc.communicate(timeout=0.5)
                return subprocess.CompletedProcess(cmd, proc.returncode, "", err)
            except subprocess.TimeoutExpired:
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    proc.communicate()
                    Path(out).unlink(missing_ok=True)
                    raise Cancelled()

    try:
        # try the configured encoder, then the more widely supported ones
        first = cfg.get("encoder", "libx264")
        chain = FALLBACK[FALLBACK.index(first):] if first in FALLBACK else [first, "libx264"]
        for enc in chain:
            res = run(enc)
            if res.returncode == 0:
                break
        if res.returncode != 0:
            raise RuntimeError(f"ffmpeg failed: {res.stderr[-1500:]}")
    finally:
        Path(graph_file).unlink(missing_ok=True)


def audio_gaps(source: str | Path, ranges: list[tuple[float, float]] | None = None,
               min_gap: float = 0.1) -> list[tuple[float, float]]:
    """Holes in a recording's audio track as (start, length) in seconds.

    NVIDIA recordings sometimes drop audio for a second or more while the video keeps going.
    Older renders joined the audio across such holes, which put the sound out of sync.
    With `ranges` only those stretches are read (a few MB), not the whole recording."""
    import av

    gaps: list[tuple[float, float]] = []
    with av.open(str(source)) as f:
        if not f.streams.audio:
            return gaps
        stream = f.streams.audio[0]
        # Each AAC packet holds frame_size samples (1024). Don't trust the packet's stated
        # duration: NVIDIA writes holes as one packet that "lasts" the whole hole.
        frame_s = (stream.codec_context.frame_size or 1024) / (stream.codec_context.sample_rate or 48000)
        for start, end in ranges or [(0.0, float("inf"))]:
            if start > 0:
                f.seek(int(max(0.0, start - 2) / stream.time_base), stream=stream, backward=True)
            prev_end = None
            for p in f.demux(stream):
                if p.pts is None:
                    continue
                t = float(p.pts * p.time_base)
                if prev_end is not None and t - prev_end >= min_gap and prev_end <= end and t >= start:
                    gaps.append((round(prev_end, 2), round(t - prev_end, 2)))
                prev_end = t + frame_s
                if t > end:
                    break
    return sorted(set(gaps))


def extract_frame(source: str | Path, t: float, out: str | Path, width: int | None = None) -> Path:
    vf = ["-vf", f"scale={width}:-2"] if width else []
    subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(source),
                    "-frames:v", "1", *vf, "-q:v", "3", str(out)], check=True, capture_output=True,
                   creationflags=NO_WINDOW)
    return Path(out)
