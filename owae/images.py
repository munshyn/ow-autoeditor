"""Open and save pictures in any folder. cv2.imread and cv2.imwrite fail on Windows paths with
letters outside the system's own alphabet (C:/Users/José/...), so the bytes go through Python."""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def read(path: str | Path, grey: bool = False) -> np.ndarray | None:
    """The picture, or None if it's missing or can't be read."""
    try:
        data = np.fromfile(str(path), np.uint8)
    except OSError:
        return None
    return cv2.imdecode(data, cv2.IMREAD_GRAYSCALE if grey else cv2.IMREAD_COLOR) if data.size else None


def write(path: str | Path, img: np.ndarray) -> bool:
    """Save in the format of the path's extension. Raises OSError if the folder can't be written to."""
    ok, data = cv2.imencode(Path(path).suffix, img)
    if ok:
        Path(path).write_bytes(data.tobytes())
    return bool(ok)
