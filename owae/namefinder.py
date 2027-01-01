"""Finds the player's name in their own recordings, so nobody has to crop it by hand.

Kills are found by matching a small picture of the player's name in the kill feed (see analyzer.py).
The player types their name once; Windows OCR looks for it in the kill feed of their newest
recordings, and the picture is cut from where it was read. It is kept in data/name/2026.png.
"""
from __future__ import annotations

import difflib
import logging
import re
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import ocr
from .analyzer import H, LAYOUT_2026, W
from .config import Config

log = logging.getLogger(__name__)

MAX_RECORDINGS = 12        # newest first
FRAMES_PER_RECORDING = 60  # spread over the recording (an entry stays on screen for several seconds)
ENOUGH = 3                 # exact sightings, this many seconds apart: stop looking
APART_S = 10.0
CUT_H = (8, 18)            # height of a name in the 2026 feed; taller OCR boxes caught something else too
LETTER_GAP = 4
LOOKALIKE = str.maketrans({"O": "0", "I": "1", "L": "1", "|": "1"})


# where the picture is kept -------------------------------------------------------
def name_folder(cfg: Config) -> Path:
    return cfg.path(cfg["data_dir"]) / "name"


def name_picture(cfg: Config, feed: str) -> Path | None:
    """The player's name as the "2026" or "2023" kill feed draws it, or None when it isn't set up.
    Older config.yaml files name the picture themselves."""
    mine = name_folder(cfg) / f"{feed}.png"
    if mine.exists():
        return mine
    named = cfg.get("name_template_2026" if feed == "2026" else "name_template")
    return cfg.path(named) if named and cfg.path(named).exists() else None


def save_name_picture(cfg: Config, tpl: np.ndarray) -> Path:
    out = name_folder(cfg) / "2026.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(cv2.imencode(".png", tpl)[1].tobytes())
    return out


# reading names -------------------------------------------------------------------
def clean_name(name: str) -> str:
    """What was typed, without the BattleTag number: " Laggerw#2231 " -> "Laggerw"."""
    return name.split("#", 1)[0].strip()


def _key(name: str) -> str:
    plain = unicodedata.normalize("NFKD", clean_name(name)).upper()
    return re.sub(r"[^A-Z0-9|]", "", plain).translate(LOOKALIKE)


def readable(name: str) -> bool:
    """Can the (English) OCR read this name at all?"""
    letters = [c for c in unicodedata.normalize("NFKD", clean_name(name)) if c.isalnum()]
    return bool(letters) and all(c.isascii() for c in letters)


def same_name(read: str, name: str) -> float:
    """1.0 = the same name, 0.8 and up = the same but for a misread letter, 0 = someone else."""
    a, b = _key(read), _key(name)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    r = difflib.SequenceMatcher(None, a, b).ratio()
    return r if len(b) >= 5 and len(a) == len(b) and r >= 0.8 else 0.0


@dataclass
class Found:
    template: np.ndarray     # grey picture of the name, as the analyzer matches it
    preview: np.ndarray      # the kill-feed row it was cut from, to show the player


@dataclass
class _Sighting:
    score: float
    feed: np.ndarray         # grey kill-feed area of that frame
    template: np.ndarray
    preview: np.ndarray


def _look(frame: np.ndarray, name: str) -> _Sighting | None:
    """The name in this frame's kill feed, if OCR can read it there."""
    y0, y1, x0, x1 = LAYOUT_2026.box
    area = frame[y0:y1, x0:x1]
    best = None
    for text, (x, y, w, h) in ocr.read_words(area):
        score = same_name(text, name)
        if score and CUT_H[0] <= h <= CUT_H[1] and (best is None or score > best[0]):
            best = (score, x, y, w, h)
    if best is None:
        return None
    score, x, y, w, h = best
    grey = cv2.cvtColor(area, cv2.COLOR_BGR2GRAY)
    # OCR's box can be a few pixels off and cut into the first or last letter: look a little wider
    # (the hero picture starts ~10 px after the name) and keep what the white letters cover
    top, left = max(int(y) - 4, 0), max(int(x) - 7, 0)
    around = (slice(top, int(y + h) + 5), slice(left, int(x + w) + 8))
    inside = _letters(area[around])
    if inside is None:
        return None
    tpl = grey[around][inside]
    row = area[max(int(y) - 10, 0):int(y + h) + 10]
    return _Sighting(score, grey, tpl.copy(), row.copy())


def _letters(img: np.ndarray) -> tuple[slice, slice] | None:
    """Where the white letters are in a small picture of a name, with a 2 px edge. None: no letters."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    white = (hsv[..., 1] < 90) & (hsv[..., 2] > 170)
    cols = np.flatnonzero(white.sum(axis=0) >= 2)
    if not len(cols):
        return None
    # letters are at most LETTER_GAP px apart; a speck or the hero picture's edge is further away
    run = max(np.split(cols, np.flatnonzero(np.diff(cols) > LETTER_GAP) + 1), key=lambda c: c[-1] - c[0])
    x0, x1 = int(run[0]), int(run[-1])
    ys = np.flatnonzero(white[:, x0:x1 + 1].sum(axis=1) >= 3)
    if x1 - x0 < 12 or len(ys) < 6:
        return None
    return slice(max(int(ys[0]) - 2, 0), int(ys[-1]) + 3), slice(max(x0 - 2, 0), x1 + 3)


def _frames(path: Path):
    """(time, 1080p frame) spread over a recording. Nothing for a file that can't be read."""
    cap = cv2.VideoCapture(str(path))
    try:
        fps, n = cap.get(cv2.CAP_PROP_FPS), cap.get(cv2.CAP_PROP_FRAME_COUNT)
        if not cap.isOpened() or fps <= 0 or n <= 0:
            return
        length = n / fps
        step = max(length / FRAMES_PER_RECORDING, 1.5)
        t = step / 2
        while t < length:
            cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
            ok, f = cap.read()
            if ok:
                if f.shape[:2] != (H, W):
                    f = cv2.resize(f, (W, H), interpolation=cv2.INTER_AREA)
                yield t, f
            t += step
    finally:
        cap.release()


def find_name(recordings: list[Path], name: str, progress: Callable[[int, int], None] | None = None,
              stop: threading.Event | None = None) -> Found | None:
    """Look for `name` in the kill feed of these recordings. None when it isn't there (or stopped).

    Every sighting gives a candidate picture; the one that matches the other sightings best wins,
    so one bad cut (an explosion behind the text) can't spoil it."""
    seen: list[_Sighting] = []
    todo = recordings[:MAX_RECORDINGS]
    exact = 0
    for i, path in enumerate(todo):
        if progress:
            progress(i + 1, len(todo))
        last = -APART_S
        for t, frame in _frames(path):
            if stop is not None and stop.is_set():
                return None
            s = _look(frame, name)
            if s is None:
                continue
            seen.append(s)
            if s.score == 1.0 and t - last >= APART_S:
                exact, last = exact + 1, t
            if exact >= ENOUGH:
                break
        if exact >= ENOUGH:
            break
    if not seen:
        return None
    top = max(s.score for s in seen)
    good = [s for s in seen if s.score == top][:20]

    def fits(c: _Sighting) -> float:
        return sum(float(cv2.matchTemplate(s.feed, c.template, cv2.TM_CCOEFF_NORMED).max()) for s in good)

    best = max(good, key=fits)
    return Found(best.template, best.preview)


def tidy_crop(img: np.ndarray) -> np.ndarray:
    """A hand-drawn box around a name (1080p), tightened to its white letters. Raises ValueError when
    there is no name in it."""
    if img is None or img.ndim != 3 or not (8 <= img.shape[0] <= 60 and 15 <= img.shape[1] <= 320):
        raise ValueError("Draw the box tightly around your name only")
    inside = _letters(img)
    if inside is None:
        raise ValueError("There's no white name text in that box")
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)[inside]


class NameSearch:
    """One search at a time, in the background, for the setup screen to follow."""

    def __init__(self) -> None:
        self.state = "idle"            # idle | looking | found | not_found | failed
        self.at, self.of = 0, 0        # recording being looked at
        self.found: Found | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    def view(self) -> dict:
        return {"state": self.state, "at": self.at, "of": self.of}

    def start(self, recordings: list[Path], name: str) -> None:
        self.stop()
        with self._lock:
            stop = self._stop = threading.Event()
            self.state, self.at, self.of, self.found = "looking", 0, min(len(recordings), MAX_RECORDINGS), None
        threading.Thread(target=self._run, args=(recordings, name, stop), daemon=True, name="find-name").start()

    def stop(self) -> None:
        with self._lock:
            self._stop.set()
            self.state, self.found = "idle", None

    def _run(self, recordings: list[Path], name: str, stop: threading.Event) -> None:
        def progress(at: int, of: int) -> None:
            if not stop.is_set():
                self.at, self.of = at, of

        try:
            found, state = find_name(recordings, name, progress, stop), None
        except Exception:
            log.exception("looking for the player's name failed")
            found, state = None, "failed"
        with self._lock:
            if not stop.is_set():      # a stopped or replaced search has nothing to say
                self.found, self.state = found, state or ("found" if found else "not_found")
