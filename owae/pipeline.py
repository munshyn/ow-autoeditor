"""Processes recordings and makes Shorts.

Start/Stop analyses recordings (kills, grapples, hero). Shorts are made only when you pick clips on
the Clips page: make_shorts() packs them into one-hero Shorts of at most 30 s and renders them."""
from __future__ import annotations

import contextlib
import subprocess
import logging
import queue
import shutil
import threading
import time
from pathlib import Path

from .analyzer import Analysis, analyze, setup_end
from .config import Config
from .db import DB
from .heroes import HeroBank, identify, safe_name, sample_bars
from .highlights import Highlight, find_highlights
from .recycle import send_to_recycle_bin
from .renderer import Cancelled, extract_frame, render_compilation, render_short
from .shortplan import Clip, PlannedShort, PlanResult, plan_compilations, plan_shorts
from .longform import chapters, intro_len, match_order, match_parts, pick_intro, recorded_at, to_cut_time
from .namefinder import name_picture
from . import images, ocr
from .art import find_art
from .thumbs import STYLE as THUMB_STYLE, compose, save_jpeg, suggest_thumbs
from .titles import long_meta, suggest

log = logging.getLogger(__name__)

CHAT_V = 2          # how a match's chat was read: 2 = orange global chat from the chat box (1: subtitles)


GAME_EXE = "Overwatch.exe"
EVERY_KILL_HEROES = {"Widowmaker"}   # Shorts on these heroes use every kill, not only multi-kills


def all_kills(hero: str | None, is_widow: bool = False) -> bool:
    """True when every kill should become a highlight: a Widowmaker recording."""
    return hero in EVERY_KILL_HEROES or is_widow


@contextlib.contextmanager
def _low_priority():
    """Windows gives everything else the CPU first while this runs (below-normal priority)."""
    try:
        import ctypes

        k = ctypes.windll.kernel32
        k.GetCurrentProcess.restype = ctypes.c_void_p
        me = ctypes.c_void_p(k.GetCurrentProcess())
        before = k.GetPriorityClass(me)
        k.SetPriorityClass(me, 0x4000)          # BELOW_NORMAL_PRIORITY_CLASS
    except Exception:
        yield
        return
    try:
        yield
    finally:
        k.SetPriorityClass(me, before or 0x20)  # back to what it was (NORMAL_PRIORITY_CLASS)


def overwatch_running() -> bool:
    """Is Overwatch open? (Windows' own process list)"""
    try:
        out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True, timeout=10, creationflags=0x08000000).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return GAME_EXE.lower() in out.lower()


class Pipeline:
    def __init__(self, cfg: Config, db: DB):
        self.cfg = cfg
        self.db = db
        self.data = cfg.path(cfg.data_dir)
        self.jobs: queue.Queue[int] = queue.Queue()
        self.current: dict | None = None      # {"source": path, "stage": str, "progress": float}
        self._thread: threading.Thread | None = None
        # Nothing is analysed until you press Start: then the folder is scanned, new recordings are
        # picked up as they appear, and the queue is worked through. Stop pauses all of it.
        self.running = threading.Event()
        self.cancel = threading.Event()
        self.heroes = HeroBank(cfg.path("assets/heroes"))
        self.portraits = self.data / "heroes"   # each recording's ability bar
        self.portraits.mkdir(exist_ok=True)
        self.making: set[int] = set()           # clips in the Shorts being made right now
        self.make_cancel = threading.Event()    # Stop for making Shorts (separate from analysis)
        self.make_errors: list[str] = []        # why Shorts from the last Make Shorts failed
        self.making_now: dict | None = None     # {"label", "stage"} of the Short being rendered
        self._make_thread: threading.Thread | None = None
        self._make_lock = threading.Lock()
        self.long_queue: list[list[int]] = []   # groups of matches waiting to become long videos (Make matches)
        self._making_group: list[int] = []      # the group being made now, in play order

    PENDING = ("review", "failed", "uploading")   # not on YouTube yet: still needs its recordings

    @staticmethod
    def source_ids(v: dict) -> list[int]:
        return [s for s in dict.fromkeys(v.get("sources") or [v.get("source_id")]) if s is not None]

    def in_use(self, sids: list[int], except_vid: int | None = None) -> list[dict]:
        """Shorts and match videos still in review (or failed or uploading) that use any of these
        recordings: those recordings must not be deleted."""
        want = set(sids)
        return [v for v in self.db.list_videos() if v["status"] in self.PENDING and v["id"] != except_vid
                and want & set(self.source_ids(v))]

    def is_match(self, events: dict | None) -> bool:
        """A recording longer than long_form.min_minutes is a full match (a long video), not a clip."""
        ev = events or {}
        if ev.get("kind") in ("match", "clip"):     # analysed: what it was found to be stays
            return ev["kind"] == "match"
        minutes = (self.cfg.get("long_form") or {}).get("min_minutes", 2.5)
        return ev.get("duration", 0) > 60 * minutes

    # queue -----------------------------------------------------------------
    def add_file(self, path: Path) -> bool:
        """Register a recording. Returns True if it was new and got queued."""
        st = path.stat()
        if self.db.relink_source(str(path), st.st_size):
            log.info("re-linked moved recording %s", path.name)
            return False
        sid = self.db.add_source(str(path), st.st_size, st.st_mtime)
        if sid:
            self.jobs.put(sid)
            log.info("queued %s", path.name)
            return True
        return False

    def scan_folders(self) -> int:
        """Queue every recording in the watch folders that hasn't been seen before."""
        n = 0
        for folder in self.cfg.watch_folders:
            for p in sorted(Path(folder).glob(self.cfg.file_glob)):
                n += self.add_file(p)
        return n

    def requeue_pending(self) -> None:
        """After a restart, continue sources that never finished."""
        for s in self.db.sources_with_status("queued", "analyzing"):
            self.jobs.put(s["id"])

    def requeue_old_matches(self) -> int:
        """Full matches analysed before match analysis existed (no `kind`) go back in line, once."""
        n = 0
        for s in self.db.sources_with_status("done", "no_highlight"):
            ev = s.get("events") or {}
            if self.is_match(ev) and (ev.get("kind") != "match" or "chat" not in ev   # chat/map came later
                                      or "setup_end" not in ev                        # so did the start trim
                                      or ev.get("chat_v") != CHAT_V):                 # chat: orange global chat only
                self.db.update_source(s["id"], status="queued")
                n += 1
        return n

    def start(self) -> None:
        """Start the worker thread. It stays idle until start_processing()."""
        if n := self.requeue_old_matches():
            log.info("%d full match(es) queued again for match analysis", n)
        # a file that was mid-analysis when the app closed goes back in line
        for s in self.db.sources_with_status("analyzing"):
            self.db.update_source(s["id"], status="queued")
        self._thread = threading.Thread(target=self._worker, daemon=True, name="pipeline")
        self._thread.start()

    def start_processing(self) -> int:
        """Scan the folders and work through every unprocessed recording. Returns how many are waiting."""
        if not self.running.is_set():
            self.cancel.clear()
            self._drain()
            self.relink_moved()      # first, so a waiting recording that moved isn't opened at its old path
            self.requeue_pending()
            self.running.set()
        self.scan_folders()
        return self.jobs.qsize()

    def relink_moved(self) -> int:
        """Point records of moved recordings at their new place (without queueing anything)."""
        n = 0
        for folder in self.cfg.watch_folders:
            for p in Path(folder).glob(self.cfg.file_glob):
                n += bool(self.db.relink_source(str(p), p.stat().st_size))
        return n

    def stop_processing(self) -> None:
        """Pause: drop the queue and stop the recording being worked on (it is redone next time)."""
        self.running.clear()
        self.cancel.set()
        self._drain()

    def _drain(self) -> None:
        while True:
            try:
                self.jobs.get_nowait()
            except queue.Empty:
                return

    def _worker(self) -> None:
        while True:
            self.running.wait()
            try:
                sid = self.jobs.get(timeout=1)
            except queue.Empty:
                continue
            if not self.running.is_set():
                continue
            try:
                with _low_priority():   # the PC stays responsive while recordings are analysed
                    self.process(sid)
            except Cancelled:
                log.info("stopped; source %s goes back in line", sid)
                self.db.update_source(sid, status="queued")
            except Exception as e:  # keep the worker alive for the next file
                log.exception("processing failed for source %s", sid)
                self.db.update_source(sid, status="failed", error=str(e)[:2000])
            finally:
                self.current = None

    # work ------------------------------------------------------------------
    def _stage(self, src: str, stage: str, progress: float = 0.0) -> None:
        if stage == "analyzing" and self.cancel.is_set():   # rendering is stopped inside render_short
            raise Cancelled()
        if stage == "analyzing":
            self._wait_for_game(src, progress)
        self.current = {"source": Path(src).name, "stage": stage, "progress": round(progress, 3)}

    GAME_CHECK_S = 5.0

    def game_running(self) -> bool:
        """Is Overwatch open? (checked at most every 5 s)"""
        now = time.time()
        if now - getattr(self, "_game_at", 0.0) > self.GAME_CHECK_S:
            self._game, self._game_at = overwatch_running(), now
        return self._game

    def _wait_for_game(self, src: str, progress: float) -> None:
        """Analysis waits while Overwatch is open: it never competes with the game (or its recording)."""
        while self.game_running():
            if self.cancel.is_set():
                raise Cancelled()
            self.current = {"source": Path(src).name, "stage": "paused while Overwatch is open",
                            "progress": round(progress, 3)}
            time.sleep(2)

    def process(self, sid: int) -> int | None:
        src = self.db.get_source(sid)
        if not src or src["status"] not in ("queued", "analyzing", "failed"):
            return None
        path = src["path"]
        cfg = self.cfg
        self.db.update_source(sid, status="analyzing", error=None)
        self._stage(path, "analyzing")
        a = analyze(path, name_picture(cfg, "2023"), cfg.path(cfg.grapple_template),
                    cfg.analysis.samples_per_second, cfg.analysis.name_match_threshold,
                    progress=lambda p: self._stage(path, "analyzing", p),
                    name_tpl_2026_path=name_picture(cfg, "2026"),
                    respawn_tpl_path=cfg.path(cfg["respawn_template"]) if cfg.get("respawn_template") else None,
                    setup_tpl_path=cfg.path(cfg["setup_template"]) if cfg.get("setup_template") else None,
                    replay_tpl_path=cfg.path(cfg["replay_template"]) if cfg.get("replay_template") else None)
        hero = self._set_portrait(sid, [p for _, p in a.portraits])
        old = src.get("events") or {}
        if old.get("hero_manual"):   # a hero you picked yourself survives re-analysis
            hero = old.get("hero")
        hls = find_highlights(a, cfg["highlights"], all_kills=all_kills(hero, a.is_widow))
        events = {**a.to_dict(), "hero": hero, "hero_manual": bool(old.get("hero_manual")),
                  "highlights": [h.to_dict() for h in hls]}
        if self.is_match(events):   # a full match: kept whole, its long video is cut from the HUD timeline
            events.update(kind="match", heroes=self._hero_stretches(a.portraits, a.hud), chat=[], map=None, chat_v=CHAT_V,
                          setup_end=setup_end(a.setup_seen, play_from=min([*a.kills, *a.deaths], default=None)))
            if ocr.available():     # chat lines (thumbnails) and the map name (titles), read on this PC
                self._stage(path, "reading chat")
                own = cfg.get("player_name") or ""
                read = ocr.read_many_with_colour([crop for _, crop in a.chat_crops])   # 2x scale: same lines, half the time
                events["chat"] = ocr.dedupe_chat([c for (t, _), lines in zip(a.chat_crops, read)
                                                  for c in ocr.parse_chat(lines, round(t, 2), own)])
                events["map"] = self._read_map(path, a.deaths)
            status = "done"
        else:
            events.update(kind="clip")
            events.pop("hud", None)
            status = "done" if hls else "no_highlight"
        self.db.update_source(sid, status=status, events=events)
        log.info("%s: analysed, %d kills, %d highlight(s)", Path(path).name, len(a.kills), len(hls))
        if events.get("kind") == "match":
            self.refresh_long_ideas(sid)
        return None

    # clips and Shorts ------------------------------------------------------
    def _clip(self, s: dict) -> Clip:
        ev = s.get("events") or {}
        a = Analysis(duration=ev.get("duration", 0), fps=ev.get("fps", 60), kills=ev.get("kills", []),
                     deaths=ev.get("deaths", []), grapples=ev.get("grapples", []), is_widow=ev.get("is_widow", False))
        every_kill = all_kills(ev.get("hero"), a.is_widow)
        hls = [Highlight(**{**h.to_dict(), "source_id": s["id"]})
               for h in find_highlights(a, self.cfg["highlights"], all_kills=every_kill)]
        return Clip(s["id"], s["path"], ev.get("hero"), hls)

    def clips(self) -> list[Clip]:
        """Every analysed clip (not full matches), highlights worked out with the current settings."""
        return [self._clip(s) for s in self.db.sources_with_status("done", "no_highlight")
                if not self.is_match(s.get("events"))]

    def make_shorts(self, source_ids: list[int]) -> PlanResult:
        """Plan Shorts from the ticked clips and render them in the background. Returns the plan."""
        with self._make_lock:
            if self.making or (self._make_thread and self._make_thread.is_alive()):
                raise RuntimeError("already making Shorts")
            all_clips = {c.source_id: c for c in self.clips()}
            edited = self.db.edited_map()
            picked, skipped = [], []
            for sid in dict.fromkeys(source_ids):
                c = all_clips.get(sid)
                if c is None:
                    skipped.append((sid, "not analysed yet"))
                elif not Path(c.path).exists():
                    skipped.append((sid, "file missing"))
                else:
                    picked.append(c)
            pool = [c for sid, c in all_clips.items()
                    if sid not in edited and sid not in source_ids and Path(c.path).exists()]
            short = self.cfg["short"]
            res = plan_shorts(picked, pool, short.get("min_seconds", 0), short.get("max_seconds", 30))
            res.skipped = skipped + res.skipped
            if res.shorts:
                self.making = {sid for p in res.shorts for sid in p.source_ids}
                self.make_cancel.clear()
                self.make_errors = []
                self._make_thread = threading.Thread(target=self._make, args=(res.shorts,), daemon=True,
                                                     name="make-shorts")
                self._make_thread.start()
            return res

    def _make(self, plans: list[PlannedShort], parent_id: int | None = None, mix: bool = False) -> None:
        try:
            for i, p in enumerate(plans, 1):
                if self.make_cancel.is_set():
                    return
                self.making_now = {"label": f"{p.hero} · {p.length:.0f} s", "stage": f"Making Short {i} of {len(plans)}"}
                try:
                    self._render_plan(p, parent_id, mix)
                except Cancelled:
                    log.info("making Shorts stopped")
                    return
                except Exception as e:
                    log.exception("making a %s Short failed", p.hero)
                    self.make_errors.append(f"{p.hero} Short ({p.length:.0f} s) failed: {str(e)[:300]}")
        finally:
            self.making = set()
            self.making_now = None
            self._next_long()

    # compilations ----------------------------------------------------------
    def _duration(self, s: dict) -> float:
        d = (s.get("events") or {}).get("duration")
        if d:
            return float(d)
        try:
            import av

            with av.open(s["path"]) as f:
                return float(f.duration or 0) / 1e6
        except Exception:
            return 0.0

    def make_compilation(self, source_ids: list[int]) -> dict:
        """The last 30 s of each ticked clip, oldest first, up to 5 min, as one 16:9 video.
        Renders in the background; the clips it used go to the Recycle Bin afterwards."""
        with self._make_lock:
            if self.making or (self._make_thread and self._make_thread.is_alive()):
                raise RuntimeError("already making something")
            clips, skipped = [], []
            for sid in dict.fromkeys(source_ids):
                s = self.db.get_source(sid)
                if not s or not Path(s["path"]).exists():
                    skipped.append((sid, "file missing"))
                    continue
                clips.append((sid, s["path"], self._duration(s)))
            groups = plan_compilations(clips, self.cfg.get("compilation", {}).get("max_seconds", 300),
                                       self.cfg.get("compilation", {}).get("piece_seconds", 30))
            used = [p[0] for g in groups for p in g]
            if groups:
                self.making = set(used)
                self.make_cancel.clear()
                self.make_errors = []
                self._make_thread = threading.Thread(target=self._compile_all, args=(groups,), daemon=True,
                                                     name="compile")
                self._make_thread.start()
            return {"compilations": len(groups), "clips": len(used),
                    "seconds": round(sum(e - s for g in groups for _, s, e in g)),
                    "sources": used, "left": [c[0] for c in clips if c[0] not in set(used)], "skipped": skipped}

    def _compile_all(self, groups: list[list[tuple[int, float, float]]]) -> None:
        try:
            for i, parts in enumerate(groups, 1):
                if self.make_cancel.is_set() or not self._compile(parts, f"{i} of {len(groups)}"):
                    return
        finally:
            self.making = set()
            self.making_now = None
            self._next_long()

    def _compile(self, parts: list[tuple[int, float, float]], which: str = "") -> bool:
        """Render one compilation. Returns False if it was stopped."""
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{parts[0][0]}"
        out = self.folder("compilations") / f"compilation_{stamp}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.making_now = {"label": f"{len(parts)} clips", "stage": f"Making compilation {which}".strip()}
            files = [(self.db.get_source(sid)["path"], s, e) for sid, s, e in parts]
            try:
                duration = render_compilation(files, out, self.cfg["short"], cancel=self.make_cancel)
            except BaseException:
                out.unlink(missing_ok=True)
                raise
            thumb = extract_frame(out, min(3.0, duration / 2), self.data / "thumbs" / f"compilation_{stamp}.jpg", 640)
            vid = self.db.add_video(
                source_id=None, sources=[p[0] for p in parts], kind="compilation", path=str(out), thumb=str(thumb),
                duration=duration, highlights=[], status="compilation",
                title=f"Compilation · {time.strftime('%d %b %Y').lstrip('0')} · {len(parts)} clips")
            log.info("compilation #%d ready: %d clips, %.0f s", vid, len(parts), duration)
            for sid, _, _ in parts:
                if self.in_use([sid]):   # a Short or match video in review still needs it
                    continue
                try:
                    self.recycle_source(sid)
                except OSError as e:
                    log.warning("compiled, but could not delete clip %s: %s", sid, e)
        except Cancelled:
            log.info("compilation stopped")
            return False
        except Exception as e:
            log.exception("compilation failed")
            self.make_errors.append(f"Compilation failed: {str(e)[:300]}")
        return True

    def recycle_source(self, sid: int) -> None:
        """Send a clip's recording to the Recycle Bin and forget it."""
        s = self.db.get_source(sid)
        if not s:
            return
        send_to_recycle_bin(Path(s["path"]))
        self.db.delete_source(sid)
        (self.data / "thumbs" / f"clip_{sid}.jpg").unlink(missing_ok=True)

    def delete_video(self, vid: int) -> None:
        """Send a Short or compilation (and its thumbnail) to the Recycle Bin and forget it."""
        v = self.db.get_video(vid)
        if not v:
            return
        for f in (v.get("path"), v.get("thumb")):
            if f:
                send_to_recycle_bin(Path(f))
        for f in [*(self.data / "thumbs").glob(f"opt_{vid}_*.jpg"), self.data / "thumbs" / f"long_{vid}_bg.jpg"]:
            f.unlink(missing_ok=True)     # SQLite may give this id to a new video: no leftovers
        self.db.delete_video(vid)

    def stop_making(self) -> None:
        """Stop the Shorts being made; the one in progress is thrown away, its clips stay unedited.
        Match videos still waiting are not made; they show in Full matches, Failed with Try again."""
        with self._make_lock:
            dropped, self.long_queue = self.long_queue, []
            self.make_cancel.set()
        for group in dropped:
            for sid in group:
                s = self.db.get_source(sid)
                if s:
                    self.db.update_source(sid, events={**(s.get("events") or {}),
                                                       "long_error": "Stopped before it was made", "long_group": list(group)})

    # long videos -----------------------------------------------------------
    # thumbnails for long videos ----------------------------------------------
    def main_hero(self, group: list[int]) -> str | None:
        """The hero played longest (by HUD time) across these recordings."""
        t: dict[str, float] = {}
        for sid in group:
            s = self.db.get_source(sid) if sid is not None else None
            for h in ((s or {}).get("events") or {}).get("heroes") or []:
                if h.get("hero"):
                    t[h["hero"]] = t.get(h["hero"], 0) + h["end"] - h["start"]
        return max(t, key=t.get) if t else None

    def best_moment(self, vid: int) -> float:
        """Where in the long video its biggest highlight is (for thumbnail frames)."""
        v = self.db.get_video(vid) or {}
        parts = v.get("parts") or []
        hls = [(sid, h) for sid in v.get("sources") or [] if (s := self.db.get_source(sid))
               for h in self._clip(s).highlights]
        best = max(hls, key=lambda x: x[1].score, default=None)
        t = to_cut_time(best[0], best[1].start + min(3.0, best[1].length / 2), parts,
                        intro_len(v.get("intro"))) if best else None
        return t if t is not None else min(30.0, (v.get("duration") or 60) / 2)

    def art_folder(self) -> str:
        return (self.cfg.get("thumbnails") or {}).get("art_folder") or ""

    def thumb_bg(self, vid: int) -> Path:
        """A frame of the long video's best moment: the background when there's no hero art."""
        bg = self.data / "thumbs" / f"long_{vid}_bg.jpg"
        if not bg.exists():
            v = self.db.get_video(vid)
            extract_frame(v["path"], self.best_moment(vid), bg, 1920)
        return bg

    def make_thumb_options(self, vid: int, seed: int | None = None) -> dict:
        """4 thumbnail suggestions for a long video, saved as data/thumbs/opt_<vid>_<i>.jpg."""
        v = self.db.get_video(vid)
        group = v.get("sources") or [v.get("source_id")]
        hero = self.main_hero(group)
        art = [str(a.path) for a in find_art(hero, self.art_folder())] if hero else []
        events = [((self.db.get_source(s) or {}).get("events") or {}) for s in group]
        info = {"kills": sum(len(e.get("kills") or []) for e in events),
                "deaths": sum(len(e.get("deaths") or []) for e in events),
                "chat": [c for e in events for c in e.get("chat") or []]}
        seed = vid if seed is None else seed
        specs = suggest_thumbs(info, art, str(self.thumb_bg(vid)), (self.cfg.get("thumbnails") or {}).get("headlines") or [], seed)
        cache = self.data / "art_cache"
        for i, s in enumerate(specs):
            save_jpeg(compose(s, cache), self.data / "thumbs" / f"opt_{vid}_{i}.jpg")
        opts = {"seed": seed, "rev": int((v.get("thumb_options") or {}).get("rev") or 0) + 1,
                "items": [s.to_dict() for s in specs], "style": THUMB_STYLE}
        self.db.update_video(vid, thumb_options=opts)
        return opts

    def match_highlights(self, long_vid: int) -> list[dict]:
        """The highlights of a long video's matches (current settings), in recording order, each with
        the hero being played then."""
        v = self.db.get_video(long_vid) or {}
        return self.source_highlights(v.get("sources") or [v.get("source_id")])

    def source_highlights(self, sids: list) -> list[dict]:
        """The highlights of these match recordings (current settings), in that order, each with the
        hero being played then. `index` numbers them across all of them."""
        out: list[dict] = []
        for sid in sids:
            s = self.db.get_source(sid) if sid is not None else None
            if not s:
                continue
            stretches = (s.get("events") or {}).get("heroes") or []
            for h in self._clip(s).highlights:
                near = min(stretches, default=None,
                           key=lambda x: 0 if x["start"] <= h.start <= x["end"] else min(abs(h.start - x["start"]), abs(h.start - x["end"])))
                out.append({"source_id": sid, "start": h.start, "end": h.end, "label": h.label, "kills": h.kills,
                            "kind": h.kind, "score": h.score, "hero": near["hero"] if near else None})
        for i, h in enumerate(out):
            h["index"] = i
        return out

    def make_match_shorts(self, long_vid: int, indexes: list[int]) -> PlanResult:
        """Shorts from the picked highlights of a long video's matches (see make_source_shorts)."""
        v = self.db.get_video(long_vid) or {}
        return self.make_source_shorts(v.get("sources") or [v.get("source_id")], indexes)

    def make_source_shorts(self, sids: list, indexes: list[int]) -> PlanResult:
        """Shorts (at most short.max_seconds, one hero each) from the picked highlights of these match
        recordings. They stand on their own (no link to a match video). Renders in the background."""
        with self._make_lock:
            if self.making or (self._make_thread and self._make_thread.is_alive()):
                raise RuntimeError("already making something")
            want = set(indexes)
            groups: dict[tuple[int, str], list[Highlight]] = {}
            skipped: list[tuple[int, str]] = []
            for h in self.source_highlights(sids):
                if h["index"] not in want:
                    continue
                if not h["hero"]:
                    skipped.append((h["source_id"], "hero not recognised"))
                    continue
                groups.setdefault((h["source_id"], h["hero"]), []).append(
                    Highlight(h["start"], h["end"], h["kills"], h["kind"], h["score"], h["label"], h["source_id"]))
            clips = [Clip(sid, self.db.get_source(sid)["path"], hero, hls) for (sid, hero), hls in groups.items()]
            res = plan_shorts(clips, [], 0, self.cfg["short"].get("max_seconds", 30))
            res.skipped = skipped + res.skipped
            if res.shorts:
                self.making = {sid for p in res.shorts for sid in p.source_ids}
                self.make_cancel.clear()
                self.make_errors = []
                self._make_thread = threading.Thread(target=self._make, args=(res.shorts, None, True),
                                                     daemon=True, name="match-shorts")
                self._make_thread.start()
            return res

    def refresh_long_ideas(self, sid: int) -> None:
        """A match was analysed again (chat, map): its long video gets fresh title and thumbnail ideas.
        The title the user has stays."""
        for v in self.db.list_videos():
            if v.get("kind") != "long" or sid not in (v.get("sources") or []):
                continue
            try:
                group = v["sources"]
                evs = [((self.db.get_source(s) or {}).get("events") or {}) for s in group]
                hls = [(s, h) for s in group if (src := self.db.get_source(s)) for h in self._clip(src).highlights]
                when = recorded_at((self.db.get_source(group[0]) or {}).get("path", "")) or time.time()
                info = {"hero": self.main_hero(group), "kills": sum(len(e.get("kills") or []) for e in evs),
                        "deaths": sum(len(e.get("deaths") or []) for e in evs), "matches": len(group),
                        "date": time.strftime("%d %b %Y", time.localtime(when)).lstrip("0"), "map": evs[0].get("map"),
                        "chapters": chapters(v.get("parts") or [], [(s, h.start, h.label) for s, h in hls],
                                             intro_len(v.get("intro")))}
                self.db.update_video(v["id"], title_options=long_meta(info, self.cfg, seed=v["id"])["titles"])
                self.make_thumb_options(v["id"], (v.get("thumb_options") or {}).get("seed"))
            except Exception:
                log.exception("could not refresh ideas for long video %s", v["id"])

    def _read_map(self, path: str, deaths: list[float]) -> str | None:
        """The map name from the scoreboard on a death screen (at most 3 single frames)."""
        import av

        y0, y1, x0, x1 = ocr.MAP_AREA
        try:
            with av.open(path) as f:
                v = f.streams.video[0]
                for d in deaths[:3]:
                    t = d + 1.5
                    f.seek(int(max(0.0, t - 1) / v.time_base), stream=v)
                    for fr in f.decode(v):
                        if fr.time is not None and fr.time >= t:
                            img = fr.to_ndarray(format="bgr24")
                            if img.shape[1] != 1920:
                                import cv2
                                img = cv2.resize(img, (1920, 1080))
                            name = ocr.match_map(" ".join(ocr.read_lines(img[y0:y1, x0:x1], scale=2)))
                            if name:
                                return name
                            break
        except Exception:
            log.exception("could not read the map name")
        return None

    MAX_MATCHES = 3

    def make_matches(self, source_ids: list[int]) -> list[int]:
        """Make one long video from 1-3 analysed matches (the Make matches button), most kills first.
        Returns the play order. A match may have been used in another video before."""
        ids = list(dict.fromkeys(source_ids))
        if not 1 <= len(ids) <= self.MAX_MATCHES:
            raise ValueError(f"Up to {self.MAX_MATCHES} matches per video")
        rows = []
        for sid in ids:
            s = self.db.get_source(sid)
            ev = (s or {}).get("events") or {}
            if not s or s["status"] != "done" or ev.get("kind") != "match":
                raise ValueError("Only analysed full matches can be made into a video")
            if not Path(s["path"]).exists():
                raise ValueError("A recording of this match is missing (moved or deleted)")
            rows.append(s)
        return self._queue_long(ids, match_order(rows))

    def retry_long(self, source_ids: list[int]) -> list[int]:
        """Try again: a failed group, made again in the order it had."""
        ids = list(dict.fromkeys(source_ids))
        for sid in ids:
            s = self.db.get_source(sid)
            if not s or not Path(s["path"]).exists():
                raise ValueError("A recording of this match is missing (moved or deleted)")
        if not 1 <= len(ids) <= self.MAX_MATCHES:
            raise ValueError(f"Up to {self.MAX_MATCHES} matches per video")
        return self._queue_long(ids, ids)

    def _queue_long(self, ids: list[int], order: list[int]) -> list[int]:
        with self._make_lock:
            if set(ids) & ({x for g in self.long_queue for x in g} | set(self.making)):
                raise ValueError("A match you ticked is already being made")
            for sid in ids:
                ev = dict((self.db.get_source(sid) or {}).get("events") or {})
                if {"long_error", "long_group"} & ev.keys():
                    ev.pop("long_error", None)
                    ev.pop("long_group", None)
                    self.db.update_source(sid, events=ev)
            self.long_queue.append(list(order))
        self._next_long()
        return list(order)

    def long_waiting(self) -> list[dict]:
        """The long video being made and the ones waiting, in play order."""
        out = [{"sources": list(self._making_group), "state": "making"}] if self.making and self._making_group else []
        return out + [{"sources": list(g), "state": "waiting"} for g in self.long_queue]

    def _next_long(self) -> None:
        """Start making the waiting long videos if nothing else is being made."""
        with self._make_lock:
            t = self._make_thread
            if self.making or not self.long_queue or (t and t.is_alive() and t is not threading.current_thread()):
                return
            group = self.long_queue.pop(0)
            self.making = set(group)            # the slot is taken now, before the thread runs
            self._making_group = list(group)
            self.make_cancel.clear()
            self._make_thread = threading.Thread(target=self._long_all, args=(group,), daemon=True, name="long-video")
            self._make_thread.start()

    def _long_all(self, group: list[int]) -> None:
        try:
            n = 0
            while group is not None and not self.make_cancel.is_set():
                n += 1
                try:
                    self._render_long(group, f"({n}/{n + len(self.long_queue)})")
                except Cancelled:
                    log.info("long video stopped")
                    return
                with self._make_lock:
                    group = self.long_queue.pop(0) if self.long_queue and not self.make_cancel.is_set() else None
                    if group is not None:
                        self.making = set(group)
                        self._making_group = list(group)
        finally:
            self.making = set()
            self._making_group = []
            self.making_now = None
            self._next_long()

    @staticmethod
    def _intro(hls: list, srcs: dict, parts: list) -> dict | None:
        kills = {sid: list((s.get("events") or {}).get("kills") or []) for sid, s in srcs.items() if s}
        return pick_intro(hls, kills, parts)

    @staticmethod
    def _intro_clip(intro: dict | None, srcs: dict) -> tuple | None:
        return (srcs[intro["source_id"]]["path"], intro["start"], intro["end"]) if intro else None

    def _render_long(self, group: list[int], which: str = "") -> int | None:
        """Render one long video from a group of matches. Returns its id, None if it failed."""
        lf = self.cfg.get("long_form") or {}
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out = self.folder("full_matches") / f"long_{group[0]}_{stamp}.mp4"
        self.making_now = {"label": f"{len(group)} {'matches' if len(group) > 1 else 'match'}",
                           "stage": f"Making long video {which}".strip()}
        try:
            srcs = {sid: self.db.get_source(sid) for sid in group}
            missing = [sid for sid, s in srcs.items() if not s or not Path(s["path"]).exists()]
            if missing:
                raise RuntimeError("a recording of this match is missing (moved or deleted)")
            parts = [list(p) for sid in group for p in match_parts(sid, srcs[sid].get("events") or {}, lf)]
            hls = [(sid, h) for sid in group for h in self._clip(srcs[sid]).highlights]
            intro = self._intro(hls, srcs, parts)
            off = intro_len(intro)
            out.parent.mkdir(parents=True, exist_ok=True)
            try:
                duration = render_compilation([(srcs[sid]["path"], a, b) for sid, a, b in parts], out,
                                              self.cfg["short"], cancel=self.make_cancel, mix_tracks=True,
                                              intro=self._intro_clip(intro, srcs))
            except BaseException:
                out.unlink(missing_ok=True)
                raise
            best = max(hls, key=lambda x: x[1].score, default=None)
            t = to_cut_time(best[0], best[1].start + min(3.0, best[1].length / 2), parts, off) if best else None
            thumb = extract_frame(out, t if t is not None else min(30.0, duration / 2),
                                  self.data / "thumbs" / f"long_{group[0]}_{stamp}.jpg", 1280)
            hero_time: dict[str, float] = {}
            for sid in group:
                for h in (srcs[sid].get("events") or {}).get("heroes") or []:
                    if h.get("hero"):
                        hero_time[h["hero"]] = hero_time.get(h["hero"], 0) + h["end"] - h["start"]
            when = recorded_at(srcs[group[0]]["path"]) or time.time()
            info = {"hero": max(hero_time, key=hero_time.get) if hero_time else None,
                    "kills": sum(len((srcs[s].get("events") or {}).get("kills", [])) for s in group),
                    "deaths": sum(len((srcs[s].get("events") or {}).get("deaths", [])) for s in group),
                    "matches": len(group), "date": time.strftime("%d %b %Y", time.localtime(when)).lstrip("0"),
                    "map": (srcs[group[0]].get("events") or {}).get("map"),
                    "chapters": chapters(parts, [(sid, h.start, h.label) for sid, h in hls], off)}
            meta = long_meta(info, self.cfg, seed=group[0])
            tags = [t for t in dict.fromkeys([*meta["tags"], *self.cfg.youtube.default_tags]) if t != "shorts"]
            vid = self.db.add_video(
                source_id=group[0], sources=group, kind="long", path=str(out), thumb=str(thumb), duration=duration,
                highlights=[], parts=parts, title=meta["titles"][0], title_options=meta["titles"],
                description=meta["description"], tags=tags, privacy=self.cfg.youtube.privacy, status="review",
                audio_fixed=1, intro=intro, manual=1)
            log.info("long video #%d ready: %d match(es), %.0f s", vid, len(group), duration)
            try:
                self.make_thumb_options(vid)
            except Exception:
                log.exception("thumbnail suggestions failed for long video %s", vid)
            return vid
        except Cancelled:
            raise
        except Exception as e:
            log.exception("long video failed")
            for sid in group:
                s = self.db.get_source(sid)
                if s:
                    self.db.update_source(sid, events={**(s.get("events") or {}), "long_error": str(e)[:500],
                                                       "long_group": list(group)})
            self.make_errors.append(f"Long video failed: {str(e)[:300]}")
            return None

    def _render_plan(self, p: PlannedShort, parent_id: int | None = None, mix: bool = False) -> int:
        segs = [h for _, h in p.parts]
        paths = [self.db.get_source(sid)["path"] for sid, _ in p.parts]
        stamp = time.strftime("%Y%m%d-%H%M%S")
        tag = f"{p.source_ids[0]}_{stamp}"
        out = self.folder("review") / f"short_{tag}.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            duration = render_short(paths, segs, out, self.cfg["short"], cancel=self.make_cancel, mix_tracks=mix)
        except BaseException:
            out.unlink(missing_ok=True)
            raise
        frames: list[Path] = []
        offset = 0.0
        for i, h in enumerate(segs):
            t = offset + min(h.length * 0.5, 4.0)
            frames.append(extract_frame(out, t, self.data / "thumbs" / f"short_{tag}_{i}.jpg", 540))
            offset += h.length
        meta = suggest(segs, frames, self.cfg["titles"], seed=p.source_ids[0], hero=p.hero)
        vid = self.db.add_video(
            source_id=p.source_ids[0], sources=p.source_ids, kind="short", path=str(out), thumb=str(frames[0]),
            duration=duration, highlights=[h.to_dict() for h in segs], title=meta["titles"][0],
            title_options=meta["titles"], description=meta["description"],
            tags=list(dict.fromkeys([*meta.get("tags", []), *self.cfg.youtube.default_tags])),
            privacy=self.cfg.youtube.privacy, status="library", audio_fixed=1, parent_id=parent_id)
        log.info("Short #%d ready: %s, %.0f s from %d clip(s)", vid, p.hero, duration, len(p.source_ids))
        return vid

    def segment_sources(self, v: dict, segs: list[Highlight]) -> list[str]:
        """The recording each segment of a Short is cut from (older Shorts have just one)."""
        out = []
        for h in segs:
            s = self.db.get_source(h.source_id) if h.source_id is not None else None
            out.append(s["path"] if s else v["source_path"])
        return out

    def review_shorts(self) -> list[dict]:
        """Shorts waiting for review (match videos are in review too now; they're not Shorts)."""
        return [v for v in self.db.list_videos("review") if v.get("kind") != "long"]

    def discard_review_shorts(self) -> int:
        """Send every Short waiting for review to the Recycle Bin; their clips become unedited."""
        n = 0
        for v in self.review_shorts():
            for f in (v.get("path"), v.get("thumb")):
                if f:
                    send_to_recycle_bin(Path(f))
            self.db.delete_video(v["id"])
            n += 1
        return n

    # heroes ----------------------------------------------------------------
    def _hero_stretches(self, portraits: list[tuple[float, object]], hud: list[list[float]]) -> list[dict]:
        """The hero played in each HUD stretch of a match (None if unknown); neighbours with the same
        hero are merged."""
        raw = []
        for start, end in hud:
            bars = [b for t, b in portraits if start <= t <= end]
            raw.append([start, end, identify(bars, self.heroes)[0] if bars else None])
        # a stretch with no recognised hero (a short HUD flash) takes its neighbour's hero
        for i, r in enumerate(raw):
            if r[2] is None:
                r[2] = next((x[2] for x in reversed(raw[:i]) if x[2]), None) or next((x[2] for x in raw[i + 1:] if x[2]), None)
        out: list[dict] = []
        for start, end, hero in raw:
            if out and out[-1]["hero"] == hero:
                out[-1]["end"] = end
            else:
                out.append({"start": start, "end": end, "hero": hero})
        return out

    def _set_portrait(self, sid: int, samples: list) -> str | None:
        """Pick the recording's hero and keep its portrait (for naming unknown heroes in Settings)."""
        import cv2

        hero, rep = identify(samples, self.heroes)
        if rep is not None:
            images.write(self.portraits / f"{sid}.png", rep)
        return hero

    def detect_heroes(self, only_missing: bool = True) -> int:
        """Find the hero of recordings analysed before hero detection existed. Returns how many."""
        n = 0
        for s in self.db.sources_with_status("done", "no_highlight", "failed"):
            ev = s.get("events") or {}
            if only_missing and "hero" in ev:
                continue
            if not Path(s["path"]).exists():
                continue
            hero = self._set_portrait(s["id"], sample_bars(s["path"]))
            self.db.update_source(s["id"], events={**ev, "hero": hero})
            n += 1
        return n

    def set_hero(self, sid: int, hero: str) -> None:
        """You picked the hero for this clip yourself: keep it, and learn its weapon for next time."""
        import cv2

        s = self.db.get_source(sid)
        ev = s.get("events") or {}
        self.db.update_source(sid, events={**ev, "hero": hero, "hero_manual": True})
        bar = images.read(self.portraits / f"{sid}.png")
        if bar is not None and self.heroes.match(bar) != hero:
            self.heroes.add(hero, bar)   # a new look of this hero's weapon (old HUD, skin)
            self.reidentify(added=safe_name(hero))   # unrecognised clips with the same weapon follow

    def recheck_heroes(self) -> dict[int, tuple[str | None, str]]:
        """Match every clip's saved ability bar again (after the matcher improved).
        Heroes you set yourself are left alone. Returns {source id: (old, new)}."""
        import cv2

        changed = {}
        for s in self.db.sources_with_status("done", "no_highlight", "failed"):
            ev = s.get("events") or {}
            if ev.get("hero_manual"):
                continue
            bar = images.read(self.portraits / f"{s['id']}.png")
            new = self.heroes.match(bar) if bar is not None else None
            if new and new != ev.get("hero"):
                self.db.update_source(s["id"], events={**ev, "hero": new})
                changed[s["id"]] = (ev.get("hero"), new)
        return changed

    def reidentify(self, added: str | None = None, removed: str | None = None) -> None:
        """After you name or forget a hero in Settings. Naming only claims unrecognised recordings
        and forgetting only releases that hero's, so other recordings never change hero."""
        import cv2

        for s in self.db.sources_with_status("done", "no_highlight", "failed"):
            ev = s.get("events") or {}
            hero = ev.get("hero")
            if ev.get("hero_manual"):
                continue
            if removed and hero == removed:
                self.db.update_source(s["id"], events={**ev, "hero": None})
            elif added and not hero:
                img = images.read(self.portraits / f"{s['id']}.png")
                if img is not None and self.heroes.match(img) == added:
                    self.db.update_source(s["id"], events={**ev, "hero": added})

    def folder(self, stage: str) -> Path:
        """Folder for Shorts in a stage (review / uploaded / rejected); falls back to data/shorts."""
        folders = self.cfg.get("folders") or {}
        return self.cfg.path(folders[stage]) if stage in folders else self.data / "shorts"

    def move_video(self, vid: int, stage: str) -> Path:
        """Move a Short's file into the folder for `stage` and record the new path."""
        v = self.db.get_video(vid)
        src = Path(v["path"])
        dest_dir = self.folder(stage)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / src.name
        if src.resolve() == dest.resolve() or not src.exists():
            return src
        for attempt in range(5):
            try:
                shutil.move(str(src), str(dest))   # a plain rename on the same drive
                self.db.update_video(vid, path=str(dest))
                return dest
            except PermissionError:   # Windows: the page may still be streaming the file
                time.sleep(1)
        log.warning("could not move %s to %s (file in use); left it where it was", src.name, dest_dir)
        return src

    def rerender_long(self, vid: int, parts: list[list], intro: dict | None | str = "auto") -> None:
        """Make a long video again with new kept parts (cuts put back). Keeps title and privacy;
        the description's chapter lines are rebuilt. The old file stays if rendering fails.
        `intro`: "auto" picks it again from the kept parts; a dict (set in Cuts) or None is used as is."""
        import re

        v = self.db.get_video(vid)
        out = Path(v["path"])
        srcs = {sid: self.db.get_source(sid) for sid in dict.fromkeys(p[0] for p in parts)}
        hls = [(sid, h) for sid, s in srcs.items() if s for h in self._clip(s).highlights]
        if intro == "auto":
            intro = self._intro(hls, srcs, parts)   # chosen again from what is kept
        elif intro and intro["source_id"] not in srcs:   # its match isn't in the video, but it can still open it
            srcs[intro["source_id"]] = self.db.get_source(intro["source_id"])
        off = intro_len(intro)
        tmp = out.with_suffix(".new.mp4")
        try:
            duration = render_compilation([(srcs[s]["path"], a, b) for s, a, b in parts], tmp, self.cfg["short"],
                                          mix_tracks=True, intro=self._intro_clip(intro, srcs))
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        for attempt in range(10):
            try:
                tmp.replace(out)
                break
            except PermissionError:   # Windows: the player may be streaming the old file
                if attempt == 9:
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError("the long video is open somewhere (player?); close it and try again")
                time.sleep(1)
        ch = chapters(parts, [(sid, h.start, h.label) for sid, h in hls], off)
        from .longform import fmt_ts

        desc = v.get("description") or ""
        kept = [ln for ln in desc.split("\n") if not re.match(r"^\d+:\d{2}(:\d{2})? ", ln)]
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
        if ch:
            first, _, rest = text.partition("\n\n")
            text = "\n\n".join(x for x in (first, "\n".join(f"{fmt_ts(t)} {label}" for t, label in ch), rest) if x)
        # a match with no kept part was removed in Cuts: it leaves the video (unedited in Clips again)
        kept = [s for s in (v.get("sources") or [v.get("source_id")]) if any(p[0] == s for p in parts)]
        for k in self.db.children(vid):
            if k.get("source_id") not in kept:
                self.db.update_video(k["id"], parent_id=None)
        self.db.update_video(vid, parts=[list(p) for p in parts], duration=duration, description=text, error=None,
                             intro=intro, sources=kept, source_id=kept[0])
        try:
            (self.data / "thumbs" / f"long_{vid}_bg.jpg").unlink(missing_ok=True)
            self.make_thumb_options(vid, (v.get("thumb_options") or {}).get("seed"))
        except Exception:
            log.exception("thumbnail suggestions failed after re-render of %s", vid)
        try:
            if v.get("thumb_choice") and v.get("thumb"):   # the chosen thumbnail, made again on the new frame
                from .thumbs import ThumbSpec

                spec = ThumbSpec.from_dict(v["thumb_choice"])
                spec.frame = str(self.thumb_bg(vid))
                save_jpeg(compose(spec, self.data / "art_cache"), Path(v["thumb"]))
            elif v.get("thumb"):
                best = max(hls, key=lambda x: x[1].score, default=None)
                t = to_cut_time(best[0], best[1].start + min(3.0, best[1].length / 2), parts, off) if best else None
                extract_frame(out, t if t is not None else min(30.0, duration / 2), Path(v["thumb"]), 1280)
        except Exception:
            log.exception("could not refresh the long video's thumbnail")

    def rerender(self, vid: int, segs: list[Highlight]) -> None:
        """Re-cut an existing Short with edited segment times (keeps title/description)."""
        v = self.db.get_video(vid)
        out = Path(v["path"])
        tmp = out.with_suffix(".new.mp4")
        duration = render_short(self.segment_sources(v, segs), segs, tmp, self.cfg["short"])
        for attempt in range(10):
            try:
                tmp.replace(out)
                break
            except PermissionError:   # Windows: the review page may be streaming the old file
                if attempt == 9:
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError("the Short is open somewhere (player?); close it and try again")
                time.sleep(1)
        self.db.update_video(vid, duration=duration, highlights=[h.to_dict() for h in segs], audio_fixed=1)
