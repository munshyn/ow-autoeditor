"""Entry point.

    python -m owae              open the desktop app (processing starts when you press Start)
    python -m owae --no-window  run without a window; the review page is at http://127.0.0.1:8765
    python -m owae scan         queue every unprocessed recording, process, then exit
    python -m owae process FILE analyse one recording now (for testing)
    python -m owae heroes       re-check which hero every processed recording was played on
    python -m owae restyle      re-render every Short waiting for review with the current layout
"""
from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

from .config import load_config
from .db import DB
from .pipeline import Pipeline


def main() -> None:
    ap = argparse.ArgumentParser(prog="owae", description="OW AutoEditor")
    ap.add_argument("command", nargs="?", default="serve", choices=["serve", "scan", "process", "restyle", "heroes"])
    ap.add_argument("file", nargs="?")
    ap.add_argument("--config")
    ap.add_argument("--no-window", action="store_true", help="no desktop window, just the local web page")
    ap.add_argument("--no-browser", action="store_true", help="with --no-window: don't open a browser tab")
    ap.add_argument("--port", type=int, help="serve on this port instead of the one in config.yaml")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.port:
        cfg["server"]["port"] = args.port
    _setup_logging(cfg.path(cfg.data_dir) / "app.log")
    db = DB(cfg.path(cfg.data_dir) / "owae.db")
    pipe = Pipeline(cfg, db)

    if args.command == "process":
        if not args.file:
            ap.error("process needs a FILE")
        p = Path(args.file)
        pipe.add_file(p)
        src = next(s for s in db.sources_with_status("queued", "failed", "no_highlight", "done", "analyzing")
                   if Path(s["path"]) == p)
        if src["status"] in ("no_highlight", "done"):
            db.update_source(src["id"], status="queued")
        pipe.process(src["id"])
        print(f"analysed: {db.get_source(src['id'])['status']}")
        return

    if args.command == "heroes":   # re-check the hero of every processed recording
        print(f"checked {pipe.detect_heroes(only_missing=False)} recording(s)")
        return

    if args.command == "restyle":
        from .highlights import Highlight
        from .renderer import extract_frame
        from .titles import suggest

        todo = pipe.review_shorts()
        if args.file == "unordered":   # `restyle unordered`: single-clip Shorts whose clips aren't in time order
            todo = [v for v in todo if len(v.get("sources") or [1]) == 1 and [h["start"] for h in v["highlights"]]
                    != sorted(h["start"] for h in v["highlights"])]
        for k, v in enumerate(todo, 1):
            segs = [Highlight(**h) for h in v["highlights"]]   # stored play order
            print(f"[{k}/{len(todo)}] Short #{v['id']} ({Path(v['source_path']).name})")
            pipe.rerender(v["id"], segs)
            extract_frame(v["path"], min(segs[0].length * 0.5, 4.0), v["thumb"], 540)
            if v["title"] == (v["title_options"] or [None])[0]:   # untouched by you: refresh suggestions
                meta = suggest(segs, [], cfg["titles"], seed=v["source_id"])
                db.update_video(v["id"], title=meta["titles"][0], title_options=meta["titles"],
                                description=meta["description"],
                                tags=list(dict.fromkeys([*meta["tags"], *cfg.youtube.default_tags])))
        print("done")
        return

    if args.command == "scan":
        pipe.requeue_pending()
        pipe.scan_folders()
        print(f"processing {pipe.jobs.qsize()} recording(s)...")
        while not pipe.jobs.empty():
            sid = pipe.jobs.get()
            try:
                pipe.process(sid)
            except Exception as e:
                logging.exception("failed")
                db.update_source(sid, status="failed", error=str(e)[:2000])
        print(db.source_counts())
        return

    url = f"http://{cfg.server.host}:{cfg.server.port}"
    if _port_busy(cfg.server.host, cfg.server.port):
        # already running (or another program has the port): just show a window onto it
        logging.info("app already running at %s", url)
        if args.no_window:
            print(f"OW AutoEditor is already running at {url}")
        elif not _focus_existing("OW AutoEditor"):
            # no window to bring forward (the first one runs with --no-window): show one onto it
            _window(url, on_close=lambda: None)
        return

    import uvicorn

    from .watcher import FolderWatcher
    from .web.app import create_app

    pipe.start()                 # idle until Start is pressed in the app
    watcher = FolderWatcher(pipe)
    watcher.start()              # only reacts to new files while processing is on
    server = uvicorn.Server(uvicorn.Config(create_app(pipe, watcher), host=cfg.server.host, port=cfg.server.port,
                                           log_level="warning", log_config=None))

    if args.no_window or args.no_browser:
        if not args.no_browser:
            threading.Timer(1.5, lambda: webbrowser.open(url)).start()
        print(f"\n  OW AutoEditor running at {url}  (Ctrl+C to stop)\n")
        server.run()
        return

    threading.Thread(target=server.run, daemon=True, name="server").start()
    for _ in range(100):         # wait up to 10 s for the server
        if server.started:
            break
        time.sleep(0.1)

    def on_close() -> None:
        pipe.stop_processing()   # also kills a running ffmpeg
        time.sleep(0.5)

    _window(url, on_close)
    os._exit(0)                  # don't wait for daemon threads / uploads


def _window(url: str, on_close) -> None:
    import webview

    class Api:   # called from the page as window.pywebview.api.<name>()
        def pick_folder(self, start: str = "") -> str | None:
            res = win.create_file_dialog(webview.FOLDER_DIALOG, directory=start or "")
            return res[0].replace("\\", "/") if res else None

    win = webview.create_window("OW AutoEditor", url, width=1440, height=920, min_size=(900, 600),
                                background_color="#121212", js_api=Api())
    win.events.closed += on_close
    webview.start()


def _focus_existing(title: str) -> bool:
    """Bring the app's open window to the front (restoring it if minimised) instead of opening a
    second one, which would be left dead when the first, which runs the server, is closed."""
    if sys.platform != "win32":
        return False
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW(None, title)   # exact title: a browser tab would be "OW AutoEditor - ..."
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)           # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    return True


def _port_busy(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def _setup_logging(logfile: Path) -> None:
    handlers: list[logging.Handler] = [logging.FileHandler(logfile, encoding="utf-8")]
    if sys.stderr is not None:   # the windowed .exe has no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S", handlers=handlers)
    # Windows reports a closed video player (it drops its stream) as an asyncio error; it's harmless
    logging.getLogger("asyncio").addFilter(
        lambda r: not (r.exc_info and isinstance(r.exc_info[1], ConnectionResetError)))


if __name__ == "__main__":
    main()
