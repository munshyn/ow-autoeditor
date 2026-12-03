from PIL import Image

from owae.thumbs import ThumbSpec, compose, save_jpeg


def _art(tmp_path):
    p = tmp_path / "Ashe.png"
    im = Image.new("RGBA", (300, 600), (0, 0, 0, 0))
    im.paste((240, 240, 240, 255), (60, 40, 240, 600))
    im.save(p)
    return str(p)


def test_every_layout_is_1280x720(tmp_path):
    for lay in ("chat", "headline_stat", "chat_stat", "headline"):
        im = compose(ThumbSpec(layout=lay, art=_art(tmp_path), chat_name="Kenzo", chat_text="gg artemis",
                               headline="LOCKED IN", stat_value="19", stat_label="final blows"), tmp_path / "c")
        assert im.size == (1280, 720) and im.mode == "RGB"


def test_chat_bar_is_dark_at_the_bottom(tmp_path):
    im = compose(ThumbSpec(layout="chat", palette="gold", chat_name="Kenzo", chat_text="gg"), tmp_path / "c")
    r, g, b = im.getpixel((480, 640))
    assert r + g + b < 200
    assert sum(im.getpixel((1180, 640))) > 300            # the bar hugs short text: background beyond it


def test_headline_is_yellow_orange(tmp_path):
    im = compose(ThumbSpec(layout="headline", palette="blue", headline="TOO EASY"), tmp_path / "c")
    px = [im.getpixel((x, y)) for x in range(60, 700, 8) for y in range(60, 200, 8)]
    assert any(r > 220 and 120 < g < 245 and b < 90 for r, g, b in px)


def test_long_text_stays_on_canvas(tmp_path):
    spec = ThumbSpec(layout="chat_stat", chat_name="AVERYLONGBATTLETAG", chat_text="w" * 300,
                     headline="UNSTOPPABLE MONSTER MODE", stat_value="1234567", stat_label="final blows")
    assert compose(spec, tmp_path / "c").size == (1280, 720)
    im = compose(ThumbSpec(layout="headline", headline="UNSTOPPABLE MONSTER MODE ACTIVATED"), tmp_path / "c")
    assert im.size == (1280, 720)


def test_frame_background_without_art(tmp_path):
    f = tmp_path / "f.jpg"
    Image.new("RGB", (1920, 1080), (10, 200, 10)).save(f)
    im = compose(ThumbSpec(layout="headline", headline="CLEAN", frame=str(f)), tmp_path / "c")
    r, g, b = im.getpixel((1200, 700))
    assert g > r


def test_map_stays_behind_hero_art(tmp_path):
    f = tmp_path / "f.jpg"
    Image.new("RGB", (1920, 1080), (10, 200, 10)).save(f)
    im = compose(ThumbSpec(layout="headline", palette="purple", art=_art(tmp_path), frame=str(f)), tmp_path / "c")
    r, g, b = im.getpixel((60, 400))          # left of the hero, below the headline: the map, not the burst
    assert g > 160 and g > r + 100 and g > b + 100   # lightly tinted, still clearly the frame's green


def test_jpeg_under_2mb(tmp_path):
    im = compose(ThumbSpec(layout="chat", art=_art(tmp_path), chat_text="hi"), tmp_path / "c")
    assert save_jpeg(im, tmp_path / "t.jpg").stat().st_size < 2_000_000


def test_spec_round_trip_and_bad_values():
    s = ThumbSpec.from_dict({"layout": "nope", "palette": "pink", "headline": "X", "junk": 1})
    assert s.layout == "chat" and s.palette == "purple" and s.headline == "X"
    assert ThumbSpec.from_dict(s.to_dict()) == s


# --- suggestions -------------------------------------------------------------------
from owae.thumbs import best_chat, mask, suggest_thumbs  # noqa: E402

CHAT = [{"t": 10, "name": "ATHENA", "text": "Minor perk unlocked.", "team": True},
        {"t": 20, "name": "DRACULAINE", "text": "Getting drowsy?", "team": False},
        {"t": 30, "name": "SAMMARIABAE", "text": "(happy meows)", "team": True}]


def test_mask():
    assert mask("what the fuck dude") == "what the **** dude" and mask("classic") == "classic"


def test_best_chat_prefers_enemy():
    assert best_chat(CHAT)["name"] == "DRACULAINE" and best_chat([]) is None


def test_four_suggestions_in_order():
    s = suggest_thumbs({"kills": 19, "deaths": 3, "chat": CHAT}, ["a.png", "b.png"], None, [], seed=1)
    assert [x.layout for x in s] == ["chat", "headline_stat", "chat_stat", "headline"]
    assert s[0].chat_text == "Getting drowsy?" and not s[0].chat_team and s[0].chat_name == "DRACULAINE"
    assert s[1].stat_value == "19" and s[1].stat_label == "FINAL BLOWS" and s[2].stat_value == "19-3"
    assert len({x.palette for x in s}) == 4 and {x.art for x in s} == {"a.png", "b.png"}


def test_nothing_known_still_gives_four():
    s = suggest_thumbs({"kills": 0, "deaths": 0, "chat": []}, [], "f.jpg", [], seed=0)
    assert len(s) == 4 and all(x.frame == "f.jpg" and x.art is None for x in s)
    assert all(x.layout in ("headline_stat", "headline") for x in s) and len({(x.layout, x.headline) for x in s}) == 4
    assert s[1].stat_value == "FULL"


def test_best_chat_prefers_short_complete_lines():
    chat = [{"t": 1, "name": "ZA", "text": "Stretch. Hydrate. Dominate. Specifically, in that c", "team": False},
            {"t": 2, "name": "MANZA", "text": "You picked the wrong fight.", "team": False},
            {"t": 3, "name": "LEO", "text": "My baby's under attack!", "team": True}]
    assert best_chat(chat)["text"] == "You picked the wrong fight."


def test_language_tag_removed_from_suggested_line():
    chat = [{"t": 1, "name": "DRACULAINE", "text": "(Arabic); Unleash your inner strength!", "team": False}]
    s = suggest_thumbs({"kills": 1, "deaths": 0, "chat": chat}, [], None, [], seed=0)
    assert s[0].chat_text == "Unleash your inner strength!"


def test_map_background_can_be_turned_off(tmp_path):
    f = tmp_path / "f.jpg"
    Image.new("RGB", (1920, 1080), (10, 200, 10)).save(f)
    im = compose(ThumbSpec(layout="headline", palette="purple", art=_art(tmp_path), frame=str(f), map_bg=False),
                 tmp_path / "c")
    r, g, b = im.getpixel((60, 400))
    assert b > g and r > g                    # the purple burst, not the green map
    assert ThumbSpec.from_dict({"map_bg": False}).map_bg is False
    assert ThumbSpec.from_dict({}).map_bg is True        # saved before the option existed: map on


def test_chat_text_is_coloured_not_a_diamond(tmp_path):
    def colours(team):
        im = compose(ThumbSpec(layout="chat", chat_name="mercy", chat_text="you love shooting a bird huh",
                               chat_team=team), tmp_path / "c")
        return [im.getpixel((x, y)) for x in range(70, 600, 3) for y in range(600, 640, 2)]
    assert any(r > 200 and 100 < g < 180 and b < 80 for r, g, b in colours(False))      # orange text
    assert any(b > 200 and r < 100 for r, g, b in colours(True))                         # blue text
    assert not any(r > 240 and g > 240 and b > 240 for r, g, b in colours(False))       # no white text
