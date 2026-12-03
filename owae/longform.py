"""Long videos from full matches: which matches go together, what is kept, chapter times.

Pure logic, no files or database: the pipeline feeds it analysed matches."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from .cutlist import cut_list

_NAME_TIME = re.compile(r"(\d{4})\.(\d{2})\.(\d{2}) - (\d{2})\.(\d{2})\.(\d{2})")


def recorded_at(path: str) -> float | None:
    """Start time (epoch s) from an NVIDIA name like 'Overwatch 2 2026.11.25 - 00.16.00.02.mp4'."""
    m = _NAME_TIME.search(Path(path.replace("\\", "/")).name)
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) for x in m.groups())
    try:
        return time.mktime((y, mo, d, h, mi, s, 0, 0, -1))
    except (OverflowError, ValueError):
        return None


@dataclass
class MatchInfo:
    source_id: int
    path: str
    duration: float
    cut_seconds: float          # total of its cut_list


def plan_long_videos(matches: list[MatchInfo], now: float, join_under: float = 300.0,
                     join_within: float = 900.0, pending: list[float] = ()) -> list[list[int]]:
    """Groups of source ids, each becoming one long video, in recording order. While a group's cut
    is shorter than `join_under` it takes in the next match if that started within `join_within` s
    of the group's end. A short group that is last in line waits (is left out) until `join_within`
    s after its end have passed, in case another match follows. `pending`: start times of recordings
    not analysed yet; a short group whose possible partner is among them waits too."""
    order = sorted(matches, key=lambda m: (recorded_at(m.path) is None, recorded_at(m.path) or 0, m.path.lower()))
    groups: list[list[int]] = []
    i = 0
    while i < len(order):
        group, cut = [order[i]], order[i].cut_seconds
        i += 1
        waiting = False
        while cut < join_under:
            start = recorded_at(group[-1].path)
            if start is None:
                break
            end = start + group[-1].duration
            if any(0 <= p - end <= join_within for p in pending):
                waiting = True
                break
            if i < len(order):
                nxt = recorded_at(order[i].path)
                if nxt is not None and 0 <= nxt - end <= join_within:
                    group.append(order[i])
                    cut += order[i].cut_seconds
                    i += 1
                    continue
                break
            waiting = now < end + join_within
            break
        if not waiting:
            groups.append([m.source_id for m in group])
    return groups


def match_parts(source_id: int, events: dict, lf: dict) -> list[tuple[int, float, float]]:
    """The kept stretches of one analysed match, as (source_id, start, end)."""
    moments = [*events.get("kills", []), *events.get("deaths", []), *events.get("grapples", [])]
    kept = cut_list(events.get("hud") or [], moments, events.get("duration", 0), lf.get("pad_s", 1.0),
                    lf.get("min_gap_s", 3.0), lf.get("min_keep_s", 4.0), deaths=events.get("deaths", []),
                    lead_pad=lf.get("lead_pad_s", 0.3))
    se = events.get("setup_end")
    if isinstance(se, (int, float)):        # hero select and the setup timer are cut from the start
        kept = [(max(a, float(se)), b) for a, b in kept if b > se]
    return [(source_id, a, b) for a, b in kept]


def match_order(sources: list[dict]) -> list[int]:
    """Play order of the matches in one video: most kills first, then the earlier recording."""
    def key(s: dict):
        t = recorded_at(s["path"])
        return (-len((s.get("events") or {}).get("kills") or []), t is None, t or 0, s["path"].lower())
    return [s["id"] for s in sorted(sources, key=key)]


INTRO_LEAD_S = 4.0      # before the first kill: the build-up
INTRO_TAIL_S = 3.0      # after the last kill
INTRO_MIN_S = 10.0
INTRO_MAX_S = 25.0
INTRO_EDIT_MIN_S, INTRO_EDIT_MAX_S = 2.0, 30.0   # what an intro set by hand in Cuts may be


def _kept(sid: int, t: float, parts: list) -> bool:
    return any(s == sid and a <= t <= b for s, a, b in parts)


def pick_intro(hls: list, kills: dict[int, list[float]], parts: list) -> dict | None:
    """The intro clip: the highlight with the most kills (2+) still inside the kept parts; ties go to
    the shortest first-to-last kill gap, then the earliest. 4 s before the first kill to 3 s after the
    last; at least 10 s (more lead-in, then more after) and at most 25 s (then it ends 3 s after the
    last kill). None when no highlight qualifies."""
    best = None
    for sid, h in hls:
        ks = sorted(k for k in kills.get(sid, []) if h.start <= k <= h.end and _kept(sid, k, parts))
        if len(ks) < 2:
            continue
        key = (-len(ks), ks[-1] - ks[0], ks[0])
        if best is None or key < best[0]:
            best = (key, sid, ks)
    if best is None:
        return None
    _, sid, ks = best
    end = ks[-1] + INTRO_TAIL_S
    start = max(ks[0] - INTRO_LEAD_S, end - INTRO_MAX_S)
    if end - start < INTRO_MIN_S:
        start = end - INTRO_MIN_S
    if start < 0:
        start, end = 0.0, max(end, INTRO_MIN_S)
    return {"source_id": sid, "start": round(start, 2), "end": round(end, 2)}


def intro_len(intro: dict | None) -> float:
    return round(intro["end"] - intro["start"], 2) if intro else 0.0


def to_cut_time(source_id: int, t: float, parts: list, offset: float = 0.0) -> float | None:
    """Where moment t of a recording lands in the long video (None if it was cut). `offset`: the
    intro's length, played before the parts."""
    off = offset
    for sid, a, b in parts:
        if sid == source_id and a <= t <= b:
            return round(off + t - a, 2)
        off += b - a
    return None


def chapters(parts: list, highlights: list[tuple[int, float, str]], offset: float = 0.0) -> list[tuple[float, str]]:
    """YouTube chapters: (0, 'Start') first, then one per highlight at its cut time, dropping any
    within 10 s of the previous one; [] if fewer than 3 remain (YouTube needs 3). `offset`: the intro
    length (the intro belongs to the Start chapter: YouTube refuses chapters under 10 s)."""
    out: list[tuple[float, str]] = [(0.0, "Start")]
    timed = sorted((ct, label) for sid, t, label in highlights
                   if (ct := to_cut_time(sid, t, parts, offset)) is not None)
    for ct, label in timed:
        if ct - out[-1][0] >= 10:
            out.append((ct, label))
    return out if len(out) >= 3 else []


def fmt_ts(seconds: float) -> str:
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
