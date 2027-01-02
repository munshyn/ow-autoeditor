"""Reads the Overwatch HUD from a recording and returns kill / death / grapple events.

All coordinates are for a 1920x1080 frame; other resolutions are resized first.

Signals (tuned on the user's own 1080p60 NVIDIA recordings):
* Kill feed (top right): new entries are pushed in at the top. The player's own
  name on the LEFT side of an entry = a kill, on the RIGHT side = a death.
  Two layouts: the 2022-25 feed (LAYOUT_2023) and the 2026 feed of coloured name boxes
  (LAYOUT_2026), each with its own name template.
* Widowmaker grapple (LSHIFT icon, bottom right): white when ready, orange while
  in use / on cooldown. "Ready -> not ready for 2s" = a grapple.
"""
from __future__ import annotations

import contextlib
import queue
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import images
from .heroes import crop as hero_crop, hud_present

W, H = 1920, 1080
FEED = (25, 560, 1150, 1910)          # y0, y1, x0, x1 of the kill feed (incl. its lower death-screen spot)
VICTIM_EDGE_X = 1820                   # name ending right of this = victim side
GRAPPLE_ICON = (918, 978, 1462, 1522)  # whole LSHIFT icon (template area)
GRAPPLE_CORE = (925, 975, 1470, 1515)  # inner area used for the "is white" test
# The HUD isn't always in the same spot: 2022-23 recordings draw it ~15 px right and ~7 px lower,
# and it bobs a few px vertically. The icon is searched for around its usual spot and the
# "is white" test follows wherever it was last seen ready.
GRAPPLE_SEARCH_X, GRAPPLE_SEARCH_Y = 24, 14


@dataclass
class Analysis:
    duration: float
    fps: float
    kills: list[float] = field(default_factory=list)
    deaths: list[float] = field(default_factory=list)
    grapples: list[float] = field(default_factory=list)
    is_widow: bool = False
    feed: str | None = None        # which kill-feed layout matched ("2023" / "2026"), for debugging
    hud: list[list[float]] = field(default_factory=list)        # [start, end] stretches with the HUD on screen
    setup_seen: list[float] = field(default_factory=list)       # times the "PREPARE TO ..." box showed (first minutes)
    replays: list[list[float]] = field(default_factory=list)    # [start, end] of Play of the Game replays: no kills, deaths or hero from them (hud keeps them: the scene stays in the match video)
    portraits: list = field(default_factory=list, repr=False)   # (time, ability-bar crop) for hero detection (not saved)
    chat_crops: list = field(default_factory=list, repr=False)  # (time, chat-box crop) to read with OCR (not saved)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("portraits")
        d.pop("chat_crops")
        return d


def _find_name_hits(feed_gray: np.ndarray, tpl: np.ndarray, thr: float,
                    box: tuple[int, int, int, int] = FEED) -> list[tuple[int, int]]:
    """All non-overlapping matches of the player name in the kill feed, as (x, y) in frame coords."""
    r = cv2.matchTemplate(feed_gray, tpl, cv2.TM_CCOEFF_NORMED)
    hits = []
    for _ in range(8):
        _, mv, _, ml = cv2.minMaxLoc(r)
        if mv < thr:
            break
        hits.append((ml[0] + box[2], ml[1] + box[0]))
        x0, y0 = max(ml[0] - 40, 0), max(ml[1] - 15, 0)
        r[y0:ml[1] + 15, x0:ml[0] + 40] = -1
    return hits


VICTIM_X = (1690, 1905)   # right-aligned victim name area of a kill-feed row
SAME_ENTRY_S = 8.0         # a matching entry seen this recently is the same kill-feed entry


@dataclass(frozen=True)
class FeedLayout:
    name: str                                   # "2023" | "2026"
    box: tuple[int, int, int, int]              # y0, y1, x0, x1 searched for the player name
    victim_edge_x: int                          # a name hit ending right of this is a death
    victim_x: tuple[int, int]                   # x range of the right-aligned victim name


LAYOUT_2023 = FeedLayout("2023", FEED, VICTIM_EDGE_X, VICTIM_X)
# 2026 UI: coloured name boxes; rows from y~78, ~42 px apart; the player's name as killer ends at
# x~1595, victim names start at x~1760. Above the feed: the team-kill counter and NVIDIA's overlay.
LAYOUT_2026 = FeedLayout("2026", (70, 560, 1450, 1910), 1700, (1700, 1895))
LOCK_AFTER_S = 30.0        # from then on, once one layout clearly wins, only it is searched
LOCK_MIN_HITS = 3
LOCK_LEAD = 3              # the winner needs this many times the hits of every other layout


def choose_layout(hits: dict[str, int]) -> str | None:
    """The kill-feed layout this recording uses, once it's clear; None while it isn't."""
    best = max(hits, key=hits.get)
    rest = max((v for k, v in hits.items() if k != best), default=0)
    return best if hits[best] >= LOCK_MIN_HITS and hits[best] >= LOCK_LEAD * rest else None


def feed_hits(frame: np.ndarray, tpl: np.ndarray, layout: FeedLayout, thr: float
              ) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """(kills, deaths): player-name hits (x, y) on the killer side and on the victim side."""
    y0, y1, x0, x1 = layout.box
    gray = cv2.cvtColor(frame[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    hits = _find_name_hits(gray, tpl, thr, layout.box)
    tw = tpl.shape[1]
    return ([h for h in hits if h[0] + tw < layout.victim_edge_x],
            [h for h in hits if h[0] + tw >= layout.victim_edge_x])


def _victim_signature(frame: np.ndarray, y: int, th: int, victim_x: tuple[int, int] = VICTIM_X) -> np.ndarray:
    """Binary mask of the white text on the victim side of a kill-feed row, as a small float image.

    Identifies a kill-feed entry even when the feed moves (death screen) or is hidden for a
    moment (scoreboard), and is insensitive to colour tints like Infra-Sight."""
    roi = frame[max(y - 6, 0):y + th + 6, victim_x[0]:victim_x[1]]
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    return ((hsv[..., 1] < 70) & (hsv[..., 2] > 190)).astype(np.float32)


def _same_entry(a: np.ndarray, b: np.ndarray) -> bool:
    """Same victim text, allowing a few pixels of shift (same entry ~0.98, different names <0.3)."""
    if a.sum() < 20 or b.sum() < 20:
        return False
    padded = cv2.copyMakeBorder(a, 6, 6, 12, 12, cv2.BORDER_CONSTANT, value=0)
    if padded.shape[0] < b.shape[0] or padded.shape[1] < b.shape[1]:
        return False
    return float(cv2.matchTemplate(padded, b, cv2.TM_CCOEFF_NORMED).max()) > 0.6


CONFIRM_SAMPLES = 4        # an entry must be seen this many times...
CONFIRM_SPAN_S = 0.4       # ...over at least this long before it counts (filters slide-in / fade-out frames)


class _EntryTracker:
    """Tracks kill-feed entries over time and reports each real one exactly once."""

    def __init__(self) -> None:
        self.entries: list[dict] = []

    def update(self, rows: list[tuple[int, np.ndarray]], t: float, preexisting: bool = False) -> list[float]:
        """Feed this sample's rows as (y, signature); returns first-seen times of entries confirmed now."""
        self.entries = [e for e in self.entries if t - e["last"] <= SAME_ENTRY_S]
        confirmed: list[float] = []
        used: set[int] = set()
        unmatched: list[tuple[int, np.ndarray]] = []
        # 1) match by text
        for y, sig in rows:
            if sig.sum() < 20:      # unreadable row
                continue
            e = next((e for e in self.entries if id(e) not in used
                      and any(_same_entry(s, sig) for s in e["sigs"])), None)
            if e is None:
                unmatched.append((y, sig))
            else:
                used.add(id(e))
                self._seen(e, y, sig, t, confirmed)
        # 2) same row slot as an entry seen a moment ago = same entry whose look changed
        #    (the feed is see-through, so bright backgrounds bleed into the text)
        for y, sig in unmatched:
            e = next((e for e in self.entries if id(e) not in used
                      and abs(e["y"] - y) <= 6 and t - e["last"] <= 0.35), None)
            if e is None:
                e = {"sigs": [sig], "first": t, "last": t, "y": y, "hits": 1, "counted": preexisting}
                self.entries.append(e)
                used.add(id(e))
            else:
                used.add(id(e))
                self._seen(e, y, sig, t, confirmed)
        return confirmed

    @staticmethod
    def _seen(e: dict, y: int, sig: np.ndarray, t: float, confirmed: list[float]) -> None:
        e["last"], e["y"] = t, y
        e["hits"] += 1
        if len(e["sigs"]) < 8:
            e["sigs"].append(sig)   # keep a few views (glow, tint, bright background) of the same entry
        if not e["counted"] and e["hits"] >= CONFIRM_SAMPLES and t - e["first"] >= CONFIRM_SPAN_S:
            e["counted"] = True
            confirmed.append(e["first"])


CHAT_AREA = (300, 850, 40, 800)       # y0, y1, x0, x1: the chat box on the left, above the portrait (2026 UI)
MAX_CHAT_CROPS = 600
CHAT_MIN_PX = 300                     # thin orange strokes needed to count as a chat line
CHAT_CHANGED_PX = 200                 # pixels that must differ for the chat to count as new


def _text_mask(crop: np.ndarray) -> np.ndarray:
    """Orange global-chat text: thin bright orange strokes. Orange walls and fire are blobs; opening
    the mask keeps the blobs, and taking them away leaves the strokes (and only the edges of blobs)."""
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 0] >= 7) & (hsv[..., 0] <= 19) & (hsv[..., 1] > 110) & (hsv[..., 2] > 170)).astype(np.uint8)
    return m & (1 - cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)))


def _chat_text_like(crop: np.ndarray) -> bool:
    """Does the chat box show orange (global) chat? Team pings are blue, system lines yellow;
    an orange wall gives some stroke-like edges, but they're a small share of all its orange."""
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    every = int(((hsv[..., 0] >= 7) & (hsv[..., 0] <= 19) & (hsv[..., 1] > 110) & (hsv[..., 2] > 170)).sum())
    thin = int(_text_mask(crop).sum())
    return thin >= CHAT_MIN_PX and thin >= 0.25 * every


def _chat_changed(a: np.ndarray, b: np.ndarray) -> bool:
    """New chat text, not the same text jittered by compression: strokes of one that the other
    doesn't have within a couple of pixels."""
    ma, mb = _text_mask(a), _text_mask(b)
    k = np.ones((5, 5), np.uint8)
    diff = int((ma & (1 - cv2.dilate(mb, k))).sum()) + int((mb & (1 - cv2.dilate(ma, k))).sum())
    return diff > CHAT_CHANGED_PX


RESPAWN_AREA = (20, 140, 1450, 1910)   # y0, y1, x0, x1: "RESPAWN IN n" during the killcam and respawn wait
RESPAWN_MATCH = 0.6                    # banner frames score 0.77-1.0, normal play under 0.25


def _orange_mask(img: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    return ((hsv[..., 0] < 22) & (hsv[..., 1] > 110) & (hsv[..., 2] > 150)).astype(np.float32)


def load_mask_template(path: str | Path) -> np.ndarray:
    img = images.read(path)
    if img is None:
        raise FileNotFoundError(f"template missing: {path}")
    return _orange_mask(img)


def respawn_banner(frame: np.ndarray, tpl: np.ndarray) -> bool:
    """Is "RESPAWN IN" showing? Then the HUD on screen is the killcam or the respawn spectate view,
    not the player's own play."""
    y0, y1, x0, x1 = RESPAWN_AREA
    return float(cv2.matchTemplate(_orange_mask(frame[y0:y1, x0:x1]), tpl, cv2.TM_CCOEFF_NORMED).max()) >= RESPAWN_MATCH


REPLAY_AREA = (22, 80, 105, 315)       # y0, y1, x0, x1: "OF THE GAME" in the "PLAY OF THE GAME <HERO>" banner, top left
REPLAY_MATCH = 0.6                     # banner frames score 0.8-1.0, everything else under 0.44
REPLAY_GAP_S = 6.0                     # the banner goes away for a moment when the replay jumps to the next play
REPLAY_PAD_S = 1.0                     # the banner fades in and out


def _white_mask(img: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    return ((hsv[..., 1] < 60) & (hsv[..., 2] > 190)).astype(np.float32)


def load_replay_template(path: str | Path) -> np.ndarray:
    img = images.read(path)
    if img is None:
        raise FileNotFoundError(f"template missing: {path}")
    return _white_mask(img)


def replay_banner(frame: np.ndarray, tpl: np.ndarray) -> bool:
    """Is "PLAY OF THE GAME" showing? Then this is a replay: its kills were counted when they happened,
    or they are someone else's. ("PLAY" isn't checked: Discord's overlay often covers it.)"""
    y0, y1, x0, x1 = REPLAY_AREA
    return float(cv2.matchTemplate(_white_mask(frame[y0:y1, x0:x1]), tpl, cv2.TM_CCOEFF_NORMED).max()) >= REPLAY_MATCH


def replay_stretches(seen: list[float]) -> list[list[float]]:
    """Times the banner was seen -> [start, end] of each replay."""
    out: list[list[float]] = []
    for t in sorted(seen):
        if out and t - out[-1][1] <= REPLAY_GAP_S:
            out[-1][1] = t
        else:
            out.append([t, t])
    return [[round(max(a - REPLAY_PAD_S, 0.0), 2), round(b + REPLAY_PAD_S, 2)] for a, b in out]


SETUP_AREA = (20, 80, 700, 1220)   # y0, y1, x0, x1: the "PREPARE TO ATTACK 0:37" box, top centre
SETUP_MATCH = 0.7                   # "PREPARE TO" words score 0.98-1.0; other text in the box (ESCORT THE PAYLOAD) 0.42-0.47
SETUP_DIGIT_PX = 40                 # orange countdown pixels: real boxes 74-200 ("5.9" is the smallest)
SETUP_LIMIT_S = 240.0               # only the first minutes: later boxes are other rounds


def load_setup_template(path: str | Path) -> np.ndarray:
    tpl = images.read(path, grey=True)
    if tpl is None:
        raise FileNotFoundError(f"template missing: {path}")
    return tpl


def setup_box(frame: np.ndarray, tpl: np.ndarray) -> bool:
    """Is the setup timer box ("PREPARE TO ATTACK" / "DEFEND" + orange countdown) on screen?"""
    y0, y1, x0, x1 = SETUP_AREA
    area = frame[y0:y1, x0:x1]
    _, best, _, (mx, my) = cv2.minMaxLoc(cv2.matchTemplate(cv2.cvtColor(area, cv2.COLOR_BGR2GRAY), tpl,
                                                           cv2.TM_CCOEFF_NORMED))
    if best < SETUP_MATCH:
        return False
    th = tpl.shape[0]
    digits = area[max(my - 4, 0):my + th + 4, mx + tpl.shape[1]:mx + tpl.shape[1] + 260]   # the countdown
    return digits.size > 0 and float(_orange_mask(digits).sum()) >= SETUP_DIGIT_PX


def setup_end(seen: list[float], limit: float = SETUP_LIMIT_S, gap: float = 3.0, pad: float = 0.5,
              play_from: float | None = None) -> float | None:
    """When the match proper starts: `pad` s after the first run of box sightings (gaps < `gap` s)
    that begins within `limit` s. None if there's no such run, or if that run begins after play
    already happened (`play_from`: the first kill or death): then it's a later round's box and
    round 1's was missed, so nothing played may be cut."""
    run: list[float] = []
    for t in sorted(seen):
        if run and t - run[-1] >= gap:
            break
        if not run and (t > limit or (play_from is not None and t > play_from)):
            return None
        run.append(t)
    return round(run[-1] + pad, 2) if run else None


def _stretches(times: list[float], period: float) -> list[list[float]]:
    """Times the HUD was seen (one check every `period` s) -> [start, end] stretches. Consecutive
    checks join; a stretch ends half a period after its last check."""
    out: list[list[float]] = []
    for t in times:
        if out and t - out[-1][1] <= period * 1.01 + 1e-9:
            out[-1][1] = t
        else:
            out.append([t, t])
    return [[round(a, 2), round(b + period / 2, 2)] for a, b in out]


MIN_DEATH_GAP_S = 8.0      # you can't die twice within a respawn timer



def _sampled_frames(cap, step: int, seen: list[int]):
    """Every `step`-th frame as (index, ok, frame), decoded on a second thread so decoding and the HUD
    checks run at the same time (~30% faster; OpenCV releases the GIL). seen[0] = frames read."""
    q: queue.Queue = queue.Queue(maxsize=16)
    stop = threading.Event()

    def put(item) -> None:
        while not stop.is_set():
            try:
                q.put(item, timeout=0.2)
                return
            except queue.Full:
                pass

    def reader() -> None:
        k = 0
        try:
            while not stop.is_set() and cap.grab():
                if k % step == 0:
                    ok, fr = cap.retrieve()
                    put((k, ok, fr))
                    if not ok:
                        break
                k += 1
        finally:
            seen[0] = k
            put(None)

    t = threading.Thread(target=reader, daemon=True, name="decode")
    t.start()
    try:
        while (item := q.get()) is not None:
            yield item
    finally:
        stop.set()
        t.join()


def _load_name(path: str | Path) -> np.ndarray:
    tpl = images.read(path, grey=True)
    if tpl is None:
        raise FileNotFoundError(f"the picture of your name can't be read: {path}. Set it again in Settings, Your name")
    return tpl


def analyze(
    video: str | Path,
    name_tpl_path: str | Path | None,
    grapple_tpl_path: str | Path,
    samples_per_second: float = 10,
    name_threshold: float = 0.70,
    progress: Callable[[float], None] | None = None,
    name_tpl_2026_path: str | Path | None = None,
    respawn_tpl_path: str | Path | None = None,
    setup_tpl_path: str | Path | None = None,
    replay_tpl_path: str | Path | None = None,
) -> Analysis:
    respawn_tpl = load_mask_template(respawn_tpl_path) if respawn_tpl_path else None
    setup_tpl = load_setup_template(setup_tpl_path) if setup_tpl_path else None
    setup_seen: list[float] = []
    replay_tpl = load_replay_template(replay_tpl_path) if replay_tpl_path else None
    replay_seen: list[float] = []
    if not name_tpl_path and not name_tpl_2026_path:
        raise FileNotFoundError("The app doesn't know your in-game name yet. Add it in Settings, Your name")
    grapple_tpl = images.read(grapple_tpl_path, grey=True)
    if grapple_tpl is None:
        raise FileNotFoundError("HUD template images are missing (see config.yaml)")
    # each layout: its template and its own kill / death trackers
    feeds = [{"layout": layout, "tpl": _load_name(path), "kill": _EntryTracker(), "death": _EntryTracker(), "hits": 0}
             for layout, path in ((LAYOUT_2023, name_tpl_path), (LAYOUT_2026, name_tpl_2026_path)) if path]
    locked = False

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise RuntimeError(f"cannot open video: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 1
    step = max(1, round(fps / samples_per_second))

    samples: list[tuple[float, float]] = []   # t, grapple-icon whiteness
    widow_t: list[float] = []                 # times the grapple icon was up and ready
    kills_t: list[float] = []
    deaths_t: list[float] = []
    portraits: list[tuple[float, np.ndarray]] = []
    hud_every = max(1, round(samples_per_second / 2))          # HUD checked every 0.5 s
    hud_t: list[float] = []                                     # times the HUD was seen
    chat_every = max(1, round(samples_per_second))              # the chat box is looked at once a second
    chat_crops: list[tuple[float, np.ndarray]] = []
    gdx = gdy = 0                       # where the grapple icon was last seen, relative to GRAPPLE_ICON
    gy0, gy1, gx0, gx1 = GRAPPLE_ICON
    sy0, sx0 = max(gy0 - GRAPPLE_SEARCH_Y, 0), max(gx0 - GRAPPLE_SEARCH_X, 0)
    portrait_every = max(1, round(2 * samples_per_second))   # one portrait every 2 s
    first = True
    seen = [0]                          # frames read, for the duration
    frames = _sampled_frames(cap, step, seen)
    with contextlib.closing(frames):    # a stop (Cancelled) or a break ends the reader thread too
        for i, ok, f in frames:
            if not ok:
                break
            if f.shape[1] != W or f.shape[0] != H:
                f = cv2.resize(f, (W, H), interpolation=cv2.INTER_AREA)
            t = i / fps
            if not locked and len(feeds) > 1 and t >= LOCK_AFTER_S:
                win = choose_layout({fd["layout"].name: fd["hits"] for fd in feeds})
                if win:
                    feeds = [fd for fd in feeds if fd["layout"].name == win]
                    locked = True
            for fd in feeds:
                lay, th = fd["layout"], fd["tpl"].shape[0]
                mine, dead = feed_hits(f, fd["tpl"], lay, name_threshold)
                fd["hits"] += len(mine) + len(dead)
                # entries already on screen when the clip starts happened before it: remember, don't count
                kills_t += fd["kill"].update([(y, _victim_signature(f, y, th, lay.victim_x)) for _, y in mine],
                                             t, preexisting=first)
                deaths_t += fd["death"].update([(y, _victim_signature(f, y, th, lay.victim_x)) for _, y in dead],
                                               t, preexisting=first)
            first = False

            area = cv2.cvtColor(f[sy0:gy1 + GRAPPLE_SEARCH_Y, sx0:gx1 + GRAPPLE_SEARCH_X], cv2.COLOR_BGR2GRAY)
            _, best, _, loc = cv2.minMaxLoc(cv2.matchTemplate(area, grapple_tpl, cv2.TM_CCOEFF_NORMED))
            if best > 0.75:   # icon visible and ready: remember where it is
                gdx, gdy = loc[0] + sx0 - gx0, loc[1] + sy0 - gy0
            core = cv2.cvtColor(f[GRAPPLE_CORE[0] + gdy:GRAPPLE_CORE[1] + gdy,
                                  GRAPPLE_CORE[2] + gdx:GRAPPLE_CORE[3] + gdx], cv2.COLOR_BGR2HSV)
            white = float(((core[..., 1] < 50) & (core[..., 2] > 190)).mean())
            if white > 0.25 and best > 0.75:
                widow_t.append(t)
            samples.append((t, white))
            n = len(samples)
            if (n - 1) % chat_every == 0:
                y0, y1, x0, x1 = CHAT_AREA
                crop = f[y0:y1, x0:x1]
                # new text, not the game moving behind the same text
                if _chat_text_like(crop) and (not chat_crops or _chat_changed(crop, chat_crops[-1][1])):
                    chat_crops.append((t, crop.copy()))
                    if len(chat_crops) > MAX_CHAT_CROPS:     # keep the newest: end-of-match chat is the best
                        chat_crops.pop(0)
            if n % portrait_every == 1 or (n - 1) % hud_every == 0:
                bar = hero_crop(f)
                if n % portrait_every == 1:
                    portraits.append((t, bar))
                if (n - 1) % hud_every == 0 and setup_tpl is not None and t <= SETUP_LIMIT_S and setup_box(f, setup_tpl):
                    setup_seen.append(round(t, 2))
                if (n - 1) % hud_every == 0 and replay_tpl is not None and replay_banner(f, replay_tpl):
                    replay_seen.append(t)
                if (n - 1) % hud_every == 0 and hud_present(bar) and not (
                        respawn_tpl is not None and respawn_banner(f, respawn_tpl)):
                    hud_t.append(t)
            if progress and len(samples) % 50 == 0:
                progress(i / total)
    cap.release()
    i = seen[0]

    replays = replay_stretches(replay_seen)

    def live(t: float) -> bool:
        return not any(a <= t <= b for a, b in replays)

    if replays and any(live(t) for t in hud_t):   # a clip of only the replay was saved on purpose: count it all
        kills_t, deaths_t, widow_t = ([t for t in ts if live(t)] for ts in (kills_t, deaths_t, widow_t))
        samples = [s for s in samples if live(s[0])]
        portraits = [p for p in portraits if live(p[0])]
    else:
        replays = []

    deaths: list[float] = []
    for d in sorted(deaths_t):
        if not deaths or d - deaths[-1] >= MIN_DEATH_GAP_S:
            deaths.append(round(d, 2))
    best = max(feeds, key=lambda fd: fd["hits"])
    res = Analysis(duration=i / fps, fps=fps, kills=[round(k, 2) for k in sorted(kills_t)], deaths=deaths,
                   feed=best["layout"].name if best["hits"] else None, hud=_stretches(hud_t, hud_every / samples_per_second),
                   portraits=portraits, chat_crops=chat_crops, setup_seen=setup_seen, replays=replays)
    if not samples:
        return res

    # --- Widowmaker grapple
    res.is_widow = len(widow_t) >= 5
    if res.is_widow:
        need = int(2 * samples_per_second)       # not-white for 2s
        ready_run, k = 0, 0
        while k < len(samples):
            t, white = samples[k]
            if white > 0.25:
                ready_run += 1
            elif ready_run >= samples_per_second / 2:
                seg = [s[1] for s in samples[k:k + need]]
                if len(seg) == need and sum(w < 0.25 for w in seg) >= need * 0.85:
                    res.grapples.append(round(t, 2))
                    ready_run = 0
            k += 1
    return res
