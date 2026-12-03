"""Which parts of a full match go into the long video: the stretches where the player's HUD is on
screen, padded, with every kill, death and grapple protected. Pure logic, no files."""
from __future__ import annotations


MIN_HUD_S = 1.0      # HUD stretches shorter than this are ignored as flicker
DEATH_VIEW_S = 12.0   # a stretch ending this soon after a death ends at the death instead (its last bit is the death view)


def _merge(spans: list[list[float]], max_gap: float = 0.0) -> list[list[float]]:
    out: list[list[float]] = []
    for a, b in sorted(spans):
        if out and a - out[-1][1] <= max_gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def cut_list(hud: list[list[float]], moments: list[float], duration: float, pad: float = 1.0,
             min_gap: float = 3.0, min_keep: float = 4.0, before: float = 3.0, after: float = 2.0,
             deaths: list[float] = (), lead_pad: float | None = None) -> list[tuple[float, float]]:
    """Kept stretches of a match, in order, non-overlapping, clamped to [0, duration].

    1. pad each HUD stretch; 2. don't cut no-HUD gaps shorter than `min_gap`; 3. drop stretches
    shorter than `min_keep` unless a moment falls inside; 4. keep `before`/`after` seconds around
    every moment; 5. merge overlaps; 6. clamp. No HUD found at all: keep everything.
    `lead_pad` (default `pad`) is kept before each stretch, `pad` after it. A death ends the stretch
    it falls in `after` s later when that stretch would end within DEATH_VIEW_S anyway (the game keeps
    the HUD up, health 0, for a few seconds after a death); otherwise the stretch is kept."""
    if not hud:
        return [(0.0, round(float(duration), 2))]
    lead = pad if lead_pad is None else lead_pad
    hud = [h for h in hud if h[1] - h[0] >= MIN_HUD_S] or hud   # shorter: flicker (e.g. a missed killcam banner)
    kept = _merge([[a - lead, b + pad] for a, b in hud], min_gap - 1e-9)
    for d in deaths:   # the HUD stays up (health 0) a few seconds after a death, then the respawn screen
        kept = [[a, min(b, d + after)] if a <= d <= b and b - d <= DEATH_VIEW_S else [a, b] for a, b in kept]
    kept = [s for s in kept if s[1] - s[0] >= min_keep or any(s[0] <= m <= s[1] for m in moments)]
    kept = _merge(kept + [[m - before, m + after] for m in moments])
    out = []
    for a, b in kept:
        a, b = max(0.0, a), min(float(duration), b)
        if b > a:
            out.append((round(a, 2), round(b, 2)))
    return out
