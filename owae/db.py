"""SQLite storage for source recordings and rendered videos."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    path TEXT UNIQUE NOT NULL,
    size INTEGER,
    mtime REAL,
    status TEXT NOT NULL DEFAULT 'queued',   -- queued|analyzing|done|no_highlight|failed
    events TEXT,                              -- JSON from analyzer
    error TEXT,
    created REAL
);
CREATE TABLE IF NOT EXISTS videos (
    id INTEGER PRIMARY KEY,
    source_id INTEGER REFERENCES sources(id),
    kind TEXT NOT NULL DEFAULT 'short',
    path TEXT NOT NULL,
    thumb TEXT,
    duration REAL,
    highlights TEXT,                          -- JSON list used for this cut
    title TEXT,
    title_options TEXT,                       -- JSON list
    description TEXT,
    tags TEXT,                                -- JSON list
    privacy TEXT,
    status TEXT NOT NULL DEFAULT 'review',    -- review|uploading|uploaded|rejected|failed
    youtube_id TEXT,
    error TEXT,
    created REAL
);
"""

MIGRATIONS = [
    "ALTER TABLE videos ADD COLUMN audio_fixed INTEGER DEFAULT 0",  # rendered with gap-aware audio
    "ALTER TABLE videos ADD COLUMN sources TEXT",                   # JSON list of every recording used
    "ALTER TABLE sources ADD COLUMN unmarked_at REAL",              # "Mark unedited" pressed at
    "ALTER TABLE videos ADD COLUMN uploaded_at REAL",               # when it went up to YouTube
    "ALTER TABLE videos ADD COLUMN parent_id INTEGER",              # a match Short's long video
    "ALTER TABLE videos ADD COLUMN parts TEXT",                     # long video: JSON [[source_id, start, end], ...]
    "ALTER TABLE videos ADD COLUMN related_done INTEGER DEFAULT 0", # Related video set in YouTube Studio
    "ALTER TABLE videos ADD COLUMN thumb_options TEXT",             # long video: JSON {seed, items: [thumbnail specs]}
    "ALTER TABLE videos ADD COLUMN thumb_choice TEXT",              # long video: JSON spec of the chosen thumbnail
    "ALTER TABLE videos ADD COLUMN thumb_error TEXT",               # why the thumbnail didn't reach YouTube
    "ALTER TABLE videos ADD COLUMN intro TEXT",                     # long video: JSON {source_id, start, end} or null
    "ALTER TABLE videos ADD COLUMN manual INTEGER DEFAULT 0",       # long video made with Make matches
]
# one-time data moves, by database version (PRAGMA user_version): each runs once, then the version goes up
DATA_MIGRATIONS = [
    # 1: long videos are reviewed in Full matches now (Phase 2 kept them in "library"). Only once:
    # after that "library" means the user took it out of review.
    "UPDATE videos SET status='review' WHERE kind='long' AND status='library'",
]

USES_CLIP = ("library", "review", "uploading", "uploaded", "failed")   # Shorts that count a clip as edited

JSON_FIELDS = {"events", "highlights", "title_options", "tags", "sources", "parts", "thumb_options", "thumb_choice", "intro"}


class DB:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.rev = 0      # bumped on every write
        with self.lock:
            # WAL: a commit costs ~0.1 ms instead of ~5 ms, and reading never waits on a write
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)
            for sql in MIGRATIONS:
                try:
                    self.conn.execute(sql)
                except sqlite3.OperationalError:   # already applied
                    pass
            ver = self.conn.execute("PRAGMA user_version").fetchone()[0]
            for i, sql in enumerate(DATA_MIGRATIONS[ver:], ver + 1):
                self.conn.execute(sql)
                self.conn.execute(f"PRAGMA user_version={i}")
            self._commit()

    def _commit(self) -> None:
        """Commit (lock held) and count the change: the page re-reads its lists only when this moves."""
        self.conn.commit()
        self.rev += 1

    def _row(self, r: sqlite3.Row | None) -> dict | None:
        if r is None:
            return None
        d = dict(r)
        for k in JSON_FIELDS & d.keys():
            if d[k]:
                d[k] = json.loads(d[k])
        return d

    def _enc(self, fields: dict[str, Any]) -> dict[str, Any]:
        return {k: json.dumps(v) if k in JSON_FIELDS and v is not None else v for k, v in fields.items()}

    # sources -----------------------------------------------------------
    def add_source(self, path: str, size: int, mtime: float) -> int | None:
        """Insert a source if new. Returns its id, or None if it already existed."""
        with self.lock:
            cur = self.conn.execute(
                "INSERT OR IGNORE INTO sources(path,size,mtime,created) VALUES(?,?,?,?)",
                (path, size, mtime, time.time()),
            )
            self._commit()
            return cur.lastrowid if cur.rowcount else None

    def relink_source(self, path: str, size: int) -> int | None:
        """A recording that was moved: find its old record (same file name and size, old path gone)
        and point it at the new path. Returns the source id, or None if there's no such record."""
        name = Path(path).name.lower()
        with self.lock:
            if self.conn.execute("SELECT 1 FROM sources WHERE path=?", (path,)).fetchone():
                return None          # this path has its own record already (e.g. it was a copy)
            rows = self.conn.execute(
                "SELECT id, path FROM sources WHERE size=? AND status != 'deleted'", (size,)).fetchall()
            for r in rows:
                if r["path"] != path and Path(r["path"]).name.lower() == name and not Path(r["path"]).exists():
                    self.conn.execute("UPDATE sources SET path=? WHERE id=?", (path, r["id"]))
                    self._commit()
                    return r["id"]
        return None

    def update_source(self, sid: int, **fields: Any) -> None:
        self._update("sources", sid, fields)

    def get_source(self, sid: int, include_deleted: bool = False) -> dict | None:
        q = "SELECT * FROM sources WHERE id=?" + ("" if include_deleted else " AND status != 'deleted'")
        with self.lock:
            return self._row(self.conn.execute(q, (sid,)).fetchone())

    def sources_with_status(self, *statuses: str) -> list[dict]:
        q = f"SELECT * FROM sources WHERE status IN ({','.join('?' * len(statuses))}) ORDER BY path"
        with self.lock:
            return [self._row(r) for r in self.conn.execute(q, statuses).fetchall()]

    def source_counts(self) -> dict[str, int]:
        with self.lock:
            return {r[0]: r[1] for r in self.conn.execute("SELECT status, COUNT(*) FROM sources GROUP BY status")}

    def unmark_source(self, sid: int) -> None:
        """The clip counts as unedited again; Shorts already made from it are left alone."""
        self._update("sources", sid, {"unmarked_at": time.time()})

    def delete_source(self, sid: int) -> None:
        """Forget a recording. The row stays (as 'deleted', path freed) so its id is never given to
        a new recording, which would otherwise inherit this one's Shorts."""
        with self.lock:
            self.conn.execute("UPDATE sources SET status='deleted', path=? WHERE id=?", (f"deleted:{sid}", sid))
            self._commit()

    def edited_map(self) -> dict[int, int]:
        """Clip id -> id of the newest Short (in review or uploaded) that uses it."""
        with self.lock:
            unmarked = {r[0]: r[1] for r in self.conn.execute(
                "SELECT id, unmarked_at FROM sources WHERE unmarked_at IS NOT NULL")}
            rows = self.conn.execute(
                f"SELECT id, source_id, sources, created FROM videos WHERE status IN ({','.join('?' * len(USES_CLIP))})"
                " ORDER BY created", USES_CLIP).fetchall()
        out: dict[int, int] = {}
        for vid, sid, srcs, created in rows:
            for s in (json.loads(srcs) if srcs else [sid]):
                if s is not None and created > (unmarked.get(s) or 0):
                    out[s] = vid
        return out

    # videos ------------------------------------------------------------
    def add_video(self, **fields: Any) -> int:
        fields = self._enc({**fields, "created": time.time()})
        cols = ",".join(fields)
        with self.lock:
            cur = self.conn.execute(
                f"INSERT INTO videos({cols}) VALUES({','.join('?' * len(fields))})", tuple(fields.values())
            )
            self._commit()
            return cur.lastrowid

    def update_video(self, vid: int, **fields: Any) -> None:
        self._update("videos", vid, fields)

    def claim_video(self, vid: int, statuses: tuple[str, ...], **fields: Any) -> bool:
        """Update a video only if its status is one of `statuses`, in one step. False if it wasn't (someone
        else got there first: a second click on Upload, say)."""
        fields = self._enc(fields)
        sets = ",".join(f"{k}=?" for k in fields)
        with self.lock:
            cur = self.conn.execute(f"UPDATE videos SET {sets} WHERE id=? AND status IN ({','.join('?' * len(statuses))})",
                                    (*fields.values(), vid, *statuses))
            self._commit()
            return cur.rowcount == 1

    def reset_interrupted_uploads(self) -> int:
        """Uploads cut off by closing the app: mark them failed so they can be uploaded again."""
        with self.lock:
            cur = self.conn.execute("UPDATE videos SET status='failed', error=? WHERE status='uploading'",
                                    ("The upload was interrupted (the app was closed). Upload it again.",))
            self._commit()
            return cur.rowcount

    def get_video(self, vid: int) -> dict | None:
        with self.lock:
            return self._row(self.conn.execute(
                "SELECT v.*, s.path AS source_path FROM videos v LEFT JOIN sources s ON s.id=v.source_id WHERE v.id=?",
                (vid,)).fetchone())

    def list_videos(self, status: str | None = None) -> list[dict]:
        q = "SELECT v.*, s.path AS source_path FROM videos v LEFT JOIN sources s ON s.id=v.source_id"
        args: tuple = ()
        if status:
            q += " WHERE v.status=?"
            args = (status,)
        q += " ORDER BY v.created DESC"
        with self.lock:
            return [self._row(r) for r in self.conn.execute(q, args).fetchall()]

    def children(self, vid: int) -> list[dict]:
        """The Shorts made from a long video, oldest first."""
        with self.lock:
            return [self._row(r) for r in self.conn.execute(
                "SELECT v.*, s.path AS source_path FROM videos v LEFT JOIN sources s ON s.id=v.source_id"
                " WHERE v.parent_id=? ORDER BY v.created, v.id", (vid,)).fetchall()]

    def long_sources(self) -> list[dict]:
        """Every match video's recordings and upload state (light: for finding a Short's match video)."""
        with self.lock:
            rows = self.conn.execute("SELECT id, source_id, sources, youtube_id, status, privacy, created"
                                     " FROM videos WHERE kind='long'").fetchall()
        return [self._row(r) for r in rows]

    def clear_parent(self, vid: int) -> None:
        """A long video is going away: its Shorts become ordinary Shorts."""
        with self.lock:
            self.conn.execute("UPDATE videos SET parent_id=NULL WHERE parent_id=?", (vid,))
            self._commit()

    def delete_video(self, vid: int) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM videos WHERE id=?", (vid,))
            self._commit()

    def _update(self, table: str, rid: int, fields: dict[str, Any]) -> None:
        if not fields:
            return
        fields = self._enc(fields)
        sets = ",".join(f"{k}=?" for k in fields)
        with self.lock:
            self.conn.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*fields.values(), rid))
            self._commit()
