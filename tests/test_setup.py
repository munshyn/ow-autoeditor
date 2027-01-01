"""First-time setup: finding the player's name in their recordings, and what Start needs first."""
import base64
import shutil
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from owae import ocr
from owae.analyzer import LAYOUT_2026, analyze, feed_hits
from owae.config import ROOT
from owae.namefinder import find_name, name_picture, same_name, tidy_crop
from owae.web.app import create_app

F = ROOT / "tests" / "fixtures"
HAND = cv2.imread(str(F / "name_2026.png"), cv2.IMREAD_GRAYSCALE)
needs_ocr = pytest.mark.skipif(not ocr.available(), reason="Windows OCR isn't installed")


def _frame(name):
    return cv2.imread(str(F / name))


def _recording(path, seconds=12):
    """A recording where kill-feed entries show from the 3rd second on."""
    path.parent.mkdir(parents=True, exist_ok=True)
    w = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), 5, (1920, 1080))
    for i in range(seconds * 5):
        w.write(_frame("feed2026_99.jpg") if i >= 15 else np.full((1080, 1920, 3), 40, np.uint8))
    w.release()
    return path


def _same_hits_as_hand_made(tpl):
    for f in ("feed2026_99.jpg", "feed2026_200.jpg", "feed2026_death.jpg"):
        a, b = (feed_hits(_frame(f), t, LAYOUT_2026, 0.70) for t in (tpl, HAND))
        assert (len(a[0]), len(a[1])) == (len(b[0]), len(b[1])), f


def test_same_name_forgives_ocr_but_not_other_players():
    assert same_name("LAGGERW", "laggerw") == 1.0
    assert same_name("L0KI", "Loki") == 1.0                 # O read as zero
    assert same_name("LACGERW", "Laggerw") > 0
    assert same_name("LAGGERW.", "Laggerw#2231") == 1.0     # a BattleTag number is ignored
    assert same_name("ANNA", "Hana") == 0                   # short names must match exactly
    assert same_name("SOMEONE", "Laggerw") == 0


@needs_ocr
def test_finds_the_typed_name_and_cuts_a_working_picture(tmp_path):
    seen = []
    found = find_name([_recording(tmp_path / "a.mp4")], "Laggerw", progress=lambda i, n: seen.append((i, n)))
    assert found is not None and found.preview.shape[1] > found.template.shape[1]
    _same_hits_as_hand_made(found.template)
    assert seen and seen[-1][1] == 1


@needs_ocr
def test_a_name_that_never_shows_is_not_found(tmp_path):
    assert find_name([_recording(tmp_path / "a.mp4")], "Nobodyhere") is None


def test_unreadable_files_are_skipped(tmp_path):
    (tmp_path / "broken.mp4").write_bytes(b"not a video")
    assert find_name([tmp_path / "broken.mp4"], "Laggerw") is None


def test_a_loose_hand_drawn_box_is_tightened():
    f = _frame("feed2026_99.jpg")
    (x, y), *_ = feed_hits(f, HAND, LAYOUT_2026, 0.70)[0]
    h, w = HAND.shape
    _same_hits_as_hand_made(tidy_crop(f[y - 5:y + h + 5, x - 6:x + w + 6]))


def test_new_feed_only_is_enough_to_analyse(tmp_path):
    a = analyze(_recording(tmp_path / "a.mp4", 7), None, ROOT / "assets" / "grapple_ready.png", samples_per_second=5,
                name_tpl_2026_path=F / "name_2026.png")
    assert len(a.kills) == 2 and a.feed == "2026"


def test_analysing_without_a_name_says_what_to_do(tmp_path):
    with pytest.raises(FileNotFoundError, match="Settings"):
        analyze(_recording(tmp_path / "a.mp4", 1), None, ROOT / "assets" / "grapple_ready.png")


def test_no_name_ships_with_the_app():
    assert not list((ROOT / "assets").glob("name_template*"))


# --- the setup screen's API ------------------------------------------------------
@pytest.fixture
def fresh(pipe):
    """A new user: no recordings folder, no name."""
    shutil.rmtree(pipe.data / "name")
    pipe.cfg["watch_folders"] = []
    return pipe


@pytest.fixture
def client(fresh):
    return TestClient(create_app(fresh), base_url="http://127.0.0.1:8765")


def _wait(client):
    for _ in range(300):
        s = client.get("/api/setup").json()
        if s["search"]["state"] != "looking":
            return s
        time.sleep(0.1)
    raise AssertionError("still looking")


def test_start_says_what_is_missing(client, fresh):
    assert client.get("/api/status").json()["setup"] == {"folder": False, "name": False}
    r = client.post("/api/processing/start")
    assert r.status_code == 409 and "recordings folder" in r.json()["detail"]
    client.put("/api/settings", json={"watch_folders": [str(fresh.tmp / "clips")]})
    r = client.post("/api/processing/start")
    assert r.status_code == 409 and "name" in r.json()["detail"]
    assert not fresh.running.is_set()


def test_start_says_when_the_folder_is_gone(client, fresh):
    fresh.cfg["watch_folders"] = [str(fresh.tmp / "unplugged")]
    r = client.post("/api/processing/start")
    assert r.status_code == 409 and "unplugged" in r.json()["detail"]


@needs_ocr
def test_type_name_confirm_then_start(client, fresh):
    _recording(fresh.tmp / "clips" / "a.mp4")
    client.put("/api/settings", json={"watch_folders": [str(fresh.tmp / "clips")]})
    assert client.get("/api/setup").json()["folders"][0]["recordings"] == 1
    assert client.post("/api/setup/name/find", json={"name": " Laggerw#2231 "}).status_code == 200
    s = _wait(client)
    assert s["search"]["state"] == "found" and s["name"]["set"] is False     # nothing is saved before "Yes"
    assert client.get("/media/name/found").headers["content-type"] == "image/png"
    assert client.post("/api/setup/name/confirm").status_code == 200
    s = client.get("/api/setup").json()
    assert s["name"]["set"] and s["name"]["player"] == "Laggerw"
    _same_hits_as_hand_made(cv2.imread(str(name_picture(fresh.cfg, "2026")), cv2.IMREAD_GRAYSCALE))
    assert client.post("/api/processing/start").status_code == 200
    fresh.stop_processing()


@needs_ocr
def test_not_found_keeps_the_typed_name_for_next_time(client, fresh):
    client.put("/api/settings", json={"watch_folders": [str(fresh.tmp / "clips")]})
    r = client.post("/api/setup/name/find", json={"name": "Laggerw"})
    assert r.status_code == 409 and "no recordings" in r.json()["detail"].lower()
    _recording(fresh.tmp / "clips" / "a.mp4", 2)                  # nothing in the kill feed yet
    client.post("/api/setup/name/find", json={"name": "Laggerw"})
    s = _wait(client)
    assert s["search"]["state"] == "not_found" and s["name"] == {"set": False, "player": "Laggerw", "v": 0}
    assert client.post("/api/setup/name/confirm").status_code == 409


def test_names_the_reader_cannot_read_ask_for_a_screenshot(client, fresh):
    client.put("/api/settings", json={"watch_folders": [str(fresh.tmp / "clips")]})
    r = client.post("/api/setup/name/find", json={"name": "위도우"})
    assert r.status_code == 400 and "screenshot" in r.json()["detail"]
    assert client.post("/api/setup/name/find", json={"name": "  "}).status_code == 400


def _data_url(img):
    return "data:image/png;base64," + base64.b64encode(cv2.imencode(".png", img)[1].tobytes()).decode()


def test_name_from_a_screenshot(client, fresh):
    f = _frame("feed2026_99.jpg")
    (x, y), *_ = feed_hits(f, HAND, LAYOUT_2026, 0.70)[0]
    h, w = HAND.shape
    r = client.post("/api/setup/name/picture", json={"name": "위도우", "image": _data_url(f[y - 4:y + h + 4, x - 4:x + w + 4])})
    assert r.status_code == 200 and client.get("/api/status").json()["setup"]["name"] is True
    _same_hits_as_hand_made(cv2.imread(str(name_picture(fresh.cfg, "2026")), cv2.IMREAD_GRAYSCALE))


def test_bad_pictures_are_refused(client, fresh):
    for image in ("data:image/png;base64,AAAA", "nonsense", _data_url(np.zeros((4, 4, 3), np.uint8)),
                  _data_url(np.zeros((800, 900, 3), np.uint8)), _data_url(np.full((20, 90, 3), 60, np.uint8))):
        assert client.post("/api/setup/name/picture", json={"name": "Me", "image": image}).status_code == 400
    assert name_picture(fresh.cfg, "2026") is None


def test_a_name_picture_named_in_an_older_config_still_works(fresh):
    fresh.cfg["name_template_2026"] = str(F / "name_2026.png")
    assert name_picture(fresh.cfg, "2026") == F / "name_2026.png"


@pytest.mark.parametrize("dx,dy,dw", [(0, 0, 0), (5, 0, 0), (-5, 0, 0), (0, 2, 0), (4, 1, -8)])
def test_the_picture_has_the_whole_name_when_ocr_is_a_few_pixels_off(monkeypatch, dx, dy, dw):
    from owae import namefinder
    f = _frame("feed2026_99.jpg")
    (x, y), *_ = feed_hits(f, HAND, LAYOUT_2026, 0.70)[0]
    y0, _, x0, _ = LAYOUT_2026.box
    h, w = HAND.shape
    monkeypatch.setattr(namefinder.ocr, "read_words",
                        lambda img: [("LAGGERW", (x - x0 + 2 + dx, y - y0 + 2 + dy, w - 4 + dw, h - 4))])
    tpl = namefinder._look(f, "Laggerw").template
    assert abs(tpl.shape[1] - w) <= 3 and abs(tpl.shape[0] - h) <= 3
    wide = cv2.copyMakeBorder(tpl, 4, 4, 4, 4, cv2.BORDER_REPLICATE)
    assert cv2.matchTemplate(wide, HAND, cv2.TM_CCOEFF_NORMED).max() > 0.9
