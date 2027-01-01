"""Reading text off the screen with Windows' built-in OCR engine (offline, no models to download).

Used for chat lines (thumbnail chat bar) and the map name (titles). When the engine or its Python
bindings aren't there, everything returns nothing and the rest of the app carries on."""
from __future__ import annotations

import asyncio
import difflib
import logging
import re
import threading
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

log = logging.getLogger(__name__)

_engine = None
_checked = False
_local = threading.local()   # one engine per thread: an engine reads one image at a time

MAP_AREA = (10, 70, 1000, 1910)    # y0, y1, x0, x1: the scoreboard header on the death screen ("ESCORT | WATCHPOINT: GIBRALTAR")
SYSTEM_NAMES = {"ATHENA", "SYSTEM", "TEAM", "MATCH"}
MAPS = ["WATCHPOINT: GIBRALTAR", "KING'S ROW", "NUMBANI", "PARAÍSO", "ILIOS", "OASIS", "BUSAN", "LIJIANG TOWER",
        "NEPAL", "ANTARCTIC PENINSULA", "SAMOA", "CIRCUIT ROYAL", "DORADO", "HAVANA", "JUNKERTOWN", "RIALTO",
        "ROUTE 66", "SHAMBALI MONASTERY", "BLIZZARD WORLD", "EICHENWALDE", "HOLLYWOOD", "MIDTOWN", "COLOSSEO",
        "ESPERANÇA", "NEW QUEEN STREET", "RUNASAPI", "NEW JUNK CITY", "SURAVASA", "AATLIS", "HANAOKA",
        "THRONE OF ANUBIS"]
# "[NAME (HERO)] text": players always show their hero in brackets; system lines ([ATHENA]) don't.


def available() -> bool:
    """Is Windows OCR usable here (bindings installed, an English recogniser present)?"""
    global _engine, _checked
    if not _checked:
        _checked = True
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine

            _engine = OcrEngine.try_create_from_language(Language("en-US"))
            _local.engine = _engine
        except Exception as e:      # not Windows, bindings missing, no language pack
            log.info("Windows OCR not available: %s", e)
            _engine = None
    return _engine is not None


def _thread_engine():
    if getattr(_local, "engine", None) is None:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine

        _local.engine = OcrEngine.try_create_from_language(Language("en-US"))
    return _local.engine


def read_many_with_colour(crops: list[np.ndarray], scale: int = 2, workers: int = 3) -> list[list]:
    """read_lines_with_colour for many images, a few at a time (each thread has its own engine)."""
    if not crops or not available():
        return [[] for _ in crops]
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ocr") as ex:
        return list(ex.map(lambda c: read_lines_with_colour(c, scale), crops))


async def _ocr(img: np.ndarray):
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    ok, buf = cv2.imencode(".png", img)
    stream = InMemoryRandomAccessStream()
    w = DataWriter(stream)
    w.write_bytes(bytes(buf))
    await w.store_async()
    await w.flush_async()
    w.detach_stream()
    stream.seek(0)
    bmp = await (await BitmapDecoder.create_async(stream)).get_software_bitmap_async()
    return await _thread_engine().recognize_async(bmp)


async def _recognize(img: np.ndarray) -> list[tuple[str, tuple[float, float, float, float]]]:
    res = await _ocr(img)
    out = []
    for line in res.lines:
        rs = [wd.bounding_rect for wd in line.words]
        x0, y0 = min(r.x for r in rs), min(r.y for r in rs)
        x1, y1 = max(r.x + r.width for r in rs), max(r.y + r.height for r in rs)
        out.append((line.text, (x0, y0, x1 - x0, y1 - y0)))
    return out


def _prep(img_bgr: np.ndarray, scale: int) -> np.ndarray:
    """Coloured UI text on a busy game: brightest channel, enlarged, dark text on light."""
    m = img_bgr.max(axis=2)
    return 255 - cv2.resize(m, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


def _lines(img_bgr: np.ndarray, scale: int) -> list[tuple[str, tuple[float, float, float, float]]]:
    if not available() or img_bgr is None or img_bgr.size == 0:
        return []
    try:
        found = asyncio.run(_recognize(_prep(img_bgr, scale)))
    except Exception:
        log.exception("OCR failed")
        return []
    # OCR sometimes splits one chat line in two: join pieces on the same row
    found.sort(key=lambda x: (x[1][1], x[1][0]))
    rows: list[list] = []
    for text, box in found:
        if rows and abs(rows[-1][1][1] - box[1]) < 12 * scale / 3:
            r = rows[-1]
            x0, y0 = min(r[1][0], box[0]), min(r[1][1], box[1])
            x1 = max(r[1][0] + r[1][2], box[0] + box[2])
            y1 = max(r[1][1] + r[1][3], box[1] + box[3])
            r[0] = f"{r[0]} {text}" if box[0] >= r[1][0] else f"{text} {r[0]}"
            r[1] = (x0, y0, x1 - x0, y1 - y0)
        else:
            rows.append([text, box])
    return [(t, tuple(v / scale for v in b)) for t, b in rows]


def read_words(img_bgr: np.ndarray, scale: int = 3) -> list[tuple[str, tuple[float, float, float, float]]]:
    """Every word with its box (x, y, w, h) in the image ([] when OCR isn't available)."""
    if not available() or img_bgr is None or img_bgr.size == 0:
        return []
    try:
        res = asyncio.run(_ocr(_prep(img_bgr, scale)))
    except Exception:
        log.exception("OCR failed")
        return []
    return [(w.text, tuple(v / scale for v in (w.bounding_rect.x, w.bounding_rect.y,
                                               w.bounding_rect.width, w.bounding_rect.height)))
            for line in res.lines for w in line.words]


def read_lines(img_bgr: np.ndarray, scale: int = 3) -> list[str]:
    """Text lines in the image, top to bottom ([] when OCR isn't available)."""
    return [t for t, _ in _lines(img_bgr, scale)]


def read_lines_with_colour(img_bgr: np.ndarray, scale: int = 3) -> list[tuple[str, tuple[int, int, int]]]:
    """Text lines with the colour (BGR) of the coloured text at the start of each line (the name)."""
    out = []
    hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
    for text, (x, y, w, h) in _lines(img_bgr, scale):
        x0, y0 = max(int(x), 0), max(int(y), 0)
        x1, y1 = min(int(x + max(w * 0.4, 10)), img_bgr.shape[1]), min(int(y + h), img_bgr.shape[0])
        reg, hr = img_bgr[y0:y1, x0:x1], hsv[y0:y1, x0:x1]
        mask = (hr[..., 1] > 80) & (hr[..., 2] > 120) if reg.size else None
        if mask is not None and mask.sum() >= 5:
            col = tuple(int(v) for v in np.median(reg[mask], axis=0))
        else:
            col = (220, 220, 220)
        out.append((text, col))
    return out


def _similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.upper(), b.upper()).ratio()


# typed global chat in the chat box: "• [Name]: text". OCR reads the brackets loosely: "(", "{", and the
# closing one as "l", "J", "I", "1" or "|" glued to the name
GLOBAL_LINE = re.compile(r"^[^\w\[\(\{]*[\[\(\{|]\s*(?P<name>[^\]\)\}\[\(\{:;\s]{1,24})\s*(?P<close>[\]\)\}])?\s*[:;]\s*(?P<text>.+)$")


def is_orange(bgr: tuple[int, int, int]) -> bool:
    """The orange of global chat (about RGB 214,140,79); not the yellow of system lines or the red of enemies."""
    h, s, _ = cv2.cvtColor(np.uint8([[bgr]]), cv2.COLOR_BGR2HSV)[0, 0]
    return 7 <= int(h) <= 19 and int(s) >= 100


def parse_chat(lines: list[tuple[str, tuple[int, int, int]]], t: float, own_name: str = "") -> list[dict]:
    """(text, BGR colour of the line) -> global chat lines {t, name, text, team=False}: what players typed
    in the orange global chat. Dropped: team pings ("Name (Hero): ..."), system lines, subtitles, the
    player's own lines."""
    out = []
    for text, bgr in lines:
        if not is_orange(bgr):
            continue
        m = GLOBAL_LINE.match(text.strip())
        if not m:
            continue
        name = m.group("name")
        if not m.group("close") and len(name) > 2 and name[-1] in "lJI1|":   # "]" read as a letter
            name = name[:-1]
        name = re.sub(r"[^\w#]", "", name)
        body = m.group("text").strip()
        if not name or name.upper() in SYSTEM_NAMES or len(body) < 1:
            continue
        if own_name and _similar(name, own_name) >= 0.7:
            continue
        out.append({"t": t, "name": name, "text": body, "team": False})
    return out


def dedupe_chat(items: list[dict], within: float = 20.0) -> list[dict]:
    """A line stays on screen for a while: the same name + text within `within` s counts once."""
    out: list[dict] = []
    for c in sorted(items, key=lambda c: c["t"]):   # OCR misreads a letter here and there: near-same counts
        if any(c["t"] - o["t"] <= within and _similar(c["text"], o["text"]) >= 0.75 for o in out):
            continue
        out.append(c)
    return out


def match_map(text: str) -> str | None:
    """The map named in an OCR'd scoreboard header, or None. Tolerates OCR slips ('IWATCHPOINT')."""
    up = re.sub(r"\s+", " ", (text or "").upper())
    best, score = None, 0.0
    for name in MAPS:
        n = len(name)
        for i in range(0, max(1, len(up) - n + 1)):
            r = difflib.SequenceMatcher(None, up[i:i + n], name).ratio()
            if r > score:
                best, score = name, r
    if score < 0.8:
        return None
    return " ".join(w.lower() if w == "OF" else w.capitalize() for w in best.split())
