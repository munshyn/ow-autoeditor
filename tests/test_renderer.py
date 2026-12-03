import subprocess

import av

from owae.renderer import FFMPEG, audio_tracks, compilation_graph, render_compilation

CFG = {"loudness_lufs": -14, "encoder": "libx264"}


def _two_track(path, seconds=4):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=size=640x360:rate=60:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=f=440:duration={seconds}", "-f", "lavfi", "-i", f"sine=f=880:duration={seconds}",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-c:v", "libx264", "-c:a", "aac", str(path)], check=True)
    return path


def test_audio_tracks(tmp_path):
    assert audio_tracks(_two_track(tmp_path / "a.mp4")) == 2
    assert audio_tracks(tmp_path / "missing.mp4") == 0


def test_graph_uses_only_the_first_audio_track():
    """Game sound only: a second track (voice) is never mixed in."""
    from owae.highlights import Highlight
    from owae.renderer import build_filter
    g = compilation_graph([("a.mp4", 0, 2), ("b.mp4", 1, 3)], CFG, [2, 1])
    assert "amix" not in g and "[0:a:0]aresample" in g and "[1:a:0]aresample" in g
    s = build_filter([Highlight(start=0.0, end=2.0, kills=1, kind="kill", score=1.0, label="x")], "Arial", False, [2])
    assert "amix" not in s and "[0:a:0]aresample" in s


def test_render_keeps_only_the_first_track(tmp_path):
    """The 440 Hz first track stays; the 880 Hz second track is gone."""
    import numpy as np
    src = _two_track(tmp_path / "m.mp4")
    out = tmp_path / "o.mp4"
    render_compilation([(src, 0.5, 3.5)], out, CFG, mix_tracks=True)
    with av.open(str(out)) as f:
        pcm = np.concatenate([fr.to_ndarray().mean(axis=0) for fr in f.decode(audio=0)])[48000:96000]
    spec = np.abs(np.fft.rfft(pcm))
    freq = lambda hz: spec[int(hz * len(pcm) / 48000)]
    assert freq(440) > 20 * freq(880)


def test_render_long_from_two_track_source(tmp_path):
    src = _two_track(tmp_path / "m.mp4")
    out = tmp_path / "o.mp4"
    secs = render_compilation([(src, 0.5, 1.5), (src, 2.0, 3.5)], out, CFG, mix_tracks=True)
    assert secs == 2.5
    with av.open(str(out)) as f:
        assert len(f.streams.audio) == 1 and f.streams.video[0].width == 1920
        assert abs(float(f.duration) / 1e6 - 2.5) < 0.2


# --- Phase 3: intro + fade through black ----------------------------------------
def test_graph_unchanged_without_fade():
    parts = [("a.mp4", 0.0, 5.0), ("b.mp4", 10.0, 20.0)]
    assert compilation_graph(parts, CFG, [1, 1]) == compilation_graph(parts, CFG, [1, 1], fade_after_first=False)
    assert "fade=t=out" not in compilation_graph(parts, CFG, [1, 1]).replace("afade=t=out", "")


def test_graph_fades_intro_into_first_part():
    g = compilation_graph([("a.mp4", 50.0, 59.0), ("b.mp4", 42.5, 300.0)], CFG, [2, 2], fade_after_first=True)
    chunks = g.split(";\n")
    assert "fade=t=out:st=8.50:d=0.5" in chunks[0] and "fade=t=in:st=0:d=0.5" in chunks[2]
    assert "afade=t=out:st=8.50:d=0.5" in chunks[1] and "afade=t=in:d=0.5" in chunks[3]


def test_render_compilation_with_intro_puts_it_first(monkeypatch, tmp_path):
    from owae import renderer
    seen = {}
    monkeypatch.setattr(renderer, "_encode", lambda inputs, graph, out, cfg, cancel: seen.update(inputs=inputs, graph=graph))
    d = render_compilation([("m.mp4", 42.5, 100.0)], tmp_path / "o.mp4", CFG, intro=("m.mp4", 50.0, 59.0))
    assert d == 66.5 and seen["inputs"][:4] == ["-ss", "50.00", "-t", "9.00"] and "fade=t=out" in seen["graph"]


def test_render_with_intro_really_encodes(tmp_path):
    src = _two_track(tmp_path / "m.mp4", seconds=6)
    out = tmp_path / "o.mp4"
    secs = render_compilation([(src, 3.0, 5.0)], out, CFG, mix_tracks=True, intro=(src, 0.5, 2.0))
    assert secs == 3.5
    with av.open(str(out)) as f:
        assert abs(float(f.duration) / 1e6 - 3.5) < 0.2
        dark = [fr.to_ndarray(format="gray").mean() for fr in f.decode(video=0) if abs(fr.time - 1.5) < 0.02]
    assert dark and dark[0] < 10          # black at the join between intro and match
