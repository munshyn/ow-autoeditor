"""Build the desktop app: `.venv\\Scripts\\python build_exe.py`

Result: dist\\OW AutoEditor\\OW AutoEditor.exe. The .exe finds config.yaml, data\\, assets\\ and
secrets\\ by looking in the folders above it, so it uses this project folder as its home.
"""
import os
import re
import struct
from pathlib import Path

import cv2
import numpy as np
import PyInstaller.__main__

ROOT = Path(__file__).resolve().parent
ICON = ROOT / "assets" / "app.ico"


def make_icon() -> None:
    """The sidebar mark (orange square with a clipped corner) as a Windows .ico."""
    pngs = []
    for size in (256, 48, 32, 16):
        s = 1024
        img = np.zeros((s, s, 4), np.uint8)
        pad, r = 64, 192
        bg = (21, 20, 20, 255)   # BGRA of #141415
        cv2.rectangle(img, (pad + r, pad), (s - pad - r, s - pad), bg, -1)
        cv2.rectangle(img, (pad, pad + r), (s - pad, s - pad - r), bg, -1)
        for cx, cy in ((pad + r, pad + r), (s - pad - r, pad + r), (pad + r, s - pad - r), (s - pad - r, s - pad - r)):
            cv2.circle(img, (cx, cy), r, bg, -1, cv2.LINE_AA)
        a, b = 272, s - 272
        cut = int((b - a) * 0.38)
        pts = np.array([(a, a), (b, a), (b, b - cut), (b - cut, b), (a, b)], np.int32)
        cv2.fillPoly(img, [pts], (26, 158, 249, 255), cv2.LINE_AA)   # #f99e1a
        small = cv2.resize(img, (size, size), interpolation=cv2.INTER_AREA)
        pngs.append((size, cv2.imencode(".png", small)[1].tobytes()))
    header = struct.pack("<HHH", 0, 1, len(pngs))
    offset = 6 + 16 * len(pngs)
    entries, data = b"", b""
    for size, png in pngs:
        entries += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset + len(data))
        data += png
    ICON.write_bytes(header + entries + data)


def hide_build_folder(folder: Path, root: str) -> int:
    """Blank out the folder this was built in (it can hold a person's name) in every packed file;
    numba's cache files keep full paths. Same length, so the files still work. Returns files changed."""
    parts = re.split(r"[\\/]", root)
    blank = [parts[0]] + [re.sub(r"\w", "x", p) for p in parts[1:]]
    swaps = [(re.compile(re.escape(sep.join(parts).encode()), re.IGNORECASE), sep.join(blank).encode())
             for sep in ("\\\\", "\\", "/")]
    changed = 0
    for p in folder.rglob("*"):
        if not p.is_file():
            continue
        data = new = p.read_bytes()
        for pattern, to in swaps:
            new = pattern.sub(lambda _: to, new)
        if new != data:
            st = p.stat()
            p.write_bytes(new)
            os.utime(p, (st.st_atime, st.st_mtime))   # numba compares file times
            changed += 1
    return changed


if __name__ == "__main__":
    import sys

    # `--dist <folder>`: build somewhere else (a test build while the app is running)
    dist = Path(sys.argv[sys.argv.index("--dist") + 1]) if "--dist" in sys.argv else ROOT / "dist"
    make_icon()
    PyInstaller.__main__.run([
        str(ROOT / "run.py"),
        "--name", "OW AutoEditor",
        "--windowed",                     # no console window
        "--noconfirm",
        "--icon", str(ICON),
        "--distpath", str(dist),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        "--add-data", f"{ROOT / 'owae' / 'web' / 'index.html'};owae/web",
        "--collect-all", "imageio_ffmpeg",   # the ffmpeg.exe used for rendering
        "--collect-all", "webview",
        "--collect-data", "googleapiclient",
        "--collect-submodules", "uvicorn",
        "--collect-all", "winrt",            # Windows' built-in OCR (chat lines, map names)
        "--hidden-import", "clr",
        # background removal for hero art (imported only when a thumbnail needs it)
        "--collect-all", "rembg",
        "--collect-all", "onnxruntime",
        "--collect-all", "pymatting",
        "--collect-submodules", "numba",
        "--copy-metadata", "pymatting",
        "--copy-metadata", "rembg",
    ])
    print("build folder hidden in", hide_build_folder(dist / "OW AutoEditor", str(ROOT)), "files")
