"""Pictures in folders like C:/Users/José: OpenCV's own imread/imwrite can't open those."""
import re
import shutil
from pathlib import Path

import numpy as np
import pytest

from owae import analyzer, heroes, images

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / "José 日本"
    d.mkdir()
    return d


def test_a_saved_picture_reads_back(folder):
    pic = np.full((12, 20, 3), 90, np.uint8)
    assert images.write(folder / "a.png", pic)
    assert (images.read(folder / "a.png") == pic).all()
    assert images.read(folder / "a.png", grey=True).shape == (12, 20)


def test_a_missing_empty_or_broken_picture_is_none(folder):
    (folder / "empty.png").write_bytes(b"")
    (folder / "broken.png").write_bytes(b"not a picture")
    for name in ("none.png", "empty.png", "broken.png"):
        assert images.read(folder / name) is None


def test_the_apps_own_pictures_load_from_such_a_folder(folder):
    shutil.copytree(ROOT / "assets", folder / "assets")
    assert analyzer.load_mask_template(folder / "assets/respawn_2026.png").size
    assert analyzer.load_setup_template(folder / "assets/setup_2026.png").size


def test_no_code_uses_opencvs_own_file_functions():
    used = [f"{p.name}: {m}" for p in (ROOT / "owae").rglob("*.py")
            for m in re.findall(r"cv2\.im(?:read|write)\(", p.read_text(encoding="utf-8"))]
    assert used == []
