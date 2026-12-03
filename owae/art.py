"""Hero art for thumbnails: images the user keeps in their own folder.

Names like 'Widowmaker.png', 'Widowmaker - Talon.png', or a folder per hero ('D.Va/Nano Cola.png').
Matching ignores case, spaces and punctuation. Cut-outs (transparent background) are cached."""
from __future__ import annotations

import hashlib
import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

IMAGE_EXT = {".png", ".webp", ".jpg", ".jpeg"}


@dataclass
class ArtImage:
    path: Path
    hero: str          # the hero it belongs to (as asked for)
    skin: str          # "" or the part after " - " / the file name inside a hero folder


def norm(name: str) -> str:
    """'Soldier: 76' -> 'soldier76', 'D.Va' -> 'dva', 'Lúcio' -> 'lucio'."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


def split_name(stem: str, hero: str) -> str | None:
    """The skin part of a file name that starts with this hero, or None if it doesn't.
    'Widowmaker - Talon' and 'widowmaker_mythic-witch-1' both start with Widowmaker;
    'widowmakers_fan_art' doesn't."""
    want = norm(hero)
    if not want:
        return None
    name, sep, skin = stem.partition(" - ")
    if sep and norm(name) == want:
        return skin.strip()
    words = [w for w in re.split(r"[\s_\-]+", stem) if w]
    for k in range(1, len(words) + 1):
        joined = norm("".join(words[:k]))
        if joined == want:
            return " ".join(words[k:])
        if not want.startswith(joined):
            return None
    return None


def find_art(hero: str, folder: str | Path) -> list[ArtImage]:
    """Every image of this hero in the art folder, sorted by path. [] if the folder is missing."""
    folder = Path(folder)
    if not hero or not folder.is_dir():
        return []
    want = norm(hero)
    out: list[ArtImage] = []
    for p in sorted(folder.rglob("*")):
        if p.suffix.lower() not in IMAGE_EXT or not p.is_file():
            continue
        rel = p.relative_to(folder)
        if len(rel.parts) > 1:                       # inside a hero folder
            if norm(rel.parts[0]) == want:
                out.append(ArtImage(p, hero, p.stem))
            continue
        skin = split_name(p.stem, hero)
        if skin is not None:
            out.append(ArtImage(p, hero, skin))
    return out


def all_art(folder: str | Path) -> list[ArtImage]:
    """Every image in the art folder, with the hero it's named after (for the Edit dialog's picker)."""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    out = []
    for p in sorted(folder.rglob("*")):
        if p.suffix.lower() not in IMAGE_EXT or not p.is_file():
            continue
        rel = p.relative_to(folder)
        if len(rel.parts) > 1:
            out.append(ArtImage(p, rel.parts[0], p.stem))
        else:
            from .heroes import OW_HEROES

            # the longest hero name it starts with ('Junker Queen' before a shorter match)
            hit = next(((h, s) for h in sorted(OW_HEROES, key=len, reverse=True)
                        if (s := split_name(p.stem, h)) is not None), None)
            if hit:
                out.append(ArtImage(p, hit[0], hit[1]))
            else:
                name, _, skin = p.stem.partition(" - ")
                out.append(ArtImage(p, name.strip(), skin.strip()))
    return out


def _vignette(size: tuple[int, int]):
    """Soft elliptical alpha: solid in the middle, fading to nothing at the edges."""
    from PIL import Image, ImageDraw, ImageFilter

    w, h = size
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).ellipse((w * 0.08, h * 0.04, w * 0.92, h * 0.96), fill=255)
    return m.filter(ImageFilter.GaussianBlur(min(w, h) * 0.08))


BG_MODEL = "isnet-general-use"   # rembg model: good on rendered character art; downloaded once (~180 MB)
_bg_session = None


def remove_background(rgba):
    """The picture with its background made transparent (rembg). Raises if rembg or its model
    isn't available (the model is downloaded on first use)."""
    global _bg_session
    import os

    from .config import ROOT

    # rembg loads pymatting, whose numba functions need a writable cache folder (none inside the .exe).
    # Kept in data/, not Temp: Windows cleaning Temp would mean a ~45 s recompile on the next thumbnail.
    cache = ROOT / "data" / "numba_cache"
    cache.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("NUMBA_CACHE_DIR", str(cache))
    from rembg import new_session, remove

    if _bg_session is None:
        _bg_session = new_session(BG_MODEL)
    return remove(rgba, session=_bg_session).convert("RGBA")


def cutout(img: ArtImage, cache: Path):
    """The image as RGBA with its background gone, trimmed to what's visible.

    Real transparency is kept; otherwise the background is removed (rembg); if that can't run,
    a soft vignette fades the edges for now (not cached, so it's tried again next time)."""
    from PIL import Image

    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    st = img.path.stat()
    key = hashlib.sha1(f"{img.path}|{st.st_mtime}|{st.st_size}|{BG_MODEL}".encode()).hexdigest()
    cached = cache / f"{key}.png"
    if cached.exists():
        return Image.open(cached).convert("RGBA")
    im = Image.open(img.path)
    rgba = im.convert("RGBA")
    has_alpha = rgba.getchannel("A").getextrema()[0] < 250    # also palette PNGs with a transparent entry
    keep = True
    if not has_alpha:
        try:
            rgba = remove_background(rgba)
        except Exception as e:
            if not isinstance(e, ImportError):
                log.exception("background removal failed for %s; using a vignette", img.path)
            rgba.putalpha(_vignette(rgba.size))
            keep = False
    box = rgba.getchannel("A").getbbox()
    if box:
        rgba = rgba.crop(box)
    if keep:
        rgba.save(cached)
    return rgba
