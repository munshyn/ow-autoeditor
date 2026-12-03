"""Serves video files gently: in small pieces, at a capped speed.

A plain file response lets the app window pull a whole recording off the disk as fast as the disk
allows (about 200 MB/s on the hard drive the recordings live on). That starves everything else on
the drive, including NVIDIA's recorder and the app's own requests. Here every request gets at
most PART bytes, sent no faster than RATE. The player asks for the next piece when it needs it, so
playback and seeking still feel instant.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import anyio
from fastapi import HTTPException, Request
from fastapi.responses import Response, StreamingResponse

PART = 8 * 1024 * 1024     # bytes per response
RATE = 40 * 1024 * 1024    # bytes per second, about 7x what a 50 Mbps recording needs to play
STEP = 256 * 1024          # read size


def _parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    if not header or not header.startswith("bytes="):
        return None
    first = header[6:].split(",")[0].strip()
    a, _, b = first.partition("-")
    try:
        if a:
            start, end = int(a), (int(b) if b else size - 1)
        else:                      # "bytes=-500": the last 500 bytes
            start, end = max(0, size - int(b)), size - 1
    except ValueError:
        return None
    return start, min(end, size - 1)


def video_response(path: str | Path, request: Request, cache: str = "no-store") -> Response:
    path = Path(path)
    if not path.exists():
        raise HTTPException(404, "file missing")
    size = path.stat().st_size
    rng = _parse_range(request.headers.get("range"), size)
    if rng is None:
        start, end, status = 0, size - 1, 200        # no range asked: whole file, still paced
    else:
        start, end = rng
        if start >= size or start > end:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        end = min(end, start + PART - 1)             # a shorter piece than asked is allowed
        status = 206

    async def body():
        loop = asyncio.get_running_loop()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            t0, sent = loop.time(), 0
            while left > 0:
                data = await anyio.to_thread.run_sync(f.read, min(STEP, left))
                if not data:
                    break
                left -= len(data)
                sent += len(data)
                yield data
                ahead = sent / RATE - (loop.time() - t0)
                if ahead > 0:
                    await asyncio.sleep(ahead)

    headers = {"Accept-Ranges": "bytes", "Content-Length": str(end - start + 1), "Cache-Control": cache}
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(body(), status_code=status, media_type="video/mp4", headers=headers)
