"""Watches the recording folders and queues new files once they are fully written."""
from __future__ import annotations

import fnmatch
import logging
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from .pipeline import Pipeline

log = logging.getLogger(__name__)
STABLE_SECONDS = 15


class _Handler(FileSystemEventHandler):
    def __init__(self, pattern: str, pending: dict[Path, tuple[int, float]], lock: threading.Lock,
                 running: threading.Event):
        self.pattern, self.pending, self.lock, self.running = pattern, pending, lock, running

    def _touch(self, path: str) -> None:
        if not self.running.is_set():   # processing is off: ignore new files (Start rescans anyway)
            return
        p = Path(path)
        if fnmatch.fnmatch(p.name.lower(), self.pattern.lower()):
            with self.lock:
                self.pending[p] = (-1, time.time())

    def on_created(self, e: FileSystemEvent) -> None:
        if not e.is_directory:
            self._touch(e.src_path)

    def on_modified(self, e: FileSystemEvent) -> None:
        if not e.is_directory:
            self._touch(e.src_path)

    def on_moved(self, e: FileSystemEvent) -> None:
        if not e.is_directory:
            self._touch(e.dest_path)


class FolderWatcher:
    def __init__(self, pipeline: Pipeline):
        self.pipeline = pipeline
        self.pending: dict[Path, tuple[int, float]] = {}
        self.lock = threading.Lock()
        self.observer = Observer()

    def start(self) -> None:
        self.handler = _Handler(self.pipeline.cfg.file_glob, self.pending, self.lock, self.pipeline.running)
        self._schedule()
        self.observer.start()
        threading.Thread(target=self._settle_loop, daemon=True, name="watcher").start()

    def _schedule(self) -> None:
        for folder in self.pipeline.cfg.watch_folders:
            if Path(folder).is_dir():
                self.observer.schedule(self.handler, folder, recursive=False)
                log.info("watching %s", folder)
            else:
                log.warning("watch folder does not exist: %s", folder)

    def reschedule(self) -> None:
        """The watch folder was changed in Settings."""
        self.observer.unschedule_all()
        with self.lock:
            self.pending.clear()
        self._schedule()

    def _settle_loop(self) -> None:
        """Queue a file once its size hasn't changed for STABLE_SECONDS and it can be opened."""
        while True:
            time.sleep(3)
            if not self.pipeline.running.is_set():
                with self.lock:
                    self.pending.clear()
                continue
            now = time.time()
            with self.lock:
                items = list(self.pending.items())
            for p, (last_size, since) in items:
                try:
                    size = p.stat().st_size
                except FileNotFoundError:
                    with self.lock:
                        self.pending.pop(p, None)
                    continue
                if size != last_size:
                    with self.lock:
                        self.pending[p] = (size, now)
                    continue
                if now - since < STABLE_SECONDS or size == 0:
                    continue
                try:
                    with open(p, "rb"):
                        pass
                except PermissionError:  # recorder still has it locked
                    continue
                with self.lock:
                    self.pending.pop(p, None)
                self.pipeline.add_file(p)
