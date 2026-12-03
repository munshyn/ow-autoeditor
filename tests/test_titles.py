from owae.highlights import Highlight
from owae.titles import fallback, hashtag


def titles(kind, kills, hero, seed):
    return fallback([Highlight(10, 15, kills, kind, 1, f"{kills} KILLS IN 4s")], hero=hero, seed=seed)["titles"]


def test_short_titles_with_hero_hashtags():
    for seed in range(20):
        for t in titles("multikill", 3, "Soldier: 76", seed):
            assert t.endswith(" #overwatch2 #overwatch #soldier76") and len(t) <= 100
            assert "{" not in t


def test_no_hero_or_2k_when_unknown():
    for seed in range(20):
        for t in titles("multikill", 2, "", seed):
            assert "2k" not in t and "None" not in t and not t.startswith(" ")
            assert t.endswith("#overwatch2 #overwatch")


def test_hashtag():
    assert hashtag("D.Va") == "dva" and hashtag("Soldier: 76") == "soldier76"


def test_long_meta_skips_unknown_placeholders():
    from owae.titles import long_meta
    info = {"hero": None, "kills": 12, "deaths": 3, "matches": 1, "date": "26 Nov 2026", "map": None,
            "chapters": [(0.0, "Start"), (95.0, "3 KILLS"), (300.0, "GRAPPLE KILL")]}
    meta = long_meta(info, {}, seed=1)
    assert meta["titles"] and all("{" not in t for t in meta["titles"])
    assert all("none" not in t.lower() for t in meta["titles"])
    assert "0:00 Start\n1:35 3 KILLS\n5:00 GRAPPLE KILL" in meta["description"]


def test_long_meta_uses_hero():
    from owae.titles import long_meta
    meta = long_meta({"hero": "Ashe", "kills": 19, "deaths": 3, "matches": 1, "date": "25 Nov 2026",
                      "map": None, "chapters": []}, {}, seed=2)
    assert any("Ashe" in t for t in meta["titles"]) and "#ashe" in meta["description"]


def test_long_titles_use_map():
    from owae.titles import long_meta
    m = long_meta({"hero": "Widowmaker", "kills": 19, "deaths": 3, "matches": 1, "date": "25 Nov 2026",
                   "map": "Watchpoint: Gibraltar", "chapters": []},
                  {"long_titles": ["{kills} kills on {hero} | {map} | Overwatch 2"]}, seed=1)
    assert m["titles"][0] == "19 kills on Widowmaker | Watchpoint: Gibraltar | Overwatch 2"
