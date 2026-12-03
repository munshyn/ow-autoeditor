import builtins

from PIL import Image

from owae.art import cutout, find_art, norm


def _png(p, rgba=True, size=(200, 400)):
    p.parent.mkdir(parents=True, exist_ok=True)
    im = Image.new("RGBA" if rgba else "RGB", size, (0, 0, 0, 0) if rgba else (40, 80, 160))
    if rgba:
        im.paste((220, 60, 60, 255), (50, 50, 150, 350))
    im.save(p)
    return p


def test_norm():
    assert [norm("Soldier: 76"), norm("D.Va"), norm("Lúcio")] == ["soldier76", "dva", "lucio"]


def test_find_art_by_file_and_folder(tmp_path):
    _png(tmp_path / "Widowmaker.png")
    _png(tmp_path / "widowmaker - Talon.png")
    _png(tmp_path / "D.Va" / "Nano Cola.png")
    _png(tmp_path / "Ashe.png")
    _png(tmp_path / "Soldier 76 - Daybreak.png")
    w = find_art("Widowmaker", tmp_path)
    assert sorted(a.skin for a in w) == ["", "Talon"]
    assert [a.skin for a in find_art("D.Va", tmp_path)] == ["Nano Cola"]
    assert [a.skin for a in find_art("Soldier: 76", tmp_path)] == ["Daybreak"]
    assert find_art("Mercy", tmp_path) == [] and find_art("Mercy", tmp_path / "missing") == []


def test_find_art_downloaded_names(tmp_path):
    """Names as they come from a download: underscores and dashes instead of ' - '."""
    _png(tmp_path / "widowmaker_mythic-witch-1.png")
    _png(tmp_path / "soldier-76_daybreak.png")
    _png(tmp_path / "wrecking-ball.png")
    _png(tmp_path / "widowmakers_fan_art.png")         # not "widowmaker" followed by a break
    assert [a.skin for a in find_art("Widowmaker", tmp_path)] == ["mythic witch 1"]
    assert [a.skin for a in find_art("Soldier: 76", tmp_path)] == ["daybreak"]
    assert [a.skin for a in find_art("Wrecking Ball", tmp_path)] == [""]
    assert find_art("Soldier: 76", tmp_path)[0].path.name == "soldier-76_daybreak.png"


def test_all_art_names_the_hero_of_downloaded_names(tmp_path):
    from owae.art import all_art

    _png(tmp_path / "widowmaker_mythic-witch-1.png")
    _png(tmp_path / "Ashe - Mystery.png")
    got = sorted((a.hero, a.skin) for a in all_art(tmp_path))
    assert got == [("Ashe", "Mystery"), ("Widowmaker", "mythic witch 1")]


def test_cutout_keeps_alpha_and_trims(tmp_path):
    _png(tmp_path / "Ashe.png")
    im = cutout(find_art("Ashe", tmp_path)[0], tmp_path / "cache")
    assert im.mode == "RGBA" and im.size == (100, 300)


def test_cutout_without_alpha_has_soft_edges(tmp_path, monkeypatch):
    real = builtins.__import__

    def no_rembg(name, *a, **k):
        if name == "rembg":
            raise ImportError("no rembg")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_rembg)
    _png(tmp_path / "Mei.png", rgba=False)
    im = cutout(find_art("Mei", tmp_path)[0], tmp_path / "cache")
    assert im.getpixel((0, 0))[3] == 0 and im.getpixel((im.width // 2, im.height // 2))[3] == 255


def test_palette_png_keeps_its_transparency(tmp_path):
    im = Image.new("RGBA", (200, 300), (0, 0, 0, 0))
    im.paste((220, 60, 60, 255), (60, 20, 140, 280))
    im.quantize(colors=8).save(tmp_path / "Ana.png")          # palette PNG with a transparent entry
    p = Image.open(tmp_path / "Ana.png")
    assert p.mode == "P"
    out = cutout(find_art("Ana", tmp_path)[0], tmp_path / "cache")
    assert out.size == (80, 260)


def _cut(size):
    """What the model gives back: the middle kept, the rest transparent."""
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    out.paste((200, 50, 50, 255), (size[0] // 4, size[1] // 4, size[0] * 3 // 4, size[1] * 3 // 4))
    return out


def test_cutout_removes_the_background_with_the_model(tmp_path, monkeypatch):
    import owae.art as art
    calls = []
    monkeypatch.setattr(art, "remove_background", lambda im: (calls.append(im.size), _cut(im.size))[1])
    _png(tmp_path / "Kiriko.png", rgba=False)
    im = cutout(find_art("Kiriko", tmp_path)[0], tmp_path / "cache")
    assert calls == [(200, 400)] and im.size == (100, 200)          # trimmed to what the model kept
    cutout(find_art("Kiriko", tmp_path)[0], tmp_path / "cache")
    assert len(calls) == 1                                            # cached


def test_cutout_tries_the_model_again_after_it_failed(tmp_path, monkeypatch):
    import owae.art as art

    def boom(im):
        raise RuntimeError("model download failed")
    monkeypatch.setattr(art, "remove_background", boom)
    _png(tmp_path / "Juno.png", rgba=False)
    soft = cutout(find_art("Juno", tmp_path)[0], tmp_path / "cache")
    assert soft.getpixel((0, 0))[3] == 0                              # soft edges meanwhile
    monkeypatch.setattr(art, "remove_background", lambda im: _cut(im.size))
    assert cutout(find_art("Juno", tmp_path)[0], tmp_path / "cache").size == (100, 200)
