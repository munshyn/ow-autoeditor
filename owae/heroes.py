"""Recognises which hero a recording was played on, from the ability bar (bottom right of the HUD).

Portraits change with skins; abilities and the weapon icon don't. The weapon icon in the ammo
panel is the key: it is white, always visible and never shows a cooldown. Reference images live in
assets/heroes/<Hero>/<n>.png (crops of the whole ability bar, so you can see what they are). A
recording's hero is the reference that matches most of its samples. Recordings that match nothing
keep their ability bar in data/heroes/<source id>.jpg so you can name the hero once in Settings.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

from . import images

BAR = (890, 1040, 1240, 1900)          # y0, y1, x0, x1 at 1920x1080: abilities + ammo panel
WEAPON = (25, 110, 350, 530)           # inside BAR: the weapon icon left of the ammo count
SHIFT = 8                              # pixels of drift allowed when comparing
MATCH = 0.55                           # same weapon icon (normalised correlation of white masks)
MIN_SHARE = 0.3                        # a hero must own this share of the usable samples
# Older recordings (2022-23) have the ability bar ~15 px further right, so the weapon icon falls
# partly outside WEAPON. A wider search finds it, but a wide window also lets similar shapes score
# (a revolver vs a shotgun), so its answer only overrides the normal one when it is clearly ahead.
WIDE = 32                              # extra pixels searched each side
WIDE_MARGIN = 0.2                      # how far the best hero must lead the next one
WIDE_NEW = 0.75                        # score needed when the normal search found nothing

OW_HEROES = [
    "Ana", "Ashe", "Baptiste", "Bastion", "Brigitte", "Cassidy", "D.Va", "Doomfist", "Echo", "Freja",
    "Genji", "Hanzo", "Hazard", "Illari", "Junker Queen", "Junkrat", "Juno", "Kiriko", "Lifeweaver",
    "Lúcio", "Mauga", "Mei", "Mercy", "Moira", "Orisa", "Pharah", "Ramattra", "Reaper", "Reinhardt",
    "Roadhog", "Sigma", "Sojourn", "Soldier: 76", "Sombra", "Symmetra", "Torbjörn", "Tracer",
    "Venture", "Widowmaker", "Winston", "Wrecking Ball", "Zarya", "Zenyatta",
]


def crop(frame: np.ndarray) -> np.ndarray:
    y0, y1, x0, x1 = BAR
    return frame[y0:y1, x0:x1].copy()


def _feat(bar: np.ndarray) -> np.ndarray | None:
    """White mask of the weapon icon, or None when there's no HUD (menus, death screen, black)."""
    if bar is None or bar.shape[0] < WEAPON[1] or bar.shape[1] < WEAPON[3]:
        return None
    w = bar[WEAPON[0]:WEAPON[1], WEAPON[2]:WEAPON[3]]
    hsv = cv2.cvtColor(w, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 1] < 70) & (hsv[..., 2] > 190)).astype(np.float32)
    return m if 0.03 <= m.mean() <= 0.6 and m.std() > 0.08 else None


def hud_present(bar: np.ndarray) -> bool:
    """Is the player's HUD on screen? (the weapon icon is there; gone on death screens, killcams, menus)"""
    return _feat(bar) is not None or _feat_wide(bar) is not None


def _feat_wide(bar: np.ndarray) -> np.ndarray | None:
    if bar is None or bar.shape[0] < WEAPON[1] or bar.shape[1] < WEAPON[3]:
        return None
    y0, y1, x0, x1 = WEAPON
    w = bar[max(0, y0 - 6):min(bar.shape[0], y1 + 6), max(0, x0 - WIDE):min(bar.shape[1], x1 + WIDE)]
    hsv = cv2.cvtColor(w, cv2.COLOR_BGR2HSV)
    m = ((hsv[..., 1] < 70) & (hsv[..., 2] > 190)).astype(np.float32)
    return m if 0.02 <= m.mean() <= 0.6 and m.std() > 0.08 else None


def _score(a: np.ndarray, b: np.ndarray) -> float:
    t = b[SHIFT:-SHIFT, SHIFT:-SHIFT]
    if t.std() < 0.05:
        return 0.0
    return float(cv2.matchTemplate(a, t, cv2.TM_CCOEFF_NORMED).max())


def similarity(a: np.ndarray, b: np.ndarray) -> float:
    fa, fb = _feat(a), _feat(b)
    return _score(fa, fb) if fa is not None and fb is not None else 0.0


class HeroBank:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.refs: list[tuple[str, np.ndarray, Path]] = []
        self.reload()

    def reload(self) -> None:
        self.refs = []
        if self.folder.is_dir():
            for d in sorted(p for p in self.folder.iterdir() if p.is_dir()):
                for f in sorted(d.glob("*.png")):
                    feat = _feat(images.read(f))
                    if feat is not None:
                        self.refs.append((d.name, feat, f))

    def heroes(self) -> dict[str, list[Path]]:
        out: dict[str, list[Path]] = {}
        for n, _, f in self.refs:
            out.setdefault(n, []).append(f)
        return dict(sorted(out.items()))

    def _ranked(self, f: np.ndarray | None) -> list[tuple[str, float]]:
        """Best score per hero, highest first."""
        if f is None:
            return []
        best: dict[str, float] = {}
        for n, r, _ in self.refs:
            best[n] = max(best.get(n, 0.0), _score(f, r))
        return sorted(best.items(), key=lambda x: -x[1])

    def match(self, bar: np.ndarray) -> str | None:
        if not self.refs:
            return None
        near = self._ranked(_feat(bar))
        found = near[0][0] if near and near[0][1] >= MATCH else None
        wide = self._ranked(_feat_wide(bar))
        if wide:
            name, score = wide[0]
            lead = score - (wide[1][1] if len(wide) > 1 else 0.0)
            if name != found and score >= (MATCH if found else WIDE_NEW) and lead >= WIDE_MARGIN:
                return name
        return found

    def add(self, hero: str, bar: np.ndarray) -> Path:
        d = self.folder / safe_name(hero)
        d.mkdir(parents=True, exist_ok=True)
        n = 1 + max((int(p.stem) for p in d.glob("*.png") if p.stem.isdigit()), default=0)
        out = d / f"{n}.png"
        images.write(out, bar)
        self.reload()
        return out

    def remove(self, hero: str) -> None:
        import shutil

        d = self.folder / safe_name(hero)
        if d.is_dir() and d.resolve().parent == self.folder.resolve():
            shutil.rmtree(d)
        self.reload()


def safe_name(hero: str) -> str:
    """A hero name as a folder name. Dots and spaces at the ends go (".." would be the parent folder)."""
    return re.sub(r'[<>:"/\\|?*]', "", hero).strip(" .") or "Unknown"


def valid_name(hero: str) -> bool:
    """A name typed in the app: usable as its own folder as it is (no path tricks)."""
    h = hero.strip()
    return 0 < len(h) <= 40 and safe_name(h) == h


def identify(samples: list[np.ndarray], bank: HeroBank) -> tuple[str | None, np.ndarray | None]:
    """(hero or None, the ability bar that best represents the recording)."""
    usable = [s for s in samples if _feat(s) is not None]
    if not usable:
        return None, None
    names = [bank.match(s) for s in usable]
    votes = Counter(n for n in names if n)
    hero = None
    if votes:
        name, n = votes.most_common(1)[0]
        if n >= MIN_SHARE * len(usable):
            hero = name
    # representative: the sample that looks like the most other samples (the hero played most),
    # preferring samples of the winning hero
    feats = [_feat(s) for s in usable]
    support = [sum(_score(a, b) >= MATCH for b in feats) + 1000 * (hero is not None and n_ == hero)
               for a, n_ in zip(feats, names)]
    return hero, usable[int(np.argmax(support))]


def sample_bars(video: str | Path, every_s: float = 3.0) -> list[np.ndarray]:
    """Ability-bar crops every few seconds (for recordings analysed before hero detection existed)."""
    cap = cv2.VideoCapture(str(video))
    out = []
    dur = (cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) / (cap.get(cv2.CAP_PROP_FPS) or 60)
    t = 1.0
    while t < dur:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, f = cap.read()
        if ok:
            if f.shape[:2] != (1080, 1920):
                f = cv2.resize(f, (1920, 1080), interpolation=cv2.INTER_AREA)
            out.append(crop(f))
        t += every_s
    cap.release()
    return out


def group_unknown(bars: dict[int, Path]) -> list[dict]:
    """Group unrecognised recordings whose weapon icons match: [{key, sources[], img}]."""
    groups: list[dict] = []
    for sid, path in sorted(bars.items()):
        img = images.read(path)
        if img is None or _feat(img) is None:
            continue
        g = next((g for g in groups if similarity(img, g["img"]) >= MATCH), None)
        if g:
            g["sources"].append(sid)
        else:
            groups.append({"key": sid, "sources": [sid], "img": img})
    groups.sort(key=lambda g: -len(g["sources"]))
    return groups
