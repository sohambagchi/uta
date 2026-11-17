"""The per-day rollup (cube.py): its rows, its upkeep, and the readers built on it."""

from collections import Counter, defaultdict
from datetime import date, timedelta

import pytest

from uta import collector, cube, db
from uta.timeutil import service_day_origin

from test_pipeline import MON, Feeder, at, conn, live_dir, loop_conn, trip_update_feed  # noqa: F401 (fixtures)

SAT = service_day_origin(date(2026, 9, 26))


def day_at(k, h, m=0, s=0):
    """Service day MON + k, h:m:s after its origin."""
    return service_day_origin(MON + timedelta(days=k)) + h * 3600 + m * 60 + s


def ride_week(conn):
    """Mon-Thu: T1 (route 1) on time at A and late at B -- on Monday 50 min late, so its B
    visit falls in the next hour; T3 (route 2) observed at A, its B prediction dropped
    early (recorded, not observed). Station A thus has 8 weekday delays, enough to be
    listed. Saturday: T4 at 25:00 and 25:10 (hours past 24). Every day merged, with polls
    over the ridden hours."""
    ingest = Feeder(conn)
    for k in range(4):
        b = day_at(k, 8, 10) + (3005 if k == 0 else 100 * k)      # T1's arrival at B
        t3_a = day_at(k, 8, 30) + 3 * k                             # T3's arrival at A
        t1 = [(1, day_at(k, 8), day_at(k, 8, 0, 30)), (3, day_at(k, 8, 12), day_at(k, 8, 12))]
        t3 = [(1, day_at(k, 8, 30), day_at(k, 8, 30)), (2, day_at(k, 8, 50), day_at(k, 8, 50))]
        feeds = [(day_at(k, 7, 58), {"T1": t1, "T3": t3}),
                 (day_at(k, 8, 0, 10), {"T1": t1, "T3": t3}),               # A seen 10 s after arrival
                 (day_at(k, 8, 29, 58), {"T3": [(1, t3_a, t3_a), t3[1]]}),
                 (day_at(k, 8, 30, 30), {"T3": [t3[1]]}),
                 (day_at(k, 8, 40), {}),                                    # T3's B dropped 10 min early
                 (b - 5, {})]
        for ts, trips in sorted(feeds, key=lambda f: f[0]):
            if ts > day_at(k, 8, 0, 10) and ts <= b - 5:                    # T1 heads for B, last seen 5 s out
                trips = {**trips, "T1": [(3, b, b)]}
            ingest(trip_update_feed(ts, trips))
        ingest.flush(day_at(k, 10))
        conn.executemany("INSERT INTO polls (ts, feed_ts) VALUES (?, ?)",
                         [(day_at(k, 7, 50) + 10 * i, day_at(k, 7, 50) + 10 * i - 4) for i in range(6 * 80)])
    ingest(trip_update_feed(SAT + 25 * 3600 - 5, {"T4": [(1, SAT + 25 * 3600, SAT + 25 * 3600),
                                                       (2, SAT + 25 * 3600 + 600, SAT + 25 * 3600 + 600)]}))
    ingest(trip_update_feed(SAT + 25 * 3600 + 600 + 55, {"T4": [(2, SAT + 25 * 3600 + 660, SAT + 25 * 3600 + 660)]}))
    ingest.flush(SAT + 26 * 3600)
    conn.executemany("INSERT INTO polls (ts, feed_ts) VALUES (?, ?)",
                     [(SAT + 24 * 3600 + 10 * i, SAT + 24 * 3600 + 10 * i - 4) for i in range(6 * 90)])
    conn.commit()


def python_cube(conn, day) -> dict:
    """The four rollups of one day, computed in Python from the merged visits."""
    mm = cube.mode_map(conn)
    rh = defaultdict(lambda: [0] * 7)
    md, rd, trips = Counter(), Counter(), defaultdict(int)
    for route, trip, arr, delay, dwell, lead in conn.execute(
            "SELECT route, trip, arr, delay, dwell, lead_s FROM visits WHERE day = ?", (day,)):
        h = arr // 3600 if arr is not None else cube.NO_HOUR
        obs = lead is not None and db.OBS_LEAD_MIN <= lead <= db.OBS_LEAD_MAX
        sample = obs and delay is not None and arr is not None
        r = rh[(h, route)]
        r[0] += 1
        r[1] += obs
        if sample:
            r[2] += 1
            r[3] += delay < -60
            r[4] += delay > 300
            if dwell is not None and dwell >= 0:
                r[5] += dwell
                r[6] += 1
            if route in mm:
                md[(h, mm[route], delay)] += 1
            if 0 <= h < 30:
                rd[(route, delay)] += 1
            trips[(route, trip)] |= (1 << h) if 0 <= h < cube.MAX_HOUR else 0
    return {
        "cube_route_hour": sorted((day, h, rt, *v) for (h, rt), v in rh.items()),
        "cube_mode_delay": sorted((day, *k, n) for k, n in md.items()),
        "cube_route_delay": sorted((day, *k, n) for k, n in rd.items()),
        "cube_trip": sorted((day, *k, m) for k, m in trips.items()),
    }


def stored_cube(conn, day) -> dict:
    return {t: sorted(tuple(r) for r in conn.execute(f"SELECT {cube.COLUMNS[t]} FROM {t} WHERE day = ?", (day,)))
            for t in cube.TABLES}


def history_days(conn):
    return [r[0] for r in conn.execute("SELECT day FROM day_stats ORDER BY day")]


# ---------------------------------------------------------------- writer

def test_cube_rows_match_a_python_scan(conn):
    ride_week(conn)
    days = history_days(conn)
    assert len(days) == 5
    for d in days:
        assert stored_cube(conn, d) == python_cube(conn, d)
    assert cube.stale_days(conn) == []
    # Monday's T1 has samples in hours 8 and 9; Saturday's T4 in hour 25
    t1 = conn.execute("SELECT hours FROM cube_trip WHERE day = ? AND trip = "
                      "(SELECT key FROM trip_dim WHERE trip_id = 'T1')", (days[0],)).fetchone()[0]
    assert t1 == (1 << 8) | (1 << 9)
    assert conn.execute("SELECT hours FROM cube_trip WHERE day = ?", (days[-1],)).fetchone()[0] == 1 << 25
    # unobserved visits are counted for health, outside the delay sample
    n_visits, n_observed, n = conn.execute(
        "SELECT SUM(n_visits), SUM(n_observed), SUM(n) FROM cube_route_hour WHERE day = ?", (days[0],)).fetchone()
    assert (n_visits, n_observed, n) == (4, 3, 3)
    assert cube.status(conn) == {"version": cube.CUBE_VERSION, "days": 5, "current": 5, "stale": 0}


def test_cube_is_rebuilt_when_a_day_changes(conn):
    # a visit written unobserved, then updated in place when it returns to the feed
    ingest = Feeder(conn)
    ingest(trip_update_feed(at(7, 50), {"T1": [(3, at(8, 10), at(8, 10))]}))
    ingest.flush(at(8))
    [day] = history_days(conn)
    assert [r[3:6] for r in stored_cube(conn, day)["cube_route_hour"]] == [(1, 0, 0)]
    ingest(trip_update_feed(at(8, 9, 55), {"T1": [(3, at(8, 10, 5), at(8, 10, 5))]}))
    ingest.flush(at(9))
    assert tuple(conn.execute("SELECT n_visits, n_observed FROM day_stats").fetchone()) == (1, 1)
    assert stored_cube(conn, day) == python_cube(conn, day)
    assert stored_cube(conn, day)["cube_route_delay"] == [(day, 1, 5, 1)]
    assert cube.stale_days(conn) == []


def test_stale_cube_is_rebuilt(conn):
    ride_week(conn)
    days = history_days(conn)
    want = {d: stored_cube(conn, d) for d in days}
    conn.execute("UPDATE cube_days SET version = 0 WHERE day = ?", (days[1],))
    conn.execute("DELETE FROM cube_days WHERE day = ?", (days[3],))
    conn.execute("DELETE FROM cube_trip WHERE day = ?", (days[3],))
    conn.execute("UPDATE day_stats SET n_visits = n_visits + 1 WHERE day = ?", (days[2],))
    conn.commit()
    assert cube.stale_days(conn) == [days[3], days[2], days[1]]
    assert cube.refresh_stale(conn, 10) == [days[3], days[2], days[1]]
    assert cube.stale_days(conn) == []
    assert {d: stored_cube(conn, d) for d in days} == want
    # a route changing mode (a GTFS import) makes every day stale
    conn.execute("UPDATE routes SET route_type = 0 WHERE route_id = 'R1'")
    conn.commit()
    assert cube.stale_days(conn) == days[::-1]


def test_backfill_is_incremental(conn):
    ride_week(conn)
    days = history_days(conn)
    for t in (*cube.TABLES, "cube_days"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()
    assert collector.backfill(conn, 2) == [days[-1], days[-2]]
    assert collector.backfill(conn) == [days[-3]]
    assert collector.backfill(conn, 9) == days[:2][::-1]
    assert collector.backfill(conn) == []
    assert all(stored_cube(conn, d) == python_cube(conn, d) for d in days)


def test_a_failed_cube_build_rolls_the_merge_back(conn, monkeypatch):
    ingest = Feeder(conn)
    ingest(trip_update_feed(at(8, 0, 10), {"T1": [(1, at(8, 0), at(8, 0))]}))
    ingest._apply([], at(9))
    monkeypatch.setattr(cube, "rebuild_day", lambda *a: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        with conn:
            ingest.history.merge_staged()
    assert conn.execute("SELECT COUNT(*) FROM visits_new").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM visits").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM day_stats").fetchone()[0] == 0


def test_collector_merges_without_the_rollup_when_it_fails(conn, monkeypatch):
    ingest = Feeder(conn)
    ingest(trip_update_feed(at(8, 0, 10), {"T1": [(1, at(8, 0), at(8, 0))]}))
    ingest._apply([], at(9))
    real = cube.rebuild_day
    monkeypatch.setattr(cube, "rebuild_day", lambda *a: 1 / 0)
    state = collector.PollState(history=ingest.history)
    assert collector.merge(conn, state) == 1
    assert conn.execute("SELECT COUNT(*) FROM visits").fetchone()[0] == 1
    [day] = history_days(conn)
    assert cube.stale_days(conn) == [day]
    assert collector.backfill(conn) is None             # still failing: logged, not raised
    monkeypatch.setattr(cube, "rebuild_day", real)
    assert collector.backfill(conn) == [day]
    assert stored_cube(conn, day) == python_cube(conn, day)


def test_merge_cli_merges_and_builds_the_rollup(conn, tmp_path, capsys):
    from uta.__main__ import main
    ingest = Feeder(conn)
    ingest(trip_update_feed(at(8, 0, 10), {"T1": [(1, at(8, 0), at(8, 0))]}))
    ingest._apply([], at(9))
    main(["--db", str(tmp_path / "t.db"), "merge", "--backfill"])
    assert "merged 1 staged visits" in capsys.readouterr().out
    [day] = history_days(conn)
    assert cube.stale_days(conn) == [] and stored_cube(conn, day) == python_cube(conn, day)


# ---------------------------------------------------------------- readers

SCOPES = [{}, {"to": "2026-09-21"}, {"h": "0-30"}, {"h": "8-9"}, {"h": "9-10"}, {"h": "8-10"}, {"h": "25-26"},
          {"h": "0-31"}, {"h": "10-5"}, {"modes": "bus"}, {"modes": "rail"}, {"dows": "0"},
          {"from": "2026-09-21", "to": "2026-09-26"}, {"from": "2026-09-22", "to": "2026-09-23", "h": "7-9"}]


def scope(ins, kw):
    return ins.scope(kw.get("from"), kw.get("to"), kw.get("dows"), kw.get("h"), kw.get("modes"))


def assert_same_as_scan(conn):
    """Every scope's network summary and health equal the all-in-memory scan, as JSON
    (which also tells 100 from 100.0)."""
    import json

    import reference_scan
    from uta import insights
    ins = insights.Insights(lambda: conn)
    for kw in SCOPES:
        sc = scope(ins, kw)
        got, want = insights.network_summary(ins, sc), reference_scan.network_summary_scan(ins, sc)
        assert json.dumps(got) == json.dumps(want), kw
        if not {"h", "modes", "dows"} & set(kw):
            assert json.dumps(insights.health(ins, sc)) == json.dumps(reference_scan.health_scan(ins, sc)), kw
    return ins


def stage_more(conn):
    """Staged, not merged: T1's Monday visit at B returns to the feed (both its rows are in
    visits_all), and a first visit of T2 on Wednesday."""
    ingest = Feeder(conn)
    ingest(trip_update_feed(day_at(0, 9, 0), {"T1": [(3, day_at(0, 9, 0, 8), day_at(0, 9, 0, 8))]}))
    ingest._apply([], day_at(0, 9, 5))
    ingest(trip_update_feed(day_at(2, 16, 59, 55), {"T2": [(1, day_at(2, 17, 0, 3), day_at(2, 17, 0, 3))]}))
    ingest._apply([], day_at(2, 17, 5))
    assert conn.execute("SELECT COUNT(*) FROM visits_new").fetchone()[0] == 2


def test_readers_equal_the_scan_with_the_rollup(conn):
    ride_week(conn)
    assert_same_as_scan(conn)


def test_readers_equal_the_scan_without_the_rollup(conn):
    ride_week(conn)
    for t in (*cube.TABLES, "cube_days"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()
    assert_same_as_scan(conn)


def test_readers_equal_the_scan_with_staged_visits(conn):
    ride_week(conn)
    stage_more(conn)
    assert_same_as_scan(conn)
    # some days current, others stale (the backfill part-way through)
    days = history_days(conn)
    conn.execute(f"DELETE FROM cube_days WHERE day IN ({days[0]}, {days[2]})")
    conn.commit()
    assert_same_as_scan(conn)


def test_trips_bitmask_counts_a_trip_once_across_hours(conn):
    from uta import insights
    ride_week(conn)
    stage_more(conn)
    ins = insights.Insights(lambda: conn)
    for h in ("0-30", "8-9", "9-10", "8-10"):
        [r1] = [r for r in insights.network_summary(ins, scope(ins, {"to": "2026-09-21", "h": h}))["routes"]
                if r["short"] == "1"]
        assert r1["trips"] == 1, h


def test_quantiles_of_a_histogram_match_a_sorted_list():
    from uta import insights
    import random
    random.seed(7)
    for n in (1, 2, 3, 10, 11, 101):
        xs = sorted(random.randint(-200, 600) for _ in range(n))
        c = Counter(xs)
        vals = sorted(c)
        counts = [c[v] for v in vals]
        for p in (.1, .5, .9):
            assert repr(insights.q_hist(vals, counts, p)) == repr(insights.q(xs, p))
        assert insights.delay_stats_hist(vals, counts) == insights.delay_stats(xs)
    assert insights.delay_stats_hist([], []) == insights.delay_stats([])


def test_network_summary_is_memoised_once_the_scope_is_over(conn, monkeypatch):
    from uta import insights
    ride_week(conn)
    ins = insights.Insights(lambda: conn)
    sc = scope(ins, {})
    first = insights.network_summary(ins, sc)
    assert insights.network_summary(ins, scope(ins, {})) is first          # 2026-09: long over
    assert insights.network_summary(ins, scope(ins, {"h": "8-9"})) is not first
    # a scope ending on a day still running is recomputed every time
    monkeypatch.setattr(insights.time, "time", lambda: SAT + 28 * 3600)
    sc = scope(ins, {})
    assert insights.network_summary(ins, sc) is not insights.network_summary(ins, sc)
    monkeypatch.undo()
    # bounded
    for h in range(insights.MEMO_MAX + 5):
        insights.network_summary(ins, scope(ins, {"h": f"{h % 31}-{h // 31 + 25}"}))
    assert len(ins._memo) == insights.MEMO_MAX


def test_status_reports_the_rollup(conn, tmp_path):
    from fastapi.testclient import TestClient
    from uta.server import create_app
    ride_week(conn)
    conn.execute("DELETE FROM cube_days WHERE day = (SELECT MIN(day) FROM cube_days)")
    conn.commit()
    st = TestClient(create_app(str(tmp_path / "t.db"))).get("/api/status").json()
    assert st["rollup"] == {"version": cube.CUBE_VERSION, "days": 5, "current": 4, "stale": 1}
