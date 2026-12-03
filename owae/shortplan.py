"""Packs highlights from the clips you ticked into Shorts of at most 30 s, one hero per Short.

Pure logic, no files or database: the pipeline feeds it clips and renders what comes back.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

from .highlights import Highlight


@dataclass
class Clip:
    source_id: int
    path: str                      # NVIDIA file names sort by recording date
    hero: str | None
    highlights: list[Highlight]


@dataclass
class PlannedShort:
    hero: str
    parts: list[tuple[int, Highlight]] = field(default_factory=list)   # (source_id, segment), play order

    @property
    def length(self) -> float:
        return round(sum(h.length for _, h in self.parts), 2)

    @property
    def source_ids(self) -> list[int]:
        return list(dict.fromkeys(sid for sid, _ in self.parts))


@dataclass
class PlanResult:
    shorts: list[PlannedShort]
    skipped: list[tuple[int, str]]          # (source_id, reason)
    not_enough: list[tuple[str, float]]     # (hero, seconds of highlights)


def plan_compilation(clips: list[tuple[int, str, float]], max_total: float = 300.0,
                     piece: float = 30.0) -> list[tuple[int, float, float]]:
    """(source id, name, duration) -> [(source id, start, end)]: the last `piece` seconds of each
    clip (all of a shorter one), oldest first, while the total stays within `max_total`."""
    out, total = [], 0.0
    for sid, name, dur in sorted(clips, key=lambda c: c[1].replace("\\", "/").rsplit("/", 1)[-1].lower()):
        if dur <= 0:
            continue
        start = round(max(0.0, dur - piece), 2)
        if total + (dur - start) > max_total + 1e-6:
            break
        out.append((sid, start, round(dur, 2)))
        total += dur - start
    return out


def plan_compilations(clips: list[tuple[int, str, float]], max_total: float = 300.0,
                      piece: float = 30.0) -> list[list[tuple[int, float, float]]]:
    """Split the ticked clips into full compilations (each up to `max_total`). Clips left over
    after the last full one aren't used, unless there aren't enough for even one full compilation."""
    rest = sorted((c for c in clips if c[2] > 0), key=lambda c: c[1].replace("\\", "/").rsplit("/", 1)[-1].lower())
    groups = []
    while rest:
        g = plan_compilation(rest, max_total, piece)
        if not g:
            break
        used = len(g)
        full = used < len(rest)          # the next clip didn't fit: this one is as long as it gets
        if not full and groups:
            break                        # a short leftover batch: leave those clips for later
        groups.append(g)
        rest = rest[used:]
    return groups


def _name(c: Clip) -> str:
    return c.path.replace("\\", "/").rsplit("/", 1)[-1].lower()


def _parts(c: Clip, max_s: float) -> list[tuple[int, Highlight]]:
    out = []
    for h in sorted(c.highlights, key=lambda h: h.start):
        if h.length > max_s:               # one very long streak: keep its last max_s seconds
            h = replace(h, start=round(h.end - max_s, 2))
        out.append((c.source_id, replace(h, source_id=c.source_id)))
    return out


def plan_shorts(picked: list[Clip], pool: list[Clip], min_s: float = 0.0, max_s: float = 30.0) -> PlanResult:
    skipped: list[tuple[int, str]] = []
    groups: dict[str, list[Clip]] = {}
    for c in picked:
        if not c.highlights:
            skipped.append((c.source_id, "no highlight"))
        elif not c.hero:
            skipped.append((c.source_id, "hero not recognised"))
        else:
            groups.setdefault(c.hero, []).append(c)

    picked_ids = {c.source_id for c in picked}
    used_pool: set[int] = set()
    names = {c.source_id: _name(c) for c in [*picked, *pool]}
    shorts: list[PlannedShort] = []
    not_enough: list[tuple[str, float]] = []

    for hero, clips in groups.items():
        clips = sorted(clips, key=_name)
        packed: list[PlannedShort] = [PlannedShort(hero)]
        for c in clips:
            parts = _parts(c, max_s)
            whole = sum(h.length for _, h in parts)
            if whole <= max_s:   # keep a clip's highlights together in one Short
                if packed[-1].parts and packed[-1].length + whole > max_s:
                    packed.append(PlannedShort(hero))
                packed[-1].parts += parts
                continue
            for part in parts:   # a clip with more than max_s of highlights has to be split
                if packed[-1].parts and packed[-1].length + part[1].length > max_s:
                    packed.append(PlannedShort(hero))
                packed[-1].parts.append(part)

        # two under-length Shorts that fit together become one
        merged: list[PlannedShort] = []
        for s in packed:
            if merged and merged[-1].length < min_s and s.length < min_s and merged[-1].length + s.length <= max_s:
                merged[-1].parts += s.parts
            else:
                merged.append(s)

        last = _name(clips[-1])
        mine = [c for c in pool if c.hero == hero and c.highlights and c.source_id not in picked_ids]
        later = sorted((c for c in mine if _name(c) > last), key=_name)
        earlier = sorted((c for c in mine if _name(c) < last), key=_name, reverse=True)   # nearest first
        for s in merged:
            for c in [*later, *earlier]:
                if s.length >= min_s:
                    break
                if c.source_id in used_pool:
                    continue
                extra = _parts(c, max_s)
                if s.length + sum(h.length for _, h in extra) <= max_s:
                    s.parts += extra
                    used_pool.add(c.source_id)
            if s.length >= min_s:
                s.parts.sort(key=lambda p: (names[p[0]], p[1].start))
                shorts.append(s)
            else:
                not_enough.append((hero, round(s.length, 1)))
    return PlanResult(shorts, skipped, not_enough)
