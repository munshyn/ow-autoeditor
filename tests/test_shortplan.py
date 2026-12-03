from owae.highlights import Highlight
from owae.shortplan import Clip, plan_shorts


def clip(sid, name, hero, *lengths):
    hls = [Highlight(10 + 30 * i, 10 + 30 * i + L, 2, "multikill", 1.0, "x", sid) for i, L in enumerate(lengths)]
    return Clip(sid, f"Overwatch 2 {name}.mp4", hero, hls)


def test_three_short_clips_make_one_short():
    r = plan_shorts([clip(1, "a", "Widowmaker", 12), clip(2, "b", "Widowmaker", 12), clip(3, "c", "Widowmaker", 12)], [], min_s=30, max_s=60)
    assert len(r.shorts) == 1
    assert r.shorts[0].length == 36
    assert r.shorts[0].source_ids == [1, 2, 3]


def test_tops_up_from_later_pool_clip():
    pool = [clip(9, "0", "Widowmaker", 10), clip(5, "c", "Widowmaker", 10)]
    r = plan_shorts([clip(1, "a", "Widowmaker", 12), clip(2, "b", "Widowmaker", 12)], pool, min_s=30, max_s=60)
    assert len(r.shorts) == 1
    assert r.shorts[0].length == 34
    assert 5 in r.shorts[0].source_ids and 9 not in r.shorts[0].source_ids


def test_tops_up_from_earlier_when_no_later():
    r = plan_shorts([clip(1, "a", "Widowmaker", 12), clip(2, "b", "Widowmaker", 12)], [clip(9, "0", "Widowmaker", 10)], min_s=30, max_s=60)
    assert r.shorts[0].source_ids == [9, 1, 2]


def test_not_enough():
    r = plan_shorts([clip(1, "a", "Mercy", 14)], [], min_s=30, max_s=60)
    assert r.shorts == []
    assert r.not_enough == [("Mercy", 14.0)]


def test_heroes_never_mixed():
    r = plan_shorts([clip(1, "a", "Widowmaker", 20), clip(2, "b", "Ana", 20), clip(3, "c", "Widowmaker", 15)], [], min_s=30, max_s=60)
    assert len(r.shorts) == 1
    assert r.shorts[0].hero == "Widowmaker" and r.shorts[0].length == 35
    assert r.not_enough == [("Ana", 20.0)]


def test_splits_at_60():
    r = plan_shorts([clip(i, str(i), "Widowmaker", 20) for i in range(1, 6)], [], min_s=30, max_s=60)
    assert [s.length for s in r.shorts] == [60, 40]


def test_long_highlight_trimmed_to_last_60():
    c = Clip(1, "a.mp4", "Widowmaker", [Highlight(5, 80, 5, "multikill", 1, "x", 1)])
    r = plan_shorts([c], [], min_s=30, max_s=60)
    seg = r.shorts[0].parts[0][1]
    assert (seg.start, seg.end) == (20, 80)


def test_skips_no_highlight_and_unknown_hero():
    r = plan_shorts([Clip(1, "a.mp4", "Widowmaker", []), clip(2, "b", None, 40)], [], min_s=30, max_s=60)
    assert (1, "no highlight") in r.skipped
    assert (2, "hero not recognised") in r.skipped
    assert r.shorts == []


def test_pool_clip_used_once():
    # 40 + 15 -> two Shorts after a split at 60? no: 40, then 25+... build two under-30 groups:
    picked = [clip(1, "a", "Widowmaker", 25), clip(2, "b", "Widowmaker", 25, 25)]   # 25,25,25 -> 50 | 25
    pool = [clip(9, "z", "Widowmaker", 10)]
    r = plan_shorts(picked, pool, min_s=30, max_s=60)
    used = [sid for s in r.shorts for sid in s.source_ids]
    assert used.count(9) <= 1


def test_top_up_uses_clips_between_picked():
    pool = [clip(5, "b", "Widowmaker", 10)]                    # recorded between the two ticked clips
    r = plan_shorts([clip(1, "a", "Widowmaker", 12), clip(2, "c", "Widowmaker", 12)], pool, min_s=30, max_s=60)
    assert len(r.shorts) == 1 and 5 in r.shorts[0].source_ids


def test_clip_not_split_across_shorts():
    # 40 s clip, then a clip with 15 + 15: the second clip moves whole into the next Short
    r = plan_shorts([clip(1, "a", "Widowmaker", 40), clip(2, "b", "Widowmaker", 15, 15), clip(3, "c", "Widowmaker", 20)], [], min_s=30, max_s=60)
    owners = [s.source_ids for s in r.shorts]
    assert sum(2 in o for o in owners) == 1


def test_single_highlight_is_a_short_by_default():
    r = plan_shorts([clip(1, "a", "Widowmaker", 12)], [])
    assert len(r.shorts) == 1 and r.shorts[0].length == 12 and not r.not_enough


def test_splits_at_30_by_default():
    r = plan_shorts([clip(i, str(i), "Widowmaker", 12) for i in range(1, 5)], [])
    assert [s.length for s in r.shorts] == [24, 24]


def test_long_highlight_keeps_last_30_by_default():
    r = plan_shorts([clip(1, "a", "Widowmaker", 45)], [])
    assert r.shorts[0].length == 30
    assert r.shorts[0].parts[0][1].end == clip(1, "a", "Widowmaker", 45).highlights[0].end


def test_no_pool_top_up_when_no_minimum():
    r = plan_shorts([clip(1, "a", "Widowmaker", 12)], [clip(9, "b", "Widowmaker", 10)])
    assert r.shorts[0].source_ids == [1]
