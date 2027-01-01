import shutil

import pytest
import yaml

from owae.config import ROOT, load_config
from owae.db import DB
from owae.pipeline import Pipeline


@pytest.fixture
def pipe(tmp_path, monkeypatch):
    """A Pipeline on a temp database and folders, with rendering faked."""
    base = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    base["data_dir"] = str(tmp_path / "data")
    base["folders"] = {k: str(tmp_path / k) for k in ("review", "uploaded", "rejected", "compilations", "full_matches")}
    base["watch_folders"] = [str(tmp_path / "clips")]
    (tmp_path / "clips").mkdir()
    base["youtube"] = {**base["youtube"], "client_secret": str(tmp_path / "cs.json"), "token": str(tmp_path / "tok.json")}
    (tmp_path / "cs.json").write_text("{}")
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.safe_dump(base), encoding="utf-8")
    (tmp_path / "data" / "name").mkdir(parents=True)      # the player's name is set up
    shutil.copy(ROOT / "tests" / "fixtures" / "name_2026.png", tmp_path / "data" / "name" / "2026.png")
    cfg = load_config(cfg_file)
    p = Pipeline(cfg, DB(tmp_path / "t.db"))

    def fake_render(sources, segs, out, cfg, cancel=None, mix_tracks=False):
        if len(sources) != len(segs):
            raise ValueError("one source per segment")
        out.write_bytes(b"x")
        return round(sum(h.length for h in segs), 2)

    def fake_frame(src, t, out, width=None):
        from PIL import Image

        out.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (192, 108), (30, 90, 160)).save(out, "JPEG")   # a real (tiny) JPEG
        return out

    monkeypatch.setattr("owae.pipeline.render_short", fake_render)
    monkeypatch.setattr("owae.pipeline.extract_frame", fake_frame)
    p.game_running = lambda: False   # tests never wait for a real Overwatch window
    p.tmp = tmp_path
    return p


def add_clip(pipe, name, hero, seconds=12.0, duration=60.0, status="done"):
    """A clip file plus a source whose stored events give one highlight `seconds` long."""
    f = pipe.tmp / "clips" / f"Overwatch 2 {name}.mp4"
    f.write_bytes(b"v")
    sid = pipe.db.add_source(str(f), 1, 1)
    last = 20 + seconds - 5.5          # pre-roll 3 s + post-roll 2.5 s around the kills
    kills = [20.0, (20 + last) / 2, last] if seconds else []
    pipe.db.update_source(sid, status=status, events={
        "duration": duration, "fps": 60, "kills": kills, "deaths": [], "grapples": [], "is_widow": False,
        "hero": hero})
    return sid


def add_match(pipe, name, duration=600.0, kills=(100.0, 103.0), hud=((5.0, 590.0),), status="done"):
    """A full-match recording, analysed: HUD on screen for most of it, playing Ashe."""
    f = pipe.tmp / "clips" / f"Overwatch 2 {name}.mp4"
    f.write_bytes(b"v")
    sid = pipe.db.add_source(str(f), 1, 1)
    pipe.db.update_source(sid, status=status, events={
        "duration": duration, "fps": 60, "kills": list(kills), "deaths": [], "grapples": [], "is_widow": False,
        "kind": "match", "hud": [list(h) for h in hud], "heroes": [{"start": 5.0, "end": 590.0, "hero": "Ashe"}]})
    return sid


def long_video(pipe, chosen=False):
    """An analysed match plus its rendered long video (files are stand-ins)."""
    from PIL import Image

    sid = add_match(pipe, "2026.11.25 - 00.03.22.01")
    folder = pipe.tmp / "full_matches"
    folder.mkdir(exist_ok=True)
    mp4 = folder / f"long_{sid}.mp4"
    mp4.write_bytes(b"v")
    thumb = pipe.tmp / "data" / "thumbs" / f"long_{sid}.jpg"
    thumb.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (192, 108), (0, 0, 0)).save(thumb, "JPEG")
    vid = pipe.db.add_video(path=str(mp4), thumb=str(thumb), kind="long", status="review", source_id=sid,
                            sources=[sid], parts=[[sid, 4.0, 591.0]], duration=587.0, title="t")
    if chosen:
        t = folder / f"thumb_{vid}.jpg"
        Image.new("RGB", (1280, 720), (200, 100, 0)).save(t, "JPEG")
        pipe.db.update_video(vid, thumb=str(t), thumb_choice={"layout": "headline", "headline": "CLEAN"})
    return vid
