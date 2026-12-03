"""Thumbnails for long videos, in the style of big Overwatch channels.

A gameplay frame (the map; a bright burst when there's none) behind a large hero cut-out, plus one or two of: a chat bar
("[Name]: text"), a big italic headline, a stat card. Made with Pillow on this PC; nothing online."""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, fields
from pathlib import Path

log = logging.getLogger(__name__)

W, H = 1280, 720
TINT = 0.12                 # how much of the palette colour is laid over the gameplay frame
STYLE = 3                   # bump when the look changes: saved suggestions are then made again
LAYOUTS = ("chat", "headline_stat", "chat_stat", "headline")
PALETTES = {"purple": ((88, 38, 168), (230, 120, 255)), "gold": ((150, 90, 10), (255, 214, 90)),
            "red": ((140, 20, 30), (255, 110, 80)), "blue": ((20, 60, 150), (90, 190, 255))}   # (outer, centre)
FONT_HEAVY = "C:/Windows/Fonts/impact.ttf"
FONT_BOLD = "C:/Windows/Fonts/segoeuib.ttf"
ENEMY, TEAM = (255, 140, 30), (60, 170, 255)


@dataclass
class ThumbSpec:
    layout: str                 # "chat" | "headline_stat" | "chat_stat" | "headline"
    palette: str = "purple"
    art: str | None = None      # path of the hero image (None: use the frame)
    chat_name: str = ""
    chat_text: str = ""
    chat_team: bool = False     # the chat line's colour: True blue (team chat), False orange (global)
    headline: str = ""
    stat_value: str = ""
    stat_label: str = ""
    frame: str | None = None    # a frame of the video: the background (behind the hero art, if any)
    map_bg: bool = True         # with hero art: the gameplay frame behind it (False: the colour burst)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "ThumbSpec":
        d = d if isinstance(d, dict) else {}
        text = lambda k: "" if d.get(k) is None else str(d.get(k))[:120]
        path = lambda k: d.get(k) if isinstance(d.get(k), str) and d.get(k) else None
        team = d.get("chat_team")
        flag = lambda v: v.strip().lower() in ("1", "true", "yes", "on") if isinstance(v, str) else bool(v)
        return ThumbSpec(
            layout=d.get("layout") if isinstance(d.get("layout"), str) and d.get("layout") in LAYOUTS else "chat",
            palette=d.get("palette") if isinstance(d.get("palette"), str) and d.get("palette") in PALETTES else "purple",
            art=path("art"), frame=path("frame"),
            chat_name=text("chat_name"), chat_text=text("chat_text"),
            chat_team=flag(team), map_bg=flag(d.get("map_bg", True)),
            headline=text("headline"), stat_value=text("stat_value"), stat_label=text("stat_label"))


def _font(path: str, size: int):
    from PIL import ImageFont

    try:
        return ImageFont.truetype(path, size)
    except OSError:
        return ImageFont.load_default(size)


def _fit(text: str, path: str, max_size: int, min_size: int, width: int):
    """The biggest font (max..min) that fits `text` in `width`; at min size the text is cut with '…'."""
    from PIL import ImageDraw, Image

    d = ImageDraw.Draw(Image.new("L", (1, 1)))
    for size in range(max_size, min_size - 1, -2):
        f = _font(path, size)
        if d.textlength(text, font=f) <= width:
            return f, text
    f = _font(path, min_size)
    while text and d.textlength(text + "…", font=f) > width:
        text = text[:-1]
    return f, text + "…"


def _burst(palette: str):
    """Radial gradient from the palette's centre colour to its outer colour, with soft rays."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    outer, centre = (np.array(c, np.float32) for c in PALETTES[palette])
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    cx, cy = W * 0.62, H * 0.42
    r = np.clip(np.hypot((xx - cx) / W, (yy - cy) / H) / 0.75, 0, 1)[..., None]
    img = Image.fromarray((centre * (1 - r) + outer * r).astype(np.uint8), "RGB")
    rays = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(rays)
    import math
    for i in range(16):
        a0, a1 = math.tau * i / 16, math.tau * (i + 0.45) / 16
        d.polygon([(cx, cy), (cx + 2000 * math.cos(a0), cy + 2000 * math.sin(a0)),
                   (cx + 2000 * math.cos(a1), cy + 2000 * math.sin(a1))], fill=48)
    rays = rays.filter(ImageFilter.GaussianBlur(6))
    return Image.composite(Image.new("RGB", (W, H), tuple(int(c) for c in centre)), img, rays)


def _frame_bg(frame: str, palette: str):
    from PIL import Image, ImageFilter, ImageOps

    im = ImageOps.fit(Image.open(frame).convert("RGB"), (W, H))
    im = im.filter(ImageFilter.GaussianBlur(2))
    return Image.blend(im, Image.new("RGB", (W, H), PALETTES[palette][0]), TINT)


def _hero(base, spec: ThumbSpec, cache: Path) -> None:
    from PIL import Image, ImageFilter

    from .art import ArtImage, cutout

    try:
        cut = cutout(ArtImage(Path(spec.art), "", ""), cache)
    except Exception:
        log.exception("could not use hero art %s", spec.art)
        return
    h = int(H * 1.15)
    w = int(cut.width * h / cut.height)
    if w > 760:                                     # wide art: fit the width instead
        w, h = 760, int(cut.height * 760 / cut.width)
    cut = cut.resize((max(w, 1), max(h, 1)), Image.LANCZOS)
    cx = 640 if spec.layout == "headline" else 820
    x, y = int(cx - w / 2), 24 if h > H else H - h          # head in view, cropped at the bottom
    edge = cut.getchannel("A").filter(ImageFilter.MaxFilter(13))
    base.paste(Image.new("RGB", cut.size, (14, 10, 22)), (x, y), edge)
    base.paste(cut, (x, y), cut)


def _chat(base, spec: ThumbSpec) -> None:
    from PIL import Image, ImageDraw

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    text = f"[{spec.chat_name}]: {spec.chat_text}" if spec.chat_name else spec.chat_text
    f, text = _fit(text, FONT_BOLD, 54, 28, 1150)
    right = min(1240, max(560, int(72 + d.textlength(text, font=f) + 34)))   # the bar hugs its text
    d.rounded_rectangle((40, 560, right, 680), radius=14, fill=(12, 12, 18, 200), outline=(255, 255, 255, 60), width=2)
    cy = 620
    colour = TEAM if spec.chat_team else ENEMY      # like the game: the whole line in the chat's colour
    d.text((74, cy + 2), text, font=f, fill=(0, 0, 0, 160), anchor="lm")
    d.text((72, cy), text, font=f, fill=(*colour, 255), anchor="lm")
    base.paste(layer, (0, 0), layer)


def _headline(base, text: str) -> None:
    import numpy as np
    from PIL import Image, ImageDraw

    text = text.upper()
    f, text = _fit(text, FONT_HEAVY, 190, 60, 760)
    pad = 16
    probe = ImageDraw.Draw(Image.new("L", (1, 1)))
    l, t, r, b = probe.textbbox((0, 0), text, font=f, stroke_width=10)
    tw, th = r - l + 2 * pad, b - t + 2 * pad
    fill_mask = Image.new("L", (tw, th), 0)
    ImageDraw.Draw(fill_mask).text((pad - l, pad - t), text, font=f, fill=255)
    stroke_mask = Image.new("L", (tw, th), 0)
    ImageDraw.Draw(stroke_mask).text((pad - l, pad - t), text, font=f, fill=255, stroke_width=10, stroke_fill=255)
    g = np.linspace(0, 1, th, dtype=np.float32)[:, None, None]
    top, bot = np.array((255, 236, 90), np.float32), np.array((255, 140, 20), np.float32)
    grad = Image.fromarray(np.broadcast_to(top * (1 - g) + bot * g, (th, tw, 3)).astype(np.uint8), "RGB")
    word = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    word.paste(Image.new("RGB", (tw, th), (20, 10, 0)), (0, 0), stroke_mask)
    word.paste(grad, (0, 0), fill_mask)
    s = 0.2                                          # lean to the right: italic
    word = word.transform((tw + int(s * th), th), Image.AFFINE, (1, s, -s * th, 0, 1, 0), Image.BICUBIC)
    base.paste(word, (40, 30), word)


def _stat(base, value: str, label: str, box: tuple[int, int, int, int]) -> None:
    from PIL import Image, ImageDraw

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = box
    d.rounded_rectangle(box, radius=12, fill=(10, 12, 20, 210), outline=(255, 255, 255, 50), width=2)
    vf, value = _fit(value, FONT_HEAVY, 130, 40, x1 - x0 - 40)
    d.text(((x0 + x1) / 2, y0 + (y1 - y0) * 0.42), value, font=vf, fill=(255, 255, 255, 255), anchor="mm")
    lf, label = _fit(label.upper(), FONT_BOLD, 30, 16, x1 - x0 - 30)
    d.text(((x0 + x1) / 2, y1 - 30), label, font=lf, fill=(200, 205, 220, 255), anchor="mm")
    base.paste(layer, (0, 0), layer)


def compose(spec: ThumbSpec, cache: Path):
    """The thumbnail for a spec, as an RGB 1280x720 image."""
    use_art = bool(spec.art) and Path(spec.art).exists()
    if spec.frame and Path(spec.frame).exists() and (spec.map_bg or not use_art):   # the map, also behind the hero
        base = _frame_bg(spec.frame, spec.palette)
    else:
        base = _burst(spec.palette)
    if use_art:
        _hero(base, spec, Path(cache))
    if spec.layout in ("chat", "chat_stat") and (spec.chat_text or spec.chat_name):
        _chat(base, spec)
    if spec.layout in ("headline_stat", "headline") and spec.headline:
        _headline(base, spec.headline)
    if spec.layout == "headline_stat" and spec.stat_value:
        _stat(base, spec.stat_value, spec.stat_label, (40, 330, 380, 520))
    if spec.layout == "chat_stat" and spec.stat_value:
        _stat(base, spec.stat_value, spec.stat_label, (40, 40, 380, 230))
    return base


def save_jpeg(img, path: Path) -> Path:
    """JPEG under YouTube's 2 MB thumbnail limit."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for q in (90, 80, 70, 60):
        img.save(path, "JPEG", quality=q, optimize=True)
        if path.stat().st_size < 2_000_000:
            break
    return path


# Suggestions --------------------------------------------------------------------------
BAD_PREFIX = ("fuck", "shit", "bitch", "cunt", "nigg", "retard", "whore", "motherf")
BAD_EXACT = {"ass", "asshole", "dick", "fag", "fags", "faggot", "kys", "slut"}
HEADLINES = ["LOCKED IN", "1V5", "TOO EASY", "NEW SKIN", "CLEAN", "UNSTOPPABLE"]


def mask(text: str) -> str:
    """Swear words become **** (as the reference thumbnails do)."""
    import re

    def one(m):
        w = m.group(0).lower()
        return "****" if w in BAD_EXACT or w.startswith(BAD_PREFIX) else m.group(0)
    return re.sub(r"[A-Za-z]+", one, text)


def best_chat(chat: list[dict]) -> dict | None:
    """The chat line for a thumbnail: enemy chat first, then the longest (3 to 60 characters)."""
    ok = [c for c in chat or [] if 3 <= len((c.get("text") or "").strip()) <= 60]
    if not ok:
        return None
    # enemy lines first; then whole sentences that fit a thumbnail (OCR can cut long lines at the edge)
    def rank(c):
        t = c["text"].strip()
        return (not c.get("team"), t[-1:] in ".!?", 8 <= len(t) <= 40, len(t) if len(t) <= 40 else -len(t))
    return max(ok, key=rank)


import re  # noqa: E402


def suggest_thumbs(info: dict, art: list[str], frame: str | None, headlines: list[str], seed: int) -> list[ThumbSpec]:
    """4 suggestions: chat bar, headline + stat, chat bar + stat, big headline. Without chat the chat
    layouts become headline ones (with other headlines), so the 4 still differ."""
    bank = [h for h in (headlines or []) if h.strip()] or HEADLINES
    pal = list(PALETTES)
    kills, deaths = int(info.get("kills") or 0), int(info.get("deaths") or 0)
    chat = best_chat(info.get("chat") or [])
    out = []
    for i, layout in enumerate(LAYOUTS):
        if not chat:
            layout = {"chat": "headline_stat", "chat_stat": "headline"}.get(layout, layout)
        s = ThumbSpec(layout=layout, palette=pal[(seed + i) % 4], frame=frame,
                      art=art[(seed + i) % len(art)] if art else None,
                      headline=bank[(seed + i) % len(bank)])
        if chat:
            words = re.sub(r"^\([A-Za-z ]+\)\s*[:;]\s*", "", chat["text"].strip())   # "(Arabic): ..." -> the words
            s.chat_name, s.chat_text, s.chat_team = chat["name"], mask(words), bool(chat.get("team"))
        if layout == "headline_stat":
            s.stat_value, s.stat_label = (str(kills), "FINAL BLOWS") if kills else ("FULL", "MATCH")
        if layout == "chat_stat":
            s.stat_value, s.stat_label = ((f"{kills}-{deaths}", "K-D") if deaths else
                                          (str(kills), "FINAL BLOWS") if kills else ("FULL", "MATCH"))
        out.append(s)
    return out
