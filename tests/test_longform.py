from owae.longform import MatchInfo, chapters, fmt_ts, plan_long_videos, recorded_at, to_cut_time

T0 = recorded_at("x/Overwatch 2 2026.11.25 - 00.16.00.02.mp4")


def m(sid, hhmmss, dur, cut):
    return MatchInfo(sid, f"Overwatch 2 2026.11.25 - {hhmmss}.01.mp4", dur, cut)


def test_recorded_at():
    assert recorded_at("Overwatch 2 2026.11.25 - 00.27.39.03.mp4") - T0 == 11 * 60 + 39
    assert recorded_at("clip.mp4") is None


def test_one_per_match():
    assert plan_long_videos([m(1, "00.03.22", 500, 460), m(2, "00.16.00", 684, 618)], now=T0 + 9999) == [[1], [2]]


def test_short_match_joins_next_in_same_session():
    # 2.8 min match ends 00.30.28; next starts 00.35.01 (4.5 min later)
    assert plan_long_videos([m(3, "00.27.39", 169, 132), m(4, "00.35.01", 595, 564)], now=T0 + 9999) == [[3, 4]]


def test_short_match_far_from_next_stays_alone():
    assert plan_long_videos([m(3, "00.27.39", 169, 132), m(4, "01.08.12", 503, 438)], now=T0 + 9999) == [[3], [4]]


def test_short_last_match_waits_for_a_partner():
    assert plan_long_videos([m(3, "00.27.39", 169, 132)], now=recorded_at("Overwatch 2 2026.11.25 - 00.35.00.01.mp4")) == []
    assert plan_long_videos([m(3, "00.27.39", 169, 132)], now=T0 + 3600) == [[3]]


def test_unknown_time_never_joins_or_waits():
    a = MatchInfo(1, "a.mp4", 169, 100)
    assert plan_long_videos([a, m(4, "00.35.01", 595, 564)], now=T0) == [[4], [1]]   # unknown times go last


def test_to_cut_time_and_chapters():
    parts = [[1, 10.0, 20.0], [1, 30.0, 60.0], [2, 0.0, 40.0]]
    assert to_cut_time(1, 15.0, parts) == 5.0 and to_cut_time(1, 25.0, parts) is None
    assert to_cut_time(2, 5.0, parts) == 45.0
    ch = chapters(parts, [(1, 12.0, "2 KILLS"), (1, 35.0, "GRAPPLE KILL"), (1, 38.0, "x"), (2, 30.0, "3 KILLS")])
    assert ch == [(0.0, "Start"), (15.0, "GRAPPLE KILL"), (70.0, "3 KILLS")]
    assert chapters(parts, [(1, 35.0, "a")]) == []


def test_fmt_ts():
    assert [fmt_ts(0), fmt_ts(754), fmt_ts(3725)] == ["0:00", "12:34", "1:02:05"]


def test_short_match_waits_for_a_partner_still_being_analysed():
    # A (short) ends 00.30.28; B (started 00.35.01) isn't analysed yet
    b_start = recorded_at("Overwatch 2 2026.11.25 - 00.35.01.04.mp4")
    assert plan_long_videos([m(3, "00.27.39", 169, 132)], now=T0 + 9999, pending=[b_start]) == []
    far = recorded_at("Overwatch 2 2026.11.25 - 02.00.00.04.mp4")
    assert plan_long_videos([m(3, "00.27.39", 169, 132)], now=T0 + 9999, pending=[far]) == [[3]]


# --- Phase 3: order, start trim, intro, chapters ------------------------------
from owae.highlights import Highlight  # noqa: E402
from owae.longform import intro_len, match_order, match_parts, pick_intro  # noqa: E402


def src(sid, stamp, kills):
    return {"id": sid, "path": f"C:/v/Overwatch 2 {stamp}.mp4", "events": {"kills": [float(k) for k in range(kills)]}}


def hl(start, end, kills):
    return Highlight(start=float(start), end=float(end), kills=kills, kind="multikill", score=float(kills), label=f"{kills} kills")


def test_match_order_most_kills_then_earliest():
    rows = [src(1, "2026.11.25 - 00.46.00.01", kills=5), src(2, "2026.11.25 - 00.16.00.01", kills=9),
            src(3, "2026.11.25 - 00.10.00.01", kills=5)]
    assert match_order(rows) == [2, 3, 1]


def test_match_parts_start_after_setup():
    ev = {"duration": 600, "hud": [[5.0, 590.0]], "kills": [100.0], "deaths": [], "grapples": [], "setup_end": 42.5}
    parts = match_parts(7, ev, {})
    assert parts[0][1] == 42.5 and all(a >= 42.5 for _, a, _ in parts)
    assert match_parts(7, {**ev, "setup_end": None}, {})[0][1] < 42.5        # no box: Phase 2 rule


def test_pick_intro_most_kills_inside_kept_parts():
    hls = [(1, hl(100, 112, 3)), (2, hl(50, 60, 4)), (2, hl(300, 305, 2))]
    kills = {1: [101.0, 104.0, 110.0], 2: [51.0, 53.0, 55.0, 58.0, 301.0, 303.0]}
    parts = [[2, 0.0, 400.0], [1, 0.0, 200.0]]
    assert pick_intro(hls, kills, parts) == {"source_id": 2, "start": 47.0, "end": 61.0}


def test_pick_intro_tie_goes_to_shortest_gap():
    hls = [(1, hl(100, 115, 2)), (1, hl(200, 206, 2))]
    assert pick_intro(hls, {1: [101.0, 112.0, 201.0, 204.0]}, [[1, 0.0, 300.0]]) == {"source_id": 1, "start": 197.0, "end": 207.0}


def test_pick_intro_capped_at_25s_and_needs_two_kills():
    hls = [(1, hl(10, 40, 3))]
    assert pick_intro(hls, {1: [11.0, 20.0, 35.0, 37.0]}, [[1, 0.0, 60.0]]) == {"source_id": 1, "start": 15.0, "end": 40.0}
    assert pick_intro([(1, hl(10, 20, 1))], {1: [12.0]}, [[1, 0.0, 60.0]]) is None
    assert intro_len(None) == 0.0 and intro_len({"source_id": 1, "start": 26.0, "end": 36.0}) == 10.0


def test_pick_intro_ignores_kills_cut_away():
    hls = [(1, hl(50, 60, 4)), (1, hl(300, 305, 2))]
    kills = {1: [51.0, 53.0, 55.0, 58.0, 301.0, 303.0]}
    assert pick_intro(hls, kills, [[1, 200.0, 400.0]]) == {"source_id": 1, "start": 296.0, "end": 306.0}
    assert pick_intro(hls, kills, [[1, 100.0, 200.0]]) is None


def test_chapters_and_cut_time_shift_by_intro():
    parts = [[1, 0.0, 300.0]]
    ch = chapters(parts, [(1, 100.0, "3 kills"), (1, 200.0, "2 kills")], offset=8.0)
    assert ch == [(0.0, "Start"), (108.0, "3 kills"), (208.0, "2 kills")]
    assert to_cut_time(1, 50.0, parts, offset=8.0) == 58.0


def test_pick_intro_at_least_10s_from_the_start_of_the_recording():
    """A quick double kill still gets 10 s: more lead-in first, then more after, never before 0:00."""
    assert pick_intro([(1, hl(1, 6, 2))], {1: [2.0, 4.0]}, [[1, 0.0, 60.0]]) == {"source_id": 1, "start": 0.0, "end": 10.0}