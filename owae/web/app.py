"""Local review web app: watch, edit, approve and upload Shorts."""
from __future__ import annotations

import base64
import logging
import os
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel

from .. import images, youtube
from ..config import save_settings
from ..heroes import OW_HEROES, group_unknown, safe_name, valid_name
from ..highlights import Highlight
from ..longform import match_parts, recorded_at
from ..pipeline import Pipeline
from ..recycle import send_to_recycle_bin
from ..renderer import audio_gaps, extract_frame
from ..art import all_art, find_art
from ..namefinder import NameSearch, clean_name, name_picture, readable, save_name_picture, tidy_crop
from ..ocr import available as ocr_available
from ..thumbs import STYLE as THUMB_STYLE, ThumbSpec, compose, save_jpeg
from ..titles import TITLES, fallback, suggest, templates
from .media import video_response

log = logging.getLogger(__name__)
INDEX = Path(__file__).with_name("index.html")


# Long videos settings: allowed range and default of each
LONG_FORM_KEYS = {
    "min_minutes": (1, 30, 2.5), "join_under_min": (0, 30, 5), "join_within_min": (0, 120, 15),
    "pad_s": (0, 5, 1.0), "lead_pad_s": (0, 5, 0.3), "min_gap_s": (0, 10, 3.0), "min_keep_s": (0, 20, 4.0),
}


class VideoEdit(BaseModel):
    title: str | None = None
    description: str | None = None
    tags: list[str] | None = None
    privacy: str | None = None


class Segment(BaseModel):
    start: float
    end: float
    index: int | None = None   # which of the Short's clips this is; clips left out are removed


class Trim(BaseModel):
    segments: list[Segment]


class HeroName(BaseModel):
    source: int
    hero: str


class ClipHero(BaseModel):
    hero: str


class MakeShorts(BaseModel):
    sources: list[int]


class ThumbBody(BaseModel):
    spec: dict
    vid: int | None = None


class MatchShorts(BaseModel):
    indexes: list[int]


class LongParts(BaseModel):
    parts: list[tuple[int, float, float]]
    intro: dict | None = None       # {source_id, start, end}, or None for no intro
    intro_set: bool = False         # False: the intro is picked again from the kept parts


class SettingsPatch(BaseModel):
    watch_folders: list[str] | None = None
    review_folder: str | None = None
    compilations_folder: str | None = None
    full_matches_folder: str | None = None
    highlights: dict[str, float] | None = None
    long_form: dict[str, float] | None = None
    long_titles: list[str] | None = None
    max_seconds: float | None = None
    templates: dict[str, list[str]] | None = None
    reset_templates: bool = False
    privacy: str | None = None
    default_tags: list[str] | None = None
    art_folder: str | None = None
    headlines: list[str] | None = None


class PlayerName(BaseModel):
    name: str


class NamePicture(BaseModel):
    name: str
    image: str                # data URL of the crop, at 1080p scale


class ClientSecret(BaseModel):
    content: str


HIGHLIGHT_KEYS = {   # setting -> (min, max)
    "multikill_gap_s": (1, 20), "grapple_kill_window_s": (1, 15), "pre_roll_s": (0, 10),
    "post_roll_s": (0, 10), "min_clip_s": (2, 30),
}


def create_app(pipe: Pipeline, watcher=None) -> FastAPI:
    app = FastAPI(title="OW AutoEditor")
    db, cfg = pipe.db, pipe.cfg
    yt_secret, yt_token = cfg.path(cfg.youtube.client_secret), cfg.path(cfg.youtube.token)
    upload_lock = threading.Lock()
    state: dict = {"signin": None, "busy": {}}   # busy: video id -> what is running
    app.state.busy = state["busy"]               # (tests look at it)
    if n := db.reset_interrupted_uploads():      # the app was closed mid-upload last time
        log.info("%d interrupted upload(s) marked failed", n)

    # Only this app's own page may use it: a web page in any browser could otherwise send requests to
    # 127.0.0.1 (cross-site POSTs, or DNS rebinding with its own host name).
    port = cfg["server"]["port"]
    own_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}

    @app.middleware("http")
    async def same_app_only(request: Request, call_next):
        host = request.headers.get("host", "")
        origin = request.headers.get("origin")
        if host not in own_hosts or (origin is not None and origin.split("://", 1)[-1] not in own_hosts):
            return Response("Forbidden", status_code=403)
        return await call_next(request)

    def video_or_404(vid: int) -> dict:
        v = db.get_video(vid)
        if not v:
            raise HTTPException(404, "video not found")
        return v

    file_info: dict[tuple, dict] = {}   # (path, size, mtime) -> {"codec", "width", "height"}

    def describe(path: str | None) -> dict | None:
        """Size, codec and when the Short's file was last written (made or re-cut)."""
        if not path:
            return None
        try:
            st = os.stat(path)    # one call (not exists + stat): these add up over a whole library
        except OSError:
            return None
        key = (path, st.st_size, st.st_mtime)
        if key not in file_info:
            info = {"codec": None, "width": None, "height": None}
            try:
                import av

                with av.open(path) as f:
                    vs = f.streams.video[0]
                    info = {"codec": vs.codec_context.name, "width": vs.width, "height": vs.height}
            except Exception:
                pass
            file_info[key] = info
        return {"size": st.st_size, "edited": st.st_mtime, **file_info[key]}

    def warm_up() -> None:
        """Read every video's format now, in the background, so the page's first list doesn't wait
        on PyAV opening each file (seconds on a cold disk)."""
        for v in db.list_videos():
            describe(v.get("path"))

    threading.Thread(target=warm_up, daemon=True, name="warm-up").start()

    def source_ids(v: dict) -> list[int]:
        return [s for s in dict.fromkeys(v.get("sources") or [v.get("source_id")]) if s is not None]

    class Lookup:
        """One list request's cache: each recording read once, the match videos once (not per video)."""
        def __init__(self) -> None:
            self.srcs: dict = {}
            self._longs: list[dict] | None = None

        def src(self, sid: int | None) -> dict | None:
            if sid is None:
                return None
            if sid not in self.srcs:
                self.srcs[sid] = db.get_source(sid, include_deleted=True)
            return self.srcs[sid]

        def longs(self) -> list[dict]:
            if self._longs is None:
                self._longs = db.long_sources()
            return self._longs

    def match_video(v: dict, lk: "Lookup | None" = None) -> dict | None:
        """The match video made from the same recording as this Short: the uploaded one if any, else the
        newest. Shorts aren't tied to it; this is only for the "Full match" link."""
        mine = set(source_ids(v))
        hits = [x for x in (lk or Lookup()).longs() if mine & set(source_ids(x))]
        if not hits:
            return None
        best = max(hits, key=lambda x: (bool(x.get("youtube_id")), x.get("created") or 0, x["id"]))
        return {"id": best["id"], "youtube_id": best.get("youtube_id"), "status": best["status"], "privacy": best.get("privacy")}

    def public(v: dict, lk: "Lookup | None" = None) -> dict:
        lk = lk or Lookup()
        v = dict(v)
        if v.get("kind") not in ("long", "compilation"):
            v["from_match"] = any(pipe.is_match((lk.src(s) or {}).get("events")) for s in source_ids(v))
            v["match_video"] = match_video(v, lk) if v["from_match"] else None
        v["file"] = describe(v.get("path"))
        v["busy"] = state["busy"].get(v["id"])
        v["source_name"] = Path(v.pop("source_path") or "").name
        # for the clip timeline under the player: where the clips and kills sit in the recording
        # a deleted clip keeps its analysis, so the Short still knows its hero and kills
        ev = (lk.src(v["source_id"]) or {}).get("events") or {}
        v["source"] = {k: ev.get(k) for k in ("duration", "kills", "deaths", "grapples")}
        v["hero"] = ev.get("hero")
        # every clip the Short is cut from (a Short can combine several), for the trim timelines
        v["clips"] = {}
        for sid in v.get("sources") or [v["source_id"]]:
            s = lk.src(sid)
            if s:
                e = s.get("events") or {}
                gone = s["status"] == "deleted"
                v["clips"][sid] = {"name": "deleted clip" if gone else Path(s["path"]).name, "deleted": gone,
                                   **{k: e.get(k) for k in ("duration", "kills", "deaths", "grapples")}}
        th = v.get("thumb")
        try:
            v["thumb_v"] = int(os.stat(th).st_mtime) if th else 0   # cache-buster for the page
        except OSError:
            v["thumb_v"] = 0
        it = v.get("intro")
        v["intro_len"] = round(it["end"] - it["start"], 2) if it else 0.0
        v.pop("path", None)
        v.pop("thumb", None)
        return v

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return INDEX.read_text(encoding="utf-8")

    @app.get("/api/status")
    def status() -> dict:
        return {
            "running": pipe.running.is_set(),
            "making": bool(pipe.making),
            "making_now": pipe.making_now,
            "make_errors": pipe.make_errors,
            "current": pipe.current,
            "queued": pipe.jobs.qsize(),
            "sources": db.source_counts(),
            "youtube": {"signed_in": youtube.is_signed_in(yt_token), "has_client_secret": yt_secret.exists(),
                        "signin": state["signin"]},
            "claude_titles": bool(cfg.titles.get("provider") == "claude" and (
                os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))),
            "watch_folders": cfg.watch_folders,
            "setup": {"folder": bool(cfg.watch_folders), "name": name_known()},
            "ocr": ocr_available(),              # Windows OCR for chat lines and map names
            # Shorts being re-cut or having their audio fixed right now (uploads show on their own tab)
            "rerendering": [{"id": vid, "what": what, "title": (db.get_video(vid) or {}).get("title") or "Untitled"}
                            for vid, what in list(state["busy"].items()) if what != "uploading"],
            # changes whenever anything the lists show changes: the page re-reads them only then
            "rev": f"{db.rev}|{sorted(state['busy'].items())}|{sorted(pipe.making)}|"
                   f"{[len(g) for g in pipe.long_queue]}|{len(pipe.make_errors)}",
        }

    @app.get("/api/videos")
    def videos(status: str | None = None) -> list[dict]:
        lk = Lookup()
        return [public(v, lk) for v in db.list_videos(status)]

    @app.get("/api/skipped")
    def skipped() -> list[dict]:
        out = []
        for s in db.sources_with_status("no_highlight", "failed"):
            ev = s.get("events") or {}
            out.append({"id": s["id"], "name": Path(s["path"]).name, "status": s["status"],
                        "kills": ev.get("kills", []), "deaths": ev.get("deaths", []),
                        "grapples": ev.get("grapples", []), "error": s.get("error"), "hero": ev.get("hero"),
                        "duration": ev.get("duration")})
        return out

    @app.get("/media/source/{sid}")
    def media_source(sid: int, request: Request) -> Response:
        """The original recording (only files the app has registered), for manual review."""
        s = db.get_source(sid)
        if not s or not Path(s["path"]).exists():
            raise HTTPException(404, "recording not found")
        return video_response(s["path"], request, cache="max-age=3600")

    @app.patch("/api/videos/{vid}")
    def edit(vid: int, body: VideoEdit) -> dict:
        v = video_or_404(vid)
        if v["status"] not in ("library", "review", "failed", "compilation"):
            raise HTTPException(409, f"video is {v['status']}")
        fields = body.model_dump(exclude_none=True)
        if "privacy" in fields and fields["privacy"] not in ("public", "unlisted", "private"):
            raise HTTPException(400, "privacy must be public, unlisted or private")
        if "title" in fields and not (0 < len(fields["title"]) <= 100):
            raise HTTPException(400, "title must be 1-100 characters")
        db.update_video(vid, **fields)
        return public(db.get_video(vid))

    @app.post("/api/videos/{vid}/approve")
    def approve(vid: int) -> dict:
        v = video_or_404(vid)
        ok_from = ("review", "failed", "library") if v.get("kind") == "long" else ("review", "failed")
        if v["status"] not in ok_from:
            raise HTTPException(409, f"video is {v['status']}")
        if state["busy"].get(vid):
            raise HTTPException(409, f"Wait until it's done {state['busy'][vid]}")
        if not yt_secret.exists() and not yt_token.exists():
            raise HTTPException(400, "YouTube is not connected yet (see README: client_secret.json)")
        desc = v["description"] or ""
        mv = match_video(v) if v.get("kind") not in ("long", "compilation") else None
        if mv and mv.get("youtube_id"):   # a Short from a match points to that match, once it's on YouTube
            line = f"Full match: https://youtu.be/{mv['youtube_id']}"
            if line not in desc:
                desc = f"{desc}\n\n{line}".strip()
        if not db.claim_video(vid, ok_from, status="uploading", error=None, description=desc):
            raise HTTPException(409, "It's already being uploaded")   # a second click got here at the same time
        state["busy"][vid] = "uploading"

        def run() -> None:
            with upload_lock:
                try:
                    yid = youtube.upload(
                        Path(v["path"]), v["title"], desc, v["tags"] or [],
                        v["privacy"] or cfg.youtube.privacy, cfg.youtube.category_id, yt_secret, yt_token,
                        progress=lambda p: state["busy"].__setitem__(vid, f"uploading {int(p * 100)}%"))
                    db.update_video(vid, status="uploaded", youtube_id=yid,    # the file stays in the Shorts folder
                                    uploaded_at=time.time())
                    after = db.get_video(vid)
                    if after.get("kind") == "long" and after.get("thumb_choice") and after.get("thumb"):
                        try:   # its chosen thumbnail; a refusal doesn't undo the upload
                            youtube.set_thumbnail(yid, Path(after["thumb"]), yt_secret, yt_token)
                            db.update_video(vid, thumb_error=None)
                        except Exception as te:
                            log.exception("thumbnail upload failed")
                            db.update_video(vid, thumb_error=youtube.friendly_error(te)[:500])
                    # it's on YouTube now: the original clips aren't needed any more. A full-match
                    # recording stays: its long video and other Shorts are cut from it.
                    for sid in ([] if v.get("kind") == "long" else v.get("sources") or [v.get("source_id")]):
                        src = db.get_source(sid) if sid is not None else None
                        if (src and sid not in pipe.making and not pipe.is_match(src.get("events"))
                                and not blockers([sid], vid)):          # another video in review still needs it
                            try:
                                pipe.recycle_source(sid)
                            except OSError:
                                log.exception("uploaded, but could not delete clip %s", sid)
                except Exception as e:
                    log.exception("upload failed")
                    db.update_video(vid, status="failed", error=youtube.friendly_error(e)[:2000])
                finally:
                    state["busy"].pop(vid, None)

        threading.Thread(target=run, daemon=True).start()
        return public(db.get_video(vid))

    def originals_gone(v: dict) -> bool:
        return any(db.get_source(s) is None for s in source_ids(v))

    def blockers(sids: list[int], except_vid: int | None = None) -> list[dict]:
        """Shorts and match videos that use any of these recordings and are still in review (or failed
        or uploading): their recordings can't be deleted."""
        return pipe.in_use(sids, except_vid)

    def blocked_why(bs: list[dict]) -> str:
        names = ", ".join(f'"{b.get("title") or "Untitled"}" ({"match video" if b.get("kind") == "long" else "Short"}, '
                          f'{ {"review": "in review", "failed": "upload failed", "uploading": "uploading"}[b["status"]]})'
                          for b in bs[:3])
        more = f" and {len(bs) - 3} more" if len(bs) > 3 else ""
        return (f"Can't delete: {names}{more} still {'uses' if len(bs) == 1 else 'use'} this recording. "
                "Upload it or take it out of review first")

    def delete_originals(v: dict, moving_out: bool = False) -> int:
        """Send the recordings a video was cut from to the Recycle Bin. Returns how many went. Refused
        while another video using them is in review (`moving_out`: this one is leaving review now)."""
        if any(s in pipe.making for s in source_ids(v)):
            raise HTTPException(409, "Some of its clips are being made into something right now; try again when it's done")
        live = [s for s in source_ids(v) if db.get_source(s)]
        if bs := blockers(live, v["id"] if moving_out else None):
            raise HTTPException(409, blocked_why(bs))
        n = 0
        for sid in live:
            try:
                pipe.recycle_source(sid)
                n += 1
            except OSError as e:
                raise HTTPException(500, f"Could not delete a recording: {e}")
        return n

    @app.post("/api/videos/{vid}/review")
    def add_review(vid: int) -> dict:
        v = video_or_404(vid)
        if v["status"] not in ("library", "failed"):
            raise HTTPException(409, f"video is {v['status']}")
        if v.get("kind") == "compilation":
            raise HTTPException(409, "Compilations don't go through review")
        # a Short can always go back (it just can't be re-cut); a match video needs its recordings
        if v.get("kind") == "long" and originals_gone(v):
            raise HTTPException(409, "Its original recordings were deleted, so it can't go to review")
        db.update_video(vid, status="review")
        return public(db.get_video(vid))

    @app.post("/api/videos/{vid}/unreview")
    def remove_review(vid: int, delete_originals_too: bool = False) -> dict:
        v = video_or_404(vid)
        if v["status"] not in ("review", "failed"):
            raise HTTPException(409, f"video is {v['status']}")
        if delete_originals_too:
            delete_originals(v, moving_out=True)
        db.update_video(vid, status="library", error=None)
        return public(db.get_video(vid))

    @app.post("/api/videos/{vid}/delete-originals")
    def delete_originals_api(vid: int) -> dict:
        v = video_or_404(vid)
        if v["status"] == "uploading" or state["busy"].get(vid):
            raise HTTPException(409, "It's busy right now; try again when it's done")
        n = delete_originals(v)
        return {**public(db.get_video(vid)), "deleted": n}

    @app.post("/api/videos/{vid}/delete")
    def delete_video(vid: int) -> dict:
        v = video_or_404(vid)
        if v["status"] == "uploading" or state["busy"].get(vid):
            raise HTTPException(409, "It's busy right now; try again when it's done")
        if v.get("kind") == "long":
            db.clear_parent(vid)        # its Shorts stay, as ordinary Shorts
        try:
            pipe.delete_video(vid)
        except OSError as e:
            raise HTTPException(500, str(e))
        return {"ok": True}

    # matches (long videos) ------------------------------------------------------
    def match_source(s: dict) -> dict:
        ev = s.get("events") or {}
        cur = pipe.current or {}
        return {"id": s["id"], "name": Path(s["path"]).name, "recorded_at": recorded_at(s["path"]) or s.get("mtime"),
                "duration": ev.get("duration"), "kills": len(ev.get("kills") or []),
                "deaths": len(ev.get("deaths") or []),
                "heroes": list(dict.fromkeys(h["hero"] for h in ev.get("heroes") or [] if h.get("hero"))),
                "status": s["status"], "progress": cur.get("progress") if cur.get("source") == Path(s["path"]).name else None,
                "kills_at": ev.get("kills") or [], "deaths_at": ev.get("deaths") or [],
                "long_error": ev.get("long_error"), "exists": Path(s["path"]).exists(), "map": ev.get("map"),
                "setup_end": ev.get("setup_end"),
                "size": Path(s["path"]).stat().st_size if Path(s["path"]).exists() else 0}

    def match_clips() -> list[dict]:
        used: dict[int, int] = {}
        for v in sorted(db.list_videos(), key=lambda v: v.get("created") or 0):
            if v.get("kind") == "long":
                for sid in v.get("sources") or [v.get("source_id")]:
                    used[sid] = v["id"]                     # the latest video wins
        busy = {x for g in pipe.long_queue for x in g} | set(pipe.making)
        out = []
        for s in db.sources_with_status("queued", "analyzing", "done", "no_highlight", "failed"):
            ev = s.get("events") or {}
            if not pipe.is_match(ev):
                continue
            out.append({**match_source(s), "map": ev.get("map"), "edited_by": used.get(s["id"]),
                        "making": s["id"] in busy})
        out.sort(key=lambda r: r["recorded_at"] or 0, reverse=True)
        return out

    def cuts_of(parts: list, srcs: list[dict]) -> list[dict]:
        """The removed stretches of each recording: before, between and after its kept parts."""
        out = []
        for s in srcs:
            dur = float((s.get("events") or {}).get("duration") or 0)
            prev = 0.0
            for _, a, b in sorted(p for p in parts if p[0] == s["id"]):
                if a - prev > 0.05:
                    out.append({"source_id": s["id"], "start": round(prev, 2), "end": round(a, 2)})
                prev = b
            if dur - prev > 0.05:
                out.append({"source_id": s["id"], "start": round(prev, 2), "end": round(dur, 2)})
        return out

    def source_names(ids: list[int]) -> list[str]:
        return [Path((db.get_source(x) or {}).get("path") or "missing").name for x in ids]

    @app.get("/api/matches")
    def matches() -> dict:
        """Made match videos (newest first), the ones being made or waiting, and renders that failed."""
        items, lk = [], Lookup()
        everything = db.list_videos()
        shorts_all = [k for k in everything if k.get("kind") not in ("long", "compilation")]
        for v in everything:
            if v.get("kind") != "long":
                continue
            sids = v.get("sources") or [v.get("source_id")]
            srcs = [s for s in (lk.src(x) for x in sids) if s and s["status"] != "deleted"]
            # Shorts from this match: any Short cut from one of its recordings (they aren't linked)
            kids = [k for k in shorts_all if set(source_ids(k)) & set(sids)]
            items.append({
                "key": f"v{v['id']}", "long": public(v, lk), "sources": [match_source(s) for s in srcs],
                "cuts": cuts_of(v.get("parts") or [], srcs), "intro": v.get("intro"),
                "highlights": pipe.match_highlights(v["id"]) if srcs else [],
                "shorts": [public(k, lk) for k in kids], "rendering": False,
                "all_done": v["status"] == "uploaded" and all(k["status"] == "uploaded" for k in kids),
                "_t": v.get("created") or 0})
        items.sort(key=lambda m: m.pop("_t"), reverse=True)
        waiting = [{**w, "names": source_names(w["sources"])} for w in pipe.long_waiting()]
        failed, seen = [], set()
        for s in db.sources_with_status("done"):
            ev = s.get("events") or {}
            group = tuple(ev.get("long_group") or [])
            if ev.get("long_error") and group and group not in seen:
                seen.add(group)
                failed.append({"sources": list(group), "names": source_names(list(group)), "error": ev["long_error"]})
        return {"videos": items, "waiting": waiting, "failed": failed}

    @app.post("/api/matches/make")
    def make_matches(body: MakeShorts) -> dict:
        if not 1 <= len(set(body.sources)) <= pipe.MAX_MATCHES:
            raise HTTPException(400, f"Up to {pipe.MAX_MATCHES} matches per video")
        try:
            return {"order": pipe.make_matches(body.sources)}
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/matches/retry")
    def retry_matches(body: MakeShorts) -> dict:
        if not 1 <= len(set(body.sources)) <= pipe.MAX_MATCHES:
            raise HTTPException(400, f"Up to {pipe.MAX_MATCHES} matches per video")
        try:
            return {"order": pipe.retry_long(body.sources)}
        except ValueError as e:
            raise HTTPException(409, str(e))

    @app.post("/api/videos/{vid}/related-done")
    def related_done(vid: int) -> dict:
        video_or_404(vid)
        db.update_video(vid, related_done=1)
        return public(db.get_video(vid))

    @app.post("/api/videos/{vid}/long-parts")
    def long_parts(vid: int, body: LongParts) -> dict:
        """Re-render a long video with new kept parts (cuts put back on the Matches page)."""
        v = video_or_404(vid)
        if v.get("kind") != "long":
            raise HTTPException(404, "not a long video")
        if v["status"] in ("uploading", "uploaded") or state["busy"].get(vid):
            raise HTTPException(409, "It can't be changed right now")
        order = v.get("sources") or [v.get("source_id")]
        if any(not (s := db.get_source(x)) or not Path(s["path"]).exists() for x in order):
            raise HTTPException(409, "A recording of this match was deleted, so it can't be re-cut")
        if not body.parts:
            raise HTTPException(400, "A long video needs at least one part")
        last: tuple[int, float] = (-1, -1.0)
        last_end = 0.0
        for sid, a, b in body.parts:
            if sid not in order:
                raise HTTPException(400, "unknown recording")
            src = db.get_source(sid)
            dur = float(((src or {}).get("events") or {}).get("duration") or 0)
            if not src or not 0 <= a < b <= dur + 0.05:
                raise HTTPException(400, "each part needs 0 <= start < end <= the recording's length")
            pos = order.index(sid)
            if (pos, a) < last or (pos == last[0] and a < last_end):
                raise HTTPException(400, "parts must be in order and must not overlap")
            last, last_end = (pos, a), b
        parts = [[sid, round(a, 2), round(b, 2)] for sid, a, b in body.parts]
        kw: dict = {}
        if body.intro_set:
            kw["intro"] = None
            if body.intro is not None:
                from ..longform import INTRO_EDIT_MAX_S, INTRO_EDIT_MIN_S
                try:
                    isid, ia, ib = int(body.intro["source_id"]), float(body.intro["start"]), float(body.intro["end"])
                except (KeyError, TypeError, ValueError):
                    raise HTTPException(400, "the intro needs source_id, start and end")
                isrc = db.get_source(isid) if isid in order else None
                idur = float(((isrc or {}).get("events") or {}).get("duration") or 0)
                if not isrc or not 0 <= ia < ib <= idur + 0.05:
                    raise HTTPException(400, "the intro must be inside one of this video's matches")
                if not INTRO_EDIT_MIN_S - 0.05 <= ib - ia <= INTRO_EDIT_MAX_S + 0.05:
                    raise HTTPException(400, f"the intro must be {INTRO_EDIT_MIN_S:g} to {INTRO_EDIT_MAX_S:g} s long")
                kw["intro"] = {"source_id": isid, "start": round(ia, 2), "end": round(min(ib, idur), 2),
                               "manual": True}      # set by hand: kept when only the ranges change later
        state["busy"][vid] = "re-rendering"

        def run() -> None:
            try:
                pipe.rerender_long(vid, parts, **kw)
            except Exception as e:
                log.exception("long video re-render failed")
                db.update_video(vid, error=str(e)[:2000])
            finally:
                state["busy"].pop(vid, None)

        threading.Thread(target=run, daemon=True).start()
        return public(db.get_video(vid))

    # thumbnails of long videos -------------------------------------------------
    def long_or_404(vid: int) -> dict:
        v = video_or_404(vid)
        if v.get("kind") != "long":
            raise HTTPException(404, "not a long video")
        return v

    def clean_spec(vid: int, d: dict) -> ThumbSpec:
        """A spec from the page: art only from the art folder, the background always this video's frame."""
        s = ThumbSpec.from_dict(d)
        folder = pipe.art_folder()
        if s.art:
            try:
                ok = folder and Path(s.art).resolve().is_relative_to(Path(folder).resolve()) and Path(s.art).exists()
            except (OSError, ValueError):
                ok = False
            if not ok:
                s.art = None
        s.frame = str(pipe.thumb_bg(vid))
        for k in ("chat_name", "chat_text", "headline", "stat_value", "stat_label"):
            setattr(s, k, str(getattr(s, k) or "")[:120])
        return s

    def thumbs_view(v: dict) -> dict:
        opts = v.get("thumb_options") or {}
        if not opts.get("items") or opts.get("style") != THUMB_STYLE or not all((pipe.data / "thumbs" / f"opt_{v['id']}_{i}.jpg").exists() for i in range(4)):
            opts = pipe.make_thumb_options(v["id"], opts.get("seed"))
        hero = pipe.main_hero(v.get("sources") or [v.get("source_id")])
        return {"options": opts["items"], "seed": opts["seed"], "rev": opts.get("rev", 0), "choice": v.get("thumb_choice"),
                "art_folder": pipe.art_folder(), "hero": hero,
                "art_count": len(find_art(hero, pipe.art_folder())) if hero else 0}

    @app.get("/api/videos/{vid}/thumbs")
    def thumbs(vid: int) -> dict:
        return thumbs_view(long_or_404(vid))

    @app.post("/api/videos/{vid}/thumbs/more")
    def more_thumbs(vid: int) -> dict:
        v = long_or_404(vid)
        pipe.make_thumb_options(vid, ((v.get("thumb_options") or {}).get("seed") or vid) + 1000)
        return thumbs_view(db.get_video(vid))

    @app.get("/media/thumbopt/{vid}/{i}")
    def thumb_option(vid: int, i: int) -> FileResponse:
        f = pipe.data / "thumbs" / f"opt_{vid}_{i}.jpg"
        if not 0 <= i < 4 or not f.exists():
            raise HTTPException(404, "no such thumbnail")
        return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

    @app.post("/api/thumbs/preview")
    def thumb_preview(body: ThumbBody) -> Response:
        long_or_404(body.vid or 0)
        import io

        buf = io.BytesIO()
        compose(clean_spec(body.vid, body.spec), pipe.data / "art_cache").save(buf, "JPEG", quality=85)
        return Response(buf.getvalue(), media_type="image/jpeg")

    @app.post("/api/videos/{vid}/thumb")
    def choose_thumb(vid: int, body: ThumbBody) -> dict:
        v = long_or_404(vid)
        if v["status"] == "uploading" or state["busy"].get(vid):
            raise HTTPException(409, "It's busy right now; choose when it's done")
        spec = clean_spec(vid, body.spec)
        out = save_jpeg(compose(spec, pipe.data / "art_cache"), Path(v["path"]).parent / f"thumb_{vid}.jpg")
        db.update_video(vid, thumb=str(out), thumb_choice=spec.to_dict(), thumb_error=None)
        old = Path(v["thumb"]) if v.get("thumb") else None
        if old and old != out and old.parent == pipe.data / "thumbs":
            old.unlink(missing_ok=True)   # the first frame isn't needed once a thumbnail is chosen
        if v["status"] == "uploaded" and v.get("youtube_id"):
            send_thumbnail(vid)
        return public(db.get_video(vid))

    @app.get("/api/videos/{vid}/art")
    def art_list(vid: int) -> list[dict]:
        v = long_or_404(vid)
        hero = pipe.main_hero(v.get("sources") or [v.get("source_id")])
        items = all_art(pipe.art_folder())
        mine = {x.path for x in find_art(hero, pipe.art_folder())} if hero else set()
        main = [a for a in items if a.path in mine]
        rest = [a for a in items if a not in main]
        return [{"path": str(a.path), "hero": a.hero, "skin": a.skin, "main": a in main} for a in main + rest]

    def send_thumbnail(vid: int) -> None:
        """Upload the chosen thumbnail of an uploaded long video (in the background)."""
        def run() -> None:
            v = db.get_video(vid)
            try:
                youtube.set_thumbnail(v["youtube_id"], Path(v["thumb"]), yt_secret, yt_token)
                db.update_video(vid, thumb_error=None)
            except Exception as e:
                log.exception("thumbnail upload failed")
                db.update_video(vid, thumb_error=youtube.friendly_error(e)[:500])
        threading.Thread(target=run, daemon=True).start()

    @app.post("/api/videos/{vid}/thumb-upload")
    def thumb_upload(vid: int) -> dict:
        v = long_or_404(vid)
        if v["status"] != "uploaded" or not v.get("youtube_id") or not v.get("thumb_choice"):
            raise HTTPException(409, "Upload the video and choose a thumbnail first")
        send_thumbnail(vid)
        return public(db.get_video(vid))

    @app.post("/api/matches/{vid}/shorts")
    def match_shorts(vid: int, body: MatchShorts) -> dict:
        v = video_or_404(vid)
        if v.get("kind") != "long":
            raise HTTPException(404, "not a long video")
        try:
            res = pipe.make_match_shorts(vid, body.indexes)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        names = {s: Path((db.get_source(s) or {}).get("path", "")).name for s, _ in res.skipped}
        return {"shorts": [{"hero": p.hero, "length": p.length, "sources": p.source_ids} for p in res.shorts],
                "skipped": [{"id": s, "name": names[s], "reason": r} for s, r in res.skipped], "not_enough": []}

    @app.get("/api/compilations")
    def compilations() -> list[dict]:
        lk = Lookup()
        return [public(v, lk) for v in db.list_videos("compilation")]

    @app.post("/api/clips/compile")
    def compile_clips(body: MakeShorts) -> dict:
        try:
            r = pipe.make_compilation(body.sources)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        r["skipped"] = [{"id": s, "reason": why} for s, why in r["skipped"]]
        r["left"] = [x for x in r["left"] if x not in {s["id"] for s in r["skipped"]}]
        return r

    @app.post("/api/videos/{vid}/reject")
    def reject(vid: int) -> dict:
        v = video_or_404(vid)
        if v["status"] not in ("review", "failed"):
            raise HTTPException(409, f"video is {v['status']}")
        db.update_video(vid, status="rejected")
        pipe.move_video(vid, "rejected")
        return public(db.get_video(vid))

    @app.post("/api/videos/{vid}/restore")
    def restore(vid: int) -> dict:
        v = video_or_404(vid)
        if v["status"] != "rejected":
            raise HTTPException(409, f"video is {v['status']}")
        if v.get("kind") == "long" and originals_gone(v):   # same rule as Add to review
            raise HTTPException(409, "Its recordings were deleted, so it can't go back to review")
        db.update_video(vid, status="review")
        pipe.move_video(vid, "review")
        return public(db.get_video(vid))

    @app.post("/api/videos/{vid}/retitle")
    def retitle(vid: int) -> dict:
        v = video_or_404(vid)
        if not v.get("highlights"):   # match videos and compilations: a fresh order of their own ideas
            import random

            opts = list(v.get("title_options") or [])
            random.shuffle(opts)
            db.update_video(vid, title_options=opts)
            return {**public(db.get_video(vid)), "titles_source": "templates"}
        segs = [Highlight(**h) for h in v["highlights"]]
        frames =[Path(v["thumb"])] if v.get("thumb") and Path(v["thumb"]).exists() else []
        hero = ((db.get_source(v["source_id"]) or {}).get("events") or {}).get("hero") or ""
        meta = suggest(segs, frames, cfg["titles"], seed=None, hero=hero)   # no seed: a fresh shuffle each click
        db.update_video(vid, title_options=meta["titles"])
        return {**public(db.get_video(vid)), "titles_source": meta.get("source")}

    @app.post("/api/videos/{vid}/trim")
    def trim(vid: int, body: Trim) -> dict:
        v = video_or_404(vid)
        if v["status"] not in ("review", "library"):
            raise HTTPException(409, f"video is {v['status']}")
        if state["busy"].get(vid):
            raise HTTPException(409, f"Wait until it's done {state['busy'][vid]}")
        old = v["highlights"]
        if not body.segments:
            raise HTTPException(400, "A Short needs at least one clip")
        segs = []
        for i, s in enumerate(body.segments):
            k = i if s.index is None else s.index
            if not 0 <= k < len(old):
                raise HTTPException(400, "unknown clip")
            if not 0 <= s.start < s.end:
                raise HTTPException(400, "each segment needs 0 <= start < end")
            h = {**old[k], "start": round(s.start, 2), "end": round(s.end, 2)}
            if h.get("source_id") is None:
                h["source_id"] = v["source_id"]
            segs.append(Highlight(**h))
        if sum(s.length for s in segs) > 180:
            raise HTTPException(400, "Shorts can be at most 3 minutes")
        state["busy"][vid] = "re-rendering"

        def run() -> None:
            try:
                pipe.rerender(vid, segs)
                # clips removed from the Short no longer count as used by it
                db.update_video(vid, sources=list(dict.fromkeys(h.source_id for h in segs)), source_id=segs[0].source_id)
                extract_frame(v["path"], min(segs[0].length * 0.5, 4.0), v["thumb"], 540)
            except Exception as e:
                log.exception("re-render failed")
                db.update_video(vid, error=str(e)[:2000])
            finally:
                state["busy"].pop(vid, None)

        threading.Thread(target=run, daemon=True).start()
        return public(db.get_video(vid))

    @app.get("/api/videos/{vid}/audio")
    def audio_check(vid: int) -> dict:
        """Audio holes in the source recording that fall inside this Short's clips.

        Reads only the clips' stretches of the recording, and a Short found clean is remembered
        (audio_fixed=1), so the check runs once per Short, not on every launch."""
        v = video_or_404(vid)
        if v.get("audio_fixed"):
            return {"gaps": []}
        segs = [Highlight(**h) for h in v["highlights"]]
        by_file: dict[str, list[tuple[float, float]]] = {}
        for path, h in zip(pipe.segment_sources(v, segs), segs):
            by_file.setdefault(path, []).append((h.start, h.end))
        gaps = []
        try:
            for path, ranges in by_file.items():
                gaps += audio_gaps(path, ranges)
        except Exception:
            log.exception("audio check failed for Short %s", vid)
            return {"gaps": []}
        hits = [{"at": g[0], "length": g[1]} for g in gaps]
        if not hits:
            db.update_video(vid, audio_fixed=1)
        return {"gaps": hits}

    @app.post("/api/videos/{vid}/resync")
    def resync(vid: int) -> dict:
        """Re-render with gap-aware audio so sound lines up with the picture again."""
        v = video_or_404(vid)
        if v["status"] not in ("review", "failed", "library"):
            raise HTTPException(409, f"video is {v['status']}")
        if state["busy"].get(vid):
            raise HTTPException(409, f"already {state['busy'][vid]}")
        segs = [Highlight(**h) for h in v["highlights"]]   # keep the stored play order (clips may differ)
        state["busy"][vid] = "fixing audio sync"

        def run() -> None:
            try:
                pipe.rerender(vid, segs)
                db.update_video(vid, audio_fixed=1)
            except Exception as e:
                log.exception("audio re-sync failed")
                db.update_video(vid, error=str(e)[:2000])
            finally:
                state["busy"].pop(vid, None)

        threading.Thread(target=run, daemon=True).start()
        return public(db.get_video(vid))

    @app.get("/media/video/{vid}")
    def media_video(vid: int, request: Request) -> Response:
        v = video_or_404(vid)
        return video_response(v["path"], request)

    @app.get("/media/thumb/{vid}")
    def media_thumb(vid: int) -> FileResponse:
        v = video_or_404(vid)
        if not v.get("thumb") or not Path(v["thumb"]).exists():
            raise HTTPException(404, "no thumbnail")
        # the page changes the URL after a re-render, so the browser may cache each version
        return FileResponse(v["thumb"], media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

    @app.post("/api/processing/start")
    def processing_start() -> dict:
        """Scan the recording folders, process what's new, and keep watching for more."""
        folders = cfg.watch_folders or []
        if not folders:
            raise HTTPException(409, "Add your recordings folder first")
        if not any(Path(f).is_dir() for f in folders):
            raise HTTPException(409, f"Your recordings folder can't be found: {', '.join(folders)}")
        if not name_known():
            raise HTTPException(409, "Tell the app your in-game name first, so it can find your kills")
        return {"running": True, "queued": pipe.start_processing()}

    @app.post("/api/clips/stop")
    def stop_making() -> dict:
        pipe.stop_making()
        return {"ok": True}

    @app.post("/api/processing/stop")
    def processing_stop() -> dict:
        pipe.stop_processing()
        return {"running": False}

    @app.post("/api/sources/{sid}/retry")
    def retry(sid: int) -> dict:
        s = db.get_source(sid)
        if not s or s["status"] not in ("failed", "no_highlight"):
            raise HTTPException(409, "only failed or skipped recordings can be retried")
        db.update_source(sid, status="queued", error=None)
        if pipe.running.is_set():
            pipe.jobs.put(sid)
        return {"ok": True, "waiting_for_start": not pipe.running.is_set()}

    # clips (the gallery) --------------------------------------------------
    @app.get("/api/clips")
    def clips(kind: str = "") -> list[dict]:
        """Every clip (not full matches) with its hero, highlights and whether a Short uses it.
        kind=match: the full matches instead, for Make matches (newest recording first)."""
        if kind == "match":
            return match_clips()
        edited = db.edited_map()
        computed = {c.source_id: c for c in pipe.clips()}
        out = []
        for s in db.sources_with_status("done", "no_highlight", "queued", "analyzing", "failed"):
            ev = s.get("events") or {}
            if pipe.is_match(ev):
                continue
            c = computed.get(s["id"])
            hls = c.highlights if c else []
            out.append({"id": s["id"], "name": Path(s["path"]).name, "duration": ev.get("duration"),
                        "hero": ev.get("hero"), "hero_manual": bool(ev.get("hero_manual")), "status": s["status"],
                        "seconds": round(sum(h.length for h in hls), 1),
                        "highlights": [{"start": h.start, "end": h.end, "label": h.label} for h in hls],
                        "edited_by": edited.get(s["id"]), "making": s["id"] in pipe.making})
        out.sort(key=lambda c: c["name"].lower(), reverse=True)
        return out

    @app.post("/api/clips/make")
    def make(body: MakeShorts) -> dict:
        try:
            res = pipe.make_shorts(body.sources)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        names = {s: Path((db.get_source(s) or {}).get("path", "")).name for s, _ in res.skipped}
        return {
            "shorts": [{"hero": p.hero, "length": p.length, "sources": p.source_ids} for p in res.shorts],
            "skipped": [{"id": s, "name": names[s], "reason": r} for s, r in res.skipped],
            "not_enough": [{"hero": h, "seconds": sec,
                            "message": f"{h}: {sec:g} s of highlights, not enough for a "
                                       f"{cfg['short'].get('min_seconds', 0):g} s Short"}
                           for h, sec in res.not_enough],
        }

    @app.post("/api/clips/{sid}/hero")
    def clip_hero(sid: int, body: ClipHero) -> dict:
        hero = body.hero.strip()
        if not valid_name(hero):
            raise HTTPException(400, "Pick a hero")
        if not db.get_source(sid):
            raise HTTPException(404, "clip not found")
        pipe.set_hero(sid, safe_name(hero))
        return {"ok": True}

    @app.post("/api/clips/{sid}/unmark")
    def unmark(sid: int) -> dict:
        if not db.get_source(sid):
            raise HTTPException(404, "clip not found")
        db.unmark_source(sid)
        return {"ok": True}

    def recycle_clip(sid: int) -> str | None:
        """Send one clip's recording to the Recycle Bin. Returns why it couldn't, or None."""
        if not (src := db.get_source(sid)):
            return "clip not found"
        if sid in pipe.making:
            return "it's being made into a Short right now"
        if src["status"] == "analyzing":
            return "it's being analysed right now; stop Processing or wait until it's done"
        if any(sid in g for g in pipe.long_queue):
            return "it's waiting to become a match video"
        if bs := blockers([sid]):
            return blocked_why(bs)
        try:
            pipe.recycle_source(sid)
        except OSError as e:
            return f"Could not delete: {e}"
        return None

    @app.post("/api/clips/{sid}/delete")
    def delete_clip(sid: int) -> dict:
        why = recycle_clip(sid)
        if why == "clip not found":
            raise HTTPException(404, why)
        if why:
            raise HTTPException(500 if why.startswith("Could not delete") else 409, why)
        return {"ok": True}

    def match_source_or_409(sid: int) -> dict:
        s = db.get_source(sid)
        if not s:
            raise HTTPException(404, "clip not found")
        if not pipe.is_match(s.get("events")) or s["status"] != "done":
            raise HTTPException(409, "Shorts can be picked like this only from an analysed full match")
        return s

    @app.get("/api/clips/{sid}/match-highlights")
    def clip_match_highlights(sid: int) -> list[dict]:
        """The highlights of a full match recording, to pick Shorts from (no match video needed)."""
        match_source_or_409(sid)
        return pipe.source_highlights([sid])

    @app.post("/api/clips/{sid}/match-shorts")
    def clip_match_shorts(sid: int, body: MatchShorts) -> dict:
        match_source_or_409(sid)
        try:
            res = pipe.make_source_shorts([sid], body.indexes)
        except RuntimeError as e:
            raise HTTPException(409, str(e))
        names = {s: Path((db.get_source(s) or {}).get("path", "")).name for s, _ in res.skipped}
        return {"shorts": [{"hero": p.hero, "length": p.length, "sources": p.source_ids} for p in res.shorts],
                "skipped": [{"id": s, "name": names[s], "reason": r} for s, r in res.skipped], "not_enough": []}

    @app.post("/api/clips/delete")
    def delete_clips(body: MakeShorts) -> dict:
        deleted, failed = [], []
        for sid in dict.fromkeys(body.sources):
            why = recycle_clip(sid)
            (failed.append({"id": sid, "reason": why}) if why else deleted.append(sid))
        return {"deleted": deleted, "failed": failed}

    @app.get("/media/clipthumb/{sid}")
    def clip_thumb(sid: int) -> FileResponse:
        f = pipe.data / "thumbs" / f"clip_{sid}.jpg"
        if not f.exists():
            s = db.get_source(sid)
            if not s or not Path(s["path"]).exists():
                raise HTTPException(404, "clip not found")
            c = pipe._clip(s)
            ev = s.get("events") or {}
            t = c.highlights[0].start + 2 if c and c.highlights else (ev.get("duration") or 4) / 2
            try:
                extract_frame(s["path"], t, f, 320)
            except Exception:
                raise HTTPException(404, "no thumbnail")
        return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})

    # heroes ----------------------------------------------------------------
    def hero_sources() -> list[dict]:
        return db.sources_with_status("done", "no_highlight", "failed")

    @app.get("/api/heroes")
    def heroes() -> dict:
        srcs = hero_sources()
        counts: dict[str, int] = {}
        for s in srcs:
            h = (s.get("events") or {}).get("hero")
            if h:
                counts[h] = counts.get(h, 0) + 1
        known = [{"name": n, "count": counts.get(n, 0),
                  "refs": [f"/media/heroref/{n}/{f.name}" for f in files]}
                 for n, files in pipe.heroes.heroes().items()]
        unknown_bars = {s["id"]: pipe.portraits / f"{s['id']}.png" for s in srcs
                        if not (s.get("events") or {}).get("hero") and (pipe.portraits / f"{s['id']}.png").exists()}
        unknown = [{"key": g["key"], "sources": g["sources"], "image": f"/media/herobar/{g['key']}"}
                   for g in group_unknown(unknown_bars)]
        return {"known": known, "unknown": unknown, "all": OW_HEROES}

    @app.post("/api/heroes/name")
    def name_hero(body: HeroName) -> dict:
        import cv2

        hero = body.hero.strip()
        if not valid_name(hero):
            raise HTTPException(400, 'Hero name must be 1 to 40 characters, without < > : " / \\ | ? * or dots at the ends')
        img = images.read(pipe.portraits / f"{body.source}.png")
        if img is None:
            raise HTTPException(404, "No ability bar saved for that recording")
        pipe.heroes.add(hero, img)
        pipe.reidentify(added=safe_name(hero))
        return heroes()

    @app.post("/api/heroes/forget")
    def forget_hero(body: dict) -> dict:
        hero = str(body.get("hero", "")).strip()
        if not valid_name(hero):
            raise HTTPException(400, "Unknown hero name")
        pipe.heroes.remove(hero)
        pipe.reidentify(removed=hero)
        return heroes()

    @app.get("/media/herobar/{sid}")
    def media_herobar(sid: int) -> FileResponse:
        f = pipe.portraits / f"{sid}.png"
        if not f.exists():
            raise HTTPException(404, "no ability bar")
        return FileResponse(f, media_type="image/png")

    @app.get("/media/heroref/{hero}/{name}")
    def media_heroref(hero: str, name: str) -> FileResponse:
        root = pipe.heroes.folder.resolve()
        f = (root / hero / name).resolve()
        if root not in f.parents or not f.exists() or f.suffix != ".png":
            raise HTTPException(404, "not found")
        return FileResponse(f, media_type="image/png")

    # settings ------------------------------------------------------------
    def settings_view() -> dict:
        folders = cfg.get("folders") or {}
        return {
            "watch_folders": list(cfg.watch_folders or []),
            "review_folder": folders.get("review", ""),
            "compilations_folder": folders.get("compilations", ""),
            "full_matches_folder": folders.get("full_matches", ""),
            "long_form": {k: (cfg.get("long_form") or {}).get(k, d) for k, (_, _, d) in LONG_FORM_KEYS.items()},
            "long_titles": list(cfg.get("long_titles") or []),
            "art_folder": (cfg.get("thumbnails") or {}).get("art_folder", ""),
            "headlines": list((cfg.get("thumbnails") or {}).get("headlines") or []),
            "highlights": {k: cfg["highlights"].get(k) for k in HIGHLIGHT_KEYS},
            "max_seconds": cfg["short"].get("max_seconds"),
            "templates": templates(cfg["titles"]),
            "custom_templates": bool(cfg["titles"].get("templates")),
            "privacy": cfg["youtube"].get("privacy", "public"),
            "default_tags": cfg["youtube"].get("default_tags", []),
            "client_secret_path": str(yt_secret),
        }

    # first-time setup ----------------------------------------------------
    search = NameSearch()

    def name_known() -> bool:
        return bool(name_picture(cfg, "2026") or name_picture(cfg, "2023"))

    def recordings() -> list[Path]:
        """Every recording in the watched folders, newest first."""
        files = []
        for folder in cfg.watch_folders or []:
            for p in Path(folder).glob(cfg.file_glob):
                try:
                    files.append((p.stat().st_mtime, p))
                except OSError:      # deleted this moment
                    pass
        return [p for _, p in sorted(files, key=lambda x: x[0], reverse=True)]

    def typed_name(name: str) -> str:
        name = clean_name(name)
        if not name:
            raise HTTPException(400, "Type your in-game name")
        if len(name) > 24:
            raise HTTPException(400, "That name is too long")
        return name

    @app.get("/api/setup")
    def setup_view() -> dict:
        pic = name_picture(cfg, "2026") or name_picture(cfg, "2023")
        return {
            "folders": [{"path": f, "exists": Path(f).is_dir(), "recordings": sum(1 for _ in Path(f).glob(cfg.file_glob))}
                        for f in cfg.watch_folders or []],
            "name": {"set": pic is not None, "player": cfg.get("player_name") or "",
                     "v": int(pic.stat().st_mtime) if pic else 0},
            "search": search.view(),
        }

    @app.post("/api/setup/name/find")
    def find_my_name(body: PlayerName) -> dict:
        """Look for the typed name in the newest recordings (in the background: poll /api/setup)."""
        name = typed_name(body.name)
        if not readable(name):
            raise HTTPException(400, "The app can't read that alphabet by itself. Use a screenshot instead")
        if not ocr_available():
            raise HTTPException(400, "Windows text recognition (English) isn't installed. Use a screenshot instead")
        files = recordings()
        if not files:
            raise HTTPException(409, "There are no recordings in your folder yet. Record a match, then come back")
        save_settings(cfg, {"player_name": name})
        search.start(files, name)
        return search.view()

    @app.post("/api/setup/name/stop")
    def stop_finding() -> dict:
        search.stop()
        return search.view()

    @app.post("/api/setup/name/confirm")
    def confirm_name() -> dict:
        """ "Yes, that's me": from now on this picture is how kills are found."""
        found = search.found
        if found is None:
            raise HTTPException(409, "There is no name to confirm. Look for it again")
        save_name_picture(cfg, found.template)
        search.stop()
        return {"ok": True}

    @app.post("/api/setup/name/picture")
    def name_from_screenshot(body: NamePicture) -> dict:
        """The name cut out of a screenshot by hand, for names the app can't find itself."""
        name = typed_name(body.name)
        try:
            raw = base64.b64decode(body.image.split(",", 1)[1], validate=True)
            img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
        except (IndexError, ValueError, cv2.error):
            raise HTTPException(400, "That picture can't be read")
        try:
            tpl = tidy_crop(img)
        except ValueError as e:
            raise HTTPException(400, str(e))
        search.stop()
        save_name_picture(cfg, tpl)
        save_settings(cfg, {"player_name": name})
        return {"ok": True}

    @app.get("/media/name/{which}")
    def media_name(which: str) -> Response:
        """"found": the kill-feed row the name was read in. "mine": the saved picture."""
        if which == "found" and search.found is not None:
            data = cv2.imencode(".png", search.found.preview)[1].tobytes()
        elif which == "mine" and (pic := name_picture(cfg, "2026") or name_picture(cfg, "2023")):
            data = pic.read_bytes()
        else:
            raise HTTPException(404, "no name picture")
        return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})

    def clean_path(p: str) -> str:
        return p.strip().strip('"').replace(chr(92), "/")

    @app.get("/api/settings")
    def get_settings() -> dict:
        return settings_view()

    @app.put("/api/settings")
    def put_settings(body: SettingsPatch) -> dict:
        patch: dict = {}
        if body.watch_folders is not None:
            folders = list(dict.fromkeys(clean_path(f) for f in body.watch_folders if f.strip()))
            for f in folders:
                if not Path(f).is_dir():
                    raise HTTPException(400, f"Folder not found: {f}")
            patch["watch_folders"] = folders
        for key, stage in (("review_folder", "review"), ("compilations_folder", "compilations"),
                           ("full_matches_folder", "full_matches")):
            val = getattr(body, key)
            if val is not None:
                val = clean_path(val)
                if not val or not Path(val).is_absolute():
                    raise HTTPException(400, "Shorts folders need a full path, like E:/Youtube/To review")
                patch.setdefault("folders", {})[stage] = val
        if body.highlights:
            hl = {}
            for k, v in body.highlights.items():
                if k not in HIGHLIGHT_KEYS:
                    raise HTTPException(400, f"Unknown setting {k}")
                lo, hi = HIGHLIGHT_KEYS[k]
                if not lo <= v <= hi:
                    raise HTTPException(400, f"{k} must be between {lo} and {hi}")
                hl[k] = v
            patch["highlights"] = hl
        if body.long_form:
            lf = {}
            for k, v in body.long_form.items():
                if k not in LONG_FORM_KEYS:
                    raise HTTPException(400, f"Unknown setting {k}")
                lo, hi, _ = LONG_FORM_KEYS[k]
                if not lo <= v <= hi:
                    raise HTTPException(400, f"{k} must be between {lo} and {hi}")
                lf[k] = v
            patch["long_form"] = lf
        th: dict = {}
        if body.art_folder is not None:
            val = clean_path(body.art_folder)
            if not val or not Path(val).is_absolute():
                raise HTTPException(400, "The hero art folder needs a full path, like E:/Youtube/Hero art")
            Path(val).mkdir(parents=True, exist_ok=True)
            th["art_folder"] = val
        if body.headlines is not None:
            th["headlines"] = [h.strip() for h in body.headlines if h.strip()][:50]
        if th:
            patch["thumbnails"] = th
        if body.long_titles is not None:
            patch["long_titles"] = [t.strip() for t in body.long_titles if t.strip()][:50]
        if body.max_seconds is not None:
            if not 10 <= body.max_seconds <= 60:
                raise HTTPException(400, "Short length must be 10 to 60 s")
            patch["short"] = {"max_seconds": body.max_seconds}
        if body.reset_templates:
            patch["titles"] = {"templates": None}
        elif body.templates is not None:
            allowed = set(TITLES) | {"descriptions"}
            if set(body.templates) - allowed:
                raise HTTPException(400, "Unknown template group")
            patch["titles"] = {"templates": {k: [t for t in v if t.strip()] for k, v in body.templates.items()}}
        yt: dict = {}
        if body.privacy is not None:
            if body.privacy not in ("public", "unlisted", "private"):
                raise HTTPException(400, "Privacy must be public, unlisted or private")
            yt["privacy"] = body.privacy
        if body.default_tags is not None:
            yt["default_tags"] = [t.strip() for t in body.default_tags if t.strip()][:30]
        if yt:
            patch["youtube"] = yt
        save_settings(cfg, patch)
        if "watch_folders" in patch and watcher is not None:
            watcher.reschedule()
        return settings_view()

    @app.post("/api/titles/preview")
    def preview_titles(body: dict) -> dict:
        """Titles your templates would give for your newest Shorts."""
        own = {"templates": body.get("templates") or {}}
        out = []
        for v in [x for x in db.list_videos() if x.get("highlights")][:3]:   # the newest Shorts, uploaded or not
            segs = [Highlight(**h) for h in v["highlights"]]
            hero = ((db.get_source(v["source_id"]) or {}).get("events") or {}).get("hero") or ""
            meta = fallback(segs, hero=hero, seed=None, cfg=own)
            out.append({"what": ", ".join(h.label.lower() for h in segs), "hero": hero,
                        "titles": meta["titles"][:3], "description": meta["description"]})
        return {"examples": out}

    # youtube -------------------------------------------------------------
    @app.post("/api/youtube/client-secret")
    def client_secret(body: ClientSecret) -> dict:
        import json

        try:
            data = json.loads(body.content)
        except json.JSONDecodeError:
            raise HTTPException(400, "That file isn't valid JSON")
        app_type = next((k for k in ("installed", "web") if k in data), None)
        if not app_type or "client_id" not in data[app_type]:
            raise HTTPException(400, "That isn't an OAuth client file. In Google Cloud, create one under "
                                     "Credentials, OAuth client ID, Desktop app")
        if app_type != "installed":
            raise HTTPException(400, "This is a Web application client. Create a Desktop app client instead")
        yt_secret.parent.mkdir(parents=True, exist_ok=True)
        yt_secret.write_text(body.content, encoding="utf-8")
        return {"ok": True}

    @app.post("/api/youtube/signout")
    def signout() -> dict:
        yt_token.unlink(missing_ok=True)
        return {"ok": True}

    @app.post("/api/youtube/signin")
    def signin() -> dict:
        if not yt_secret.exists():
            raise HTTPException(400, f"Put your OAuth client file at {yt_secret} first (see README)")

        def run() -> None:
            state["signin"] = "waiting for you in the browser"
            try:
                youtube.sign_in(yt_secret, yt_token)
                state["signin"] = None
            except Exception as e:
                log.exception("YouTube sign-in failed")
                state["signin"] = f"failed: {e}"

        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    return app
