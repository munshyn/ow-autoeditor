"""Title / description / tag suggestions for a rendered Short.

Uses Claude (vision) on a few frames from the highlight plus the detected events.
Falls back to template titles when no API credentials are set up or the call fails.
"""
from __future__ import annotations

import base64
import json
import logging
import re
from pathlib import Path

from .highlights import Highlight

log = logging.getLogger(__name__)

SCHEMA = {
    "type": "object",
    "properties": {
        "hero": {"type": "string", "description": "Hero the player is using, or 'unknown'"},
        "titles": {"type": "array", "items": {"type": "string"}, "description": "5 title options, best first"},
        "description": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["hero", "titles", "description", "tags"],
    "additionalProperties": False,
}

SYSTEM = """You write YouTube Shorts metadata for an Overwatch 2 player's highlight clips.
Channel style: {style}

Rules:
- Titles: 1-5 punchy words, often in capitals, like big Overwatch Shorts channels ("CLEAN 4K", "Widowmaker 3k",
  "1 man show on WIDOWMAKER", "ROLLED", "HOLY MOLY"). Write kill streaks as "3k", "4k". End with
  " #overwatch2 #overwatch #<hero>" (hero lowercase, no spaces or punctuation).
- Only claim what the event data and frames show (kill counts, hero, grapple). Never invent ranks,
  opponents' skill, or events you can't see.
- Description: 2-3 short lines, casual, plus 3-5 hashtags on the last line. No links.
- Tags: 8-12 lowercase search tags (hero name, "overwatch 2", play type)."""


def _b64(path: Path) -> str:
    return base64.standard_b64encode(path.read_bytes()).decode()


MULTI_WORD = {2: "double kill", 3: "triple kill", 4: "quad kill", 5: "team wipe", 6: "team wipe"}

# Short and loud, in the style of big Overwatch Shorts channels (e.g. Dafran): 1-4 words, the
# kill count as "3k", the hero name, a hype word, often in capitals. Never claims what didn't happen.
# {n} kills, {k} "3k", {span} seconds, {hero} "Widowmaker " or "", {word} double kill/triple kill/...
# Templates that use {hero} are skipped when the hero isn't known.
TITLES = {
    "kill": [
        "CLEAN",
        "One shot",
        "PEEK ME",
        "SMOKED",
        "EZ",
        "Click click click",
        "{hero}picks",
        "{hero}diff",
    ],
    "multikill": [
        "CLEAN {k}",
        "HUGE {k}",
        "{hero}{k}",
        "{k} {hero}",
        "1 man show on {hero}",
        "{hero}cleanup",
        "Big {hero}play",
        "{hero}carry",
        "ROLLED",
        "SMOKED",
        "HOLY MOLY",
        "UNSTOPPABLE",
        "POPPING OFF DUDE",
        "Killing them all",
        "EZ",
        "{n} kills in {span} seconds",
    ],
    "grapple_kill": [
        "GRAPPLE SHOT",
        "Mid-air flick",
        "Widow grapple flick",
        "Grapple. Scope. Gone.",
        "PEEK ME",
        "SMOKED",
        "EZ",
        "Clean grapple pick",
    ],
    "grapple_multikill": [
        "Grapple {k}",
        "Widow grapple {k}",
        "{k} off one grapple",
        "GRAPPLE DIFF",
        "1 man show on {hero}",
        "{hero}cleanup",
        "ROLLED",
        "HOLY MOLY",
    ],
}

DESCRIPTIONS = [
    "{total} kills, zero mercy.\nOverwatch 2 {hero}gameplay.",
    "Clean {hero}clip from ranked.\nWould you have survived this?",
    "{total} kills in one clip. The enemy team was not having fun.",
    "Another day, another {hero}highlight.\nDrop a like if this was clean.",
]


def hashtag(hero: str) -> str:
    """Soldier: 76 -> soldier76, D.Va -> dva."""
    return re.sub(r"[^a-z0-9]", "", hero.lower())


def templates(cfg: dict | None = None) -> dict[str, list[str]]:
    """Title and description templates: yours from Settings, else the built-in ones."""
    own = (cfg or {}).get("templates") or {}
    out = {k: [t for t in (own.get(k) or v) if t.strip()] or v for k, v in TITLES.items()}
    out["descriptions"] = [t for t in (own.get("descriptions") or DESCRIPTIONS) if t.strip()] or DESCRIPTIONS
    return out


def fallback(segs: list[Highlight], hero: str = "", seed: int | None = None, cfg: dict | None = None) -> dict:
    """Free, offline title/description/tag suggestions built from the detected events."""
    import random

    tpl = templates(cfg)
    rng = random.Random(seed)
    h = segs[0]
    who = hero or ("Widowmaker" if any("grapple" in s.kind for s in segs) else "")
    total = sum(s.kills for s in segs)
    span = h.label.split()[-1].rstrip("s") if h.kind == "multikill" else ""
    fields = {"n": h.kills, "k": f"{h.kills}k", "span": span or round(h.length), "hero": f"{who} " if who else "",
              "word": MULTI_WORD.get(h.kills, f"{h.kills} kill" if h.kills < 2 else "team wipe"),
              "total": total}
    pool = tpl[h.kind][:]
    if total >= 4 and len(segs) > 1:
        pool += ["SOLO CARRY", "INSANE DAMAGE", "{total} kills in one Short"]
    if not who:
        pool = [t for t in pool if "{hero}" not in t]
    if h.kind == "multikill" and h.kills < 3:
        pool = [t for t in pool if "{k}" not in t]       # "2k" isn't a thing; "3k" and up is
    rng.shuffle(pool)
    hashtags = "#overwatch2 #overwatch" + (f" #{hashtag(who)}" if who else "")
    titles = []
    for t in pool:
        try:
            t = " ".join(t.format(**fields).split())
        except (KeyError, IndexError, ValueError):   # a template with an unknown {placeholder}
            continue
        if not t:
            continue  # collapse double spaces from empty fields
        t = t[0].upper() + t[1:]
        if t not in titles:
            titles.append(f"{t[:60]} {hashtags}")
        if len(titles) == 5:
            break
    hero_tag = [who.lower(), f"{who.lower()} overwatch 2"] if who else []
    tags = ["overwatch 2", "overwatch", "ow2", "overwatch highlights", "overwatch 2 clips",
            *hero_tag, *(["multikill"] if any(s.kills >= 2 for s in segs) else []),
            *(["widowmaker grapple"] if any("grapple" in s.kind for s in segs) else []), "shorts"]
    hashtags += " #shorts"
    try:
        desc_t = rng.choice(tpl["descriptions"]).format(**fields)
    except (KeyError, IndexError, ValueError):   # a template with an unknown {placeholder}
        desc_t = DESCRIPTIONS[0].format(**fields)
    desc = "\n".join(" ".join(line.split()) for line in desc_t.split("\n"))
    return {"hero": who or "unknown", "titles": titles, "description": f"{desc}\n\n{hashtags}",
            "tags": tags, "source": "template"}


def suggest(segs: list[Highlight], frames: list[Path], cfg: dict, seed: int | None = None, hero: str = "") -> dict:
    """Returns {hero, titles[], description, tags[], source}.

    provider "templates" (default) is free and offline; "claude" uses the paid Claude API."""
    if cfg.get("provider", "templates") != "claude":
        return fallback(segs, hero=hero, seed=seed, cfg=cfg)
    try:
        import anthropic
    except ImportError:
        return fallback(segs, hero=hero, cfg=cfg)

    events = [{"clip": i + 1, "type": s.kind, "kills": s.kills, "caption": s.label,
               "seconds": round(s.length, 1)} for i, s in enumerate(segs)]
    content: list[dict] = []
    for f in frames[:4]:
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": _b64(f)}})
    content.append({"type": "text", "text":
                    "Frames are from the Short (first frame = the hook moment). Detected events, in Short order:\n"
                    f"{json.dumps(events, indent=1)}\n\nWrite the metadata."})
    try:
        client = anthropic.Anthropic()
        resp = client.beta.messages.create(
            model=cfg.get("model", "claude-opus-5-5"),
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM.format(style=cfg.get("channel_style", "").strip()),
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": content}],
        )
        if resp.stop_reason == "refusal":
            log.warning("title generation refused; using templates")
            return fallback(segs, hero=hero, cfg=cfg)
        text = next(b.text for b in resp.content if b.type == "text")
        data = json.loads(text)
        data["titles"] = [t.strip() for t in data["titles"] if t.strip()][:5] or fallback(segs, hero=hero, cfg=cfg)["titles"]
        data["source"] = "claude"
        return data
    except anthropic.AuthenticationError:
        log.warning("no Anthropic credentials; using template titles")
    except anthropic.APIConnectionError as e:
        log.warning("Claude unreachable (%s); using template titles", e)
    except anthropic.APIStatusError as e:
        log.warning("Claude API error %s: %s; using template titles", e.status_code, e.message)
    except (StopIteration, json.JSONDecodeError, KeyError) as e:
        log.warning("unexpected Claude response (%s); using template titles", e)
    except (anthropic.AnthropicError, TypeError) as e:  # e.g. no credentials configured at all
        log.warning("Claude not available (%s); using template titles", e)
    return fallback(segs, hero=hero, cfg=cfg)


# Long videos (full matches) -------------------------------------------------------------
LONG_TITLES = [
    "How my {hero} took over the whole lobby | Overwatch",
    "{kills} kills on {hero} | Overwatch 2",
    "POV: You DESTROY a full lobby on {hero}... | Overwatch",
    "{kills} kills on {hero} | {map} | Overwatch 2",
    "Full match · {date} | Overwatch 2",
]


def long_meta(info: dict, cfg: dict | None = None, seed: int | None = None) -> dict:
    """Title options, description (with chapters) and tags for a long video.

    info: hero (may be None), kills, deaths, matches, date ("26 Nov 2026"), map (may be None),
    chapters [(seconds, label)]. Templates come from cfg["long_titles"], else LONG_TITLES; one whose
    placeholder is unknown is skipped, and {kills} needs at least 3 kills."""
    import random

    from .longform import fmt_ts

    rng = random.Random(seed)
    pool = [t for t in ((cfg or {}).get("long_titles") or LONG_TITLES) if t.strip()] or LONG_TITLES
    pool = pool[:]
    rng.shuffle(pool)
    fields = {k: info.get(k) for k in ("hero", "kills", "deaths", "matches", "date", "map")}
    titles: list[str] = []
    for t in pool:
        names = re.findall(r"{(\w+)}", t)
        if any(fields.get(n) in (None, "") for n in names):
            continue
        if "kills" in names and (fields.get("kills") or 0) < 3:
            continue
        try:
            out = " ".join(t.format(**fields).split())
        except (KeyError, IndexError, ValueError):
            continue
        if out and out[:100] not in titles:
            titles.append(out[:100])
    if not titles:
        titles = [f"Full match · {info.get('date')} | Overwatch 2"]
    hero = info.get("hero")
    hashtags = "#overwatch2 #overwatch" + (f" #{hashtag(hero)}" if hero else "")
    lines = [f"Full match, {info.get('date')}. {info.get('kills') or 0} kills."]
    if info.get("chapters"):
        lines += ["", *[f"{fmt_ts(t)} {label}" for t, label in info["chapters"]]]
    lines += ["", hashtags]
    tags = ["overwatch 2", "overwatch", "ow2", "overwatch gameplay", "full match",
            *([hero.lower(), f"{hero.lower()} gameplay"] if hero else [])]
    return {"titles": titles, "description": "\n".join(lines), "tags": tags}
