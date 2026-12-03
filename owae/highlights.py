"""Turns analyzer events into scored highlight segments for a Short."""
from __future__ import annotations

from dataclasses import asdict, dataclass

from .analyzer import Analysis


@dataclass
class Highlight:
    start: float
    end: float
    kills: int
    kind: str          # "kill" | "multikill" | "grapple_kill" | "grapple_multikill"
    score: float
    label: str         # hook caption, e.g. "3 KILLS IN 5s"
    source_id: int | None = None   # recording this segment comes from (None: the Short's only source)

    @property
    def length(self) -> float:
        return self.end - self.start

    def to_dict(self) -> dict:
        return asdict(self)


def find_highlights(a: Analysis, cfg: dict, all_kills: bool = False) -> list[Highlight]:
    """all_kills: keep single kills too (used for Widowmaker), not only multi-kills and grapples."""
    gap = cfg["multikill_gap_s"]
    # cluster kills that happen close together
    clusters: list[list[float]] = []
    for k in sorted(a.kills):
        if clusters and k - clusters[-1][-1] <= gap:
            clusters[-1].append(k)
        else:
            clusters.append([k])

    out: list[Highlight] = []
    for c in clusters:
        grapple = next((g for g in a.grapples
                        if 0 <= c[0] - g <= cfg["grapple_kill_window_s"]), None)
        n = len(c)
        if n < cfg["multikill_min"] and grapple is None and not all_kills:
            continue
        first = grapple if grapple is not None else c[0]
        start = max(0.0, first - (1.5 if grapple is not None else cfg["pre_roll_s"]))
        end = min(a.duration, c[-1] + cfg["post_roll_s"])
        if end - start < cfg["min_clip_s"]:
            pad = (cfg["min_clip_s"] - (end - start)) / 2
            start, end = max(0.0, start - pad), min(a.duration, end + pad)
        if out and start < out[-1].end:   # never show the same footage twice
            start = out[-1].end
        span = max(c[-1] - c[0], 1.0)
        if grapple is not None and n >= 2:
            kind, label = "grapple_multikill", f"GRAPPLE INTO {n} KILLS"
        elif grapple is not None:
            kind, label = "grapple_kill", "GRAPPLE KILL"
        elif n == 1:
            kind, label = "kill", "PICK"
        else:
            kind, label = "multikill", f"{n} KILLS IN {round(span)}s"
        score = n ** 1.5 + (3 if grapple is not None else 0) + max(0, 3 - span / 3)
        out.append(Highlight(round(start, 2), round(end, 2), n, kind, round(score, 2), label))
    return out


def plan_short(hls: list[Highlight], max_seconds: float) -> list[Highlight]:
    """Best highlights that fit in max_seconds, played in the order they happened."""
    if not hls:
        return []
    ranked = sorted(hls, key=lambda h: -h.score)
    picked, total = [], 0.0
    for h in ranked:
        if total + h.length <= max_seconds:
            picked.append(h)
            total += h.length
    if not picked:  # a single very long streak: trim it
        h = ranked[0]
        picked = [Highlight(h.end - max_seconds, h.end, h.kills, h.kind, h.score, h.label)]
    return sorted(picked, key=lambda h: h.start)
