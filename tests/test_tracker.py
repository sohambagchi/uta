"""Corridor tracker: legs, placing trips on them, block copies, and the collector's predictions."""

import io
import logging
import zipfile
from datetime import date

import pytest

from uta import collector, db, gtfs_static, tracker
from uta.timeutil import service_day_origin

# Route 1 runs A - M - N - B (stops ~1.1 km apart). Block K: T1 B -> A, then T2 A -> B.
# Route 9 is a cable car (route_type 5), which the receiver has no mode for.
FILES = {
    "feed_info.txt": "feed_publisher_name,feed_publisher_url,feed_lang,feed_version\nUTA,x,en,TR1\n",
    "routes.txt": "route_id,route_short_name,route_long_name,route_type,route_color,route_text_color\n"
                  "R1,1,MAIN,3,ff0000,ffffff\nR9,9,CABLE,5,0000ff,ffffff\n",
    "stops.txt": "stop_id,stop_code,stop_name,stop_desc,stop_lat,stop_lon,location_type,parent_station\n"
                 "A,1,Alpha St / 1st Ave,,40.7000,-111.9000,,\nM,2,Mid St / 2nd Ave,,40.7100,-111.9000,,\n"
                 "N,3,North St / 3rd Ave,,40.7200,-111.9000,,\nB,4,Beta St / 4th Ave,,40.7300,-111.9000,,\n",
    "trips.txt": "route_id,service_id,trip_id,trip_headsign,direction_id,block_id,shape_id\n"
                 "R1,WK,T1,Alpha,1,K,\nR1,WK,T2,Beta,0,K,\nR9,WK,T9,Up,0,,\n",
    "stop_times.txt": "trip_id,arrival_time,departure_time,stop_id,stop_sequence,timepoint\n"
                      "T1, 8:00:00, 8:00:00,B,1,1\nT1, 8:05:00, 8:05:00,N,2,0\nT1, 8:10:00, 8:10:00,M,3,0\nT1, 8:15:00, 8:15:00,A,4,1\n"
                      "T2, 8:25:00, 8:25:00,A,1,1\nT2, 8:30:00, 8:30:00,M,2,0\nT2, 8:35:00, 8:35:00,N,3,0\nT2, 8:40:00, 8:40:00,B,4,1\n"
                      "T9, 9:00:00, 9:00:00,A,1,1\nT9, 9:10:00, 9:10:00,B,2,1\n",
    "calendar.txt": "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n"
                    "WK,1,1,1,1,1,0,0,20260921,20260927\n",
}
ORIGIN = service_day_origin(date(2026, 9, 21))
POS = {"A": (40.7000, -111.9000), "M": (40.7100, -111.9000), "N": (40.7200, -111.9000), "B": (40.7300, -111.9000)}


def at(h, m=0, s=0):
    return ORIGIN + h * 3600 + m * 60 + s


@pytest.fixture(autouse=True)
def live_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("UTA_LIVE_DIR", str(tmp_path))


@pytest.fixture
def path(tmp_path):
    p = str(tmp_path / "t.db")
    c = db.connect(p)
    db.init(c)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in FILES.items():
            zf.writestr(name, content)
    assert gtfs_static.import_zip(c, buf.getvalue())
    c.close()
    return p


def station(conn, stop_id):
    return conn.execute("SELECT station_id FROM stops WHERE stop_id = ?", (stop_id,)).fetchone()[0]


@pytest.fixture
def static(path):
    conn = db.connect(path, readonly=True)
    return tracker.Static(conn, [{"route": "1", "from": station(conn, "M"), "to": station(conn, "B")},
                                 {"route": "9", "from": station(conn, "A"), "to": station(conn, "B")}])


def live_db(path, now, vehicles=(), preds=(), poll_age=5):
    """vehicles: (vehicle_id, trip_id, lat, lon[, delay_s, next_stop_id]); preds: (trip_id, seq, stop_id, arr)."""
    lc = db.connect_live(path)
    with lc:
        lc.execute("DELETE FROM vehicle_state")
        lc.execute("DELETE FROM stop_predictions")
        for vid, trip_id, lat, lon, *rest in vehicles:
            delay, nxt = (rest + [None, None])[:2]
            lc.execute("INSERT INTO vehicle_state VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (vid, now - 3, trip_id, "R1", None, None, lat, lon, 90.0, None, delay, nxt))
        lc.executemany("INSERT INTO stop_predictions VALUES (?,?,?,?,?,?,?)",
                       [(t, seq, sid, arr, arr, None, now - 5) for t, seq, sid, arr in preds])
        lc.execute("INSERT OR REPLACE INTO last_poll VALUES ('ok',?,?,0,0,0,NULL)", (now - poll_age, now - 8))
    return lc


def trips(snap, leg):
    return next(c for c in snap["corridors"] if c["id"] == leg)["trips"]


def test_legs_cover_both_directions_and_skip_unknown_modes(static, caplog):
    assert sorted(static.legs) == [("R1", 0), ("R1", 1)]          # route 9 left out: no receiver mode
    up, down = static.legs[("R1", 0)], static.legs[("R1", 1)]
    assert (up.id, up.route["mode"], up.frm["name"], up.to["name"]) == ("1-0", "bus", "Mid St / 2nd Ave", "Beta St / 4th Ave")
    assert (down.frm["name"], down.to["name"]) == ("Beta St / 4th Ave", "Mid St / 2nd Ave")


def test_in_corridor_from_predictions(static, path):
    now = at(8, 32)
    lc = live_db(path, now, [("V", "T2", 40.715, -111.9)], [("T2", 3, "N", at(8, 36)), ("T2", 4, "B", at(8, 41))])
    snap = tracker.snapshot(static, lc, now, "test")
    [t] = trips(snap, "1-0")
    assert (t["status"], t["stops_away"], t["vehicle"]["delay_s"]) == ("in_corridor", 1, 60)
    assert t["at_from"]["passed"] and t["at_to"] == {"sched": at(8, 40), "est": at(8, 41), "basis": "realtime", "passed": False}
    assert snap["schema"] == "uta-tracker/1" and snap["expires_at"] - snap["generated_at"] == tracker.EXPIRES_S


def test_bus_laying_over_waits_at_its_first_stop(static, path):
    now = at(8, 20)     # T2 leaves A at 8:25; the bus is parked a little towards M
    lc = live_db(path, now, [("V", "T2", 40.7008, -111.9)])
    [t] = trips(tracker.snapshot(static, lc, now, "test"), "1-0")
    assert (t["status"], t["stops_away"]) == ("approaching", 1)
    assert t["at_from"] == {"sched": at(8, 30), "est": at(8, 30), "basis": "schedule", "passed": False}


def test_first_stop_missing_from_trip_updates_is_not_passed(static, path):
    now = at(8, 20)     # predictions start at M (TripUpdates omit the first stop), 1 min late
    lc = live_db(path, now, [("V", "T2", *POS["A"])], [("T2", 2, "M", at(8, 31)), ("T2", 4, "B", at(8, 41))])
    [t] = trips(tracker.snapshot(static, lc, now, "test"), "1-0")
    assert (t["status"], t["at_from"]["est"], t["at_from"]["basis"]) == ("approaching", at(8, 31), "realtime")


def test_stale_prediction_falls_back_to_gps(static, path):
    now = at(8, 38)     # TripUpdates still say N at 8:30; the bus is between N and B
    lc = live_db(path, now, [("V", "T2", 40.7240, -111.9)], [("T2", 3, "N", at(8, 30))])
    [t] = trips(tracker.snapshot(static, lc, now, "test"), "1-0")
    assert (t["status"], t["at_to"]["basis"]) == ("in_corridor", "gps")
    assert t["vehicle"]["delay_s"] == 60        # 40% of the way from N to B is 8:37 on the timetable


def test_vehicle_state_alone_before_the_collector_writes_predictions(static, path):
    now = at(8, 27)
    lc = live_db(path, now, [("V", "T2", 40.7050, -111.9, 120, "M")])
    lc.execute("DROP TABLE stop_predictions")
    [t] = trips(tracker.snapshot(static, lc, now, "test"), "1-0")
    assert (t["status"], t["at_from"]["est"], t["at_to"]["basis"]) == ("approaching", at(8, 32), "extrapolated")


def test_first_stop_rule_also_applies_to_vehicle_state_alone(static, path):
    now = at(8, 20)     # vehicle_state names M as next stop (the first stop is never in TripUpdates)
    lc = live_db(path, now, [("V", "T2", *POS["A"], 60, "M")])
    lc.execute("DROP TABLE stop_predictions")
    [t] = trips(tracker.snapshot(static, lc, now, "test"), "1-0")
    assert (t["status"], t["stops_away"], t["at_from"]["est"]) == ("approaching", 1, at(8, 31))


def test_block_copy_starts_when_the_previous_trip_ends(static, path):
    now = at(8, 12)     # T1 is past the 1-1 leg (B -> M), running 15 min late into A; T2 is next
    lc = live_db(path, now, [("V", "T1", 40.705, -111.9)], [("T1", 4, "A", at(8, 30))])
    snap = tracker.snapshot(static, lc, now, "test")
    assert trips(snap, "1-1") == []
    [t] = trips(snap, "1-0")
    assert (t["trip_id"], t["status"], t["vehicle"]["on_trip"]) == ("T2", "scheduled", "T1")
    assert t["at_from"] == {"sched": at(8, 30), "est": at(8, 35), "basis": "block", "passed": False}


def test_running_trip_wins_over_a_block_copy(static, path):
    now = at(8, 27)     # V2 already runs T2; V's block copy of T2 is left out
    lc = live_db(path, now, [("V", "T1", *POS["A"]), ("V2", "T2", 40.7040, -111.9)])
    [t] = trips(tracker.snapshot(static, lc, now, "test"), "1-0")
    assert (t["vehicle"]["id"], t["status"]) == ("V2", "approaching")


def test_vehicle_still_named_on_its_finished_trip_runs_the_next_one(static, path):
    now = at(8, 32)     # the feed still names T1 (ended 8:15 at A); the bus is past M on T2
    lc = live_db(path, now, [("V", "T1", 40.7140, -111.9)])
    snap = tracker.snapshot(static, lc, now, "test")
    [t] = trips(snap, "1-0")
    assert (t["trip_id"], t["feed_trip_id"], t["status"], t["at_to"]["basis"]) == ("T2", "T1", "in_corridor", "gps")
    assert trips(snap, "1-1") == []


def test_trip_finished_at_its_last_stop_leaves_the_corridor(static, path):
    now = at(8, 42)     # T2 ends at B; nothing follows in the block
    lc = live_db(path, now, [("V", "T2", 40.7301, -111.9)])
    assert trips(tracker.snapshot(static, lc, now, "test"), "1-0") == []


def test_bus_laying_over_away_from_the_last_bay_has_finished(static, path):
    now = at(8, 45)     # T2 should have ended at B at 8:40; the bus is parked 300 m past it
    lc = live_db(path, now, [("V", "T2", 40.7327, -111.9)])
    assert trips(tracker.snapshot(static, lc, now, "test"), "1-0") == []


def test_no_snapshot_once_the_collector_stops(static, path):
    now = at(8, 32)
    lc = live_db(path, now, [("V", "T2", 40.715, -111.9)], poll_age=tracker.POLL_MAX_AGE_S + 1)
    assert tracker.snapshot(static, lc, now, "test") is None


def test_collector_writes_stop_predictions(path, monkeypatch):
    from test_pipeline import trip_update_feed, vehicle_feed
    conn = db.connect(path)
    feeds = {collector.TRIP_UPDATE_URL: trip_update_feed(at(8, 26), {"T2": [(2, at(8, 31), at(8, 31)), (3, at(8, 36), at(8, 36))]}),
             collector.VEHICLE_URL: vehicle_feed(at(8, 26), [("VT2", "T2", at(8, 26), *POS["A"])])}
    monkeypatch.setattr(collector, "fetch_feed", lambda url: feeds[url])
    monkeypatch.setattr(collector.time, "time", lambda: at(8, 26, 5))
    collector.poll_once(conn, collector.StaticLookup(conn))
    rows = db.connect_live(path, readonly=True).execute(
        "SELECT trip_id, stop_sequence, stop_id, arr, vehicle_id FROM stop_predictions ORDER BY stop_sequence").fetchall()
    assert [tuple(r) for r in rows] == [("T2", 2, "M", at(8, 31), "VT2"), ("T2", 3, "N", at(8, 36), "VT2")]


def test_rejected_post_is_logged_not_raised(monkeypatch, caplog):
    class Resp:
        status_code, ok, text = 422, False, "route.mode"
    monkeypatch.setattr(tracker.requests.Session, "post", lambda self, url, **kw: Resp())
    with caplog.at_level(logging.ERROR):
        assert tracker.Poster("http://x/uta", "t").post({}) == 422
    assert "422" in caplog.text
