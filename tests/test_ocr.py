import cv2
import pytest

from owae import ocr
from owae.config import ROOT

F = ROOT / "tests" / "fixtures"
needs_ocr = pytest.mark.skipif(not ocr.available(), reason="Windows OCR not available")
ORANGE, BLUE, YELLOW, WHITE = (79, 140, 214), (185, 140, 31), (67, 176, 205), (240, 240, 240)


def test_parse_chat_keeps_only_orange_global_chat():
    out = ocr.parse_chat([("• [BantalEmpuk]: you love shooting a bird huh", ORANGE),
                          ("SepiaOtter (Venture) to Never (Moira): Hello!", BLUE),     # team ping
                          ("o [Leo] joined the game.", YELLOW),                         # system line
                          ("[DRACULAINE (ANA)] Getting drowsy?", (60, 60, 230)),        # voice-line subtitle
                          ("[Nobody]: white text", WHITE), ("garbage", ORANGE)], 200.0)
    assert out == [{"t": 200.0, "name": "BantalEmpuk", "text": "you love shooting a bird huh", "team": False}]


def test_parse_chat_survives_ocr_slips_in_the_brackets():
    out = ocr.parse_chat([("• [BantalEmpukl: alright", ORANGE), ("(laggerw]: yes", ORANGE),
                          ("• [BantalEmpukJ: catch this B-2", ORANGE)], 5.0)
    assert [(c["name"], c["text"]) for c in out] == [("BantalEmpuk", "alright"), ("laggerw", "yes"),
                                                     ("BantalEmpuk", "catch this B-2")]


def test_parse_chat_drops_own_lines():
    out = ocr.parse_chat([("[laggerw]: yes", ORANGE), ("[Manza]: gg", ORANGE)], 5.0, own_name="LAGGERW")
    assert [(c["name"], c["text"]) for c in out] == [("Manza", "gg")]


def test_dedupe_chat():
    a = {"t": 10.0, "name": "X", "text": "gg", "team": False}
    assert ocr.dedupe_chat([a, {**a, "t": 15.0}, {**a, "t": 50.0}]) == [a, {**a, "t": 50.0}]


def _box(name):
    from owae.analyzer import CHAT_AREA
    y0, y1, x0, x1 = CHAT_AREA
    return cv2.imread(str(F / name))[y0:y1, x0:x1]


@needs_ocr
def test_reads_global_chat_from_frame():
    chat = ocr.parse_chat(ocr.read_lines_with_colour(_box("chat_global_2026.jpg")), 225.0, own_name="laggerw")
    assert [c["name"] for c in chat] == ["BantalEmpuk"] and "shooting a bird" in chat[0]["text"]


@needs_ocr
def test_team_pings_and_system_lines_are_not_chat():
    assert ocr.parse_chat(ocr.read_lines_with_colour(_box("chat_team_2026.jpg")), 39.0) == []
    assert ocr.parse_chat(ocr.read_lines_with_colour(_box("chat_system_2026.jpg")), 81.0) == []


def test_match_map():
    assert ocr.match_map("ESCORT | WATCHPOINT: GIBRALTAR  TIME 7:20") == "Watchpoint: Gibraltar"
    assert ocr.match_map("ESCORT IWATCHPOINT: GIBRALTAR") == "Watchpoint: Gibraltar"
    assert ocr.match_map("HYBRID | KINGS ROW") == "King's Row"
    assert ocr.match_map("SCOREBOARD") is None


@needs_ocr
def test_reads_map_from_death_screen():
    y0, y1, x0, x1 = ocr.MAP_AREA
    img = cv2.imread(str(F / "feed2026_death.jpg"))[y0:y1, x0:x1]
    assert ocr.match_map(" ".join(ocr.read_lines(img, scale=2))) == "Watchpoint: Gibraltar"


def test_unavailable_reads_nothing(monkeypatch):
    monkeypatch.setattr(ocr, "available", lambda: False)
    assert ocr.read_lines(cv2.imread(str(F / "feed2026_99.jpg"))) == []


def test_dedupe_is_fuzzy():
    a = {"t": 41.0, "name": "SAMMARIABAE", "text": "(indecisive meows) hi there", "team": False}
    noisy = [a, {**a, "t": 43.0, "name": "SAMMARIAEAE", "text": "(in ecisiVe meows) hi there"},
             {**a, "t": 49.0, "text": "indecisivehneows) hi there"}, {**a, "t": 80.0}]
    assert [c["t"] for c in ocr.dedupe_chat(noisy)] == [41.0, 80.0]
