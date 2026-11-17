"""The network summary and health tallies as 2.2.1 computed them: every observed visit of
every day in scope read into memory (read_day) and aggregated in Python.

Frozen here as the oracle that the rollup-backed versions in insights.py must equal exactly
(tests/test_cube.py); not used by the app.
"""

import sqlite3
import statistics
import time
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from uta.db import OBS_LEAD_MAX, OBS_LEAD_MIN, observed
from uta.insights import (MODES, _error_kind, covered_window, day_date, day_origins, delay_stats, fleet_curve,
                          poll_gaps, q, scheduled_trips)
from uta.timeutil import service_day_origin

@dataclass
class DayFacts:
    """Observed visits of one service day as parallel columns, plus per-route counts."""
    day: int
    origin: int
    route: array = field(default_factory=lambda: array("i"))     # route_keys.key
    stop: array = field(default_factory=lambda: array("i"))      # stop_keys.key
    trip: array = field(default_factory=lambda: array("i"))      # trip_dim.key
    arr: array = field(default_factory=lambda: array("i"))       # seconds after origin
    delay: array = field(default_factory=lambda: array("i"))
    dwell: array = field(default_factory=lambda: array("i"))     # -1: unknown
    recorded: Counter = field(default_factory=Counter)           # route key -> visits written
    obs_count: Counter = field(default_factory=Counter)          # route key -> observed visits
    loaded_at: float = 0.0


def read_day(conn: sqlite3.Connection, day: int) -> DayFacts:
    origin = conn.execute("SELECT origin FROM days WHERE day = ?", (day,)).fetchone()
    f = DayFacts(day, origin[0] if origin else service_day_origin(day_date(day)))
    # A key search since v4 (visits is clustered on day): one contiguous run per day.
    for route, stop, trip, arr, delay, dwell, lead in conn.execute(
            "SELECT route, stop, trip, arr, delay, dwell, lead_s FROM visits_all WHERE day = ?", (day,)):
        f.recorded[route] += 1
        if lead is None or not OBS_LEAD_MIN <= lead <= OBS_LEAD_MAX:
            continue
        f.obs_count[route] += 1
        if delay is None or arr is None:
            continue
        f.route.append(route)
        f.stop.append(stop)
        f.trip.append(trip)
        f.arr.append(arr)
        f.delay.append(delay)
        f.dwell.append(dwell if dwell is not None and dwell >= 0 else -1)
    f.loaded_at = time.time()
    return f


def network_summary_scan(ins, sc) -> dict:
    ref = ins.ref()
    conn = ins.conn()
    mode_of_key = {k: ref.routes[r]["mode"] for k, r in ref.route_by_key.items() if r in ref.routes}
    by_mode = defaultdict(list)
    by_mode_hour = defaultdict(list)
    by_route = defaultdict(list)
    by_route_hour = defaultdict(list)
    by_station = defaultdict(list)
    trips_by_route = defaultdict(set)
    dwell_sum = dwell_n = 0
    all_delays = []
    for d in sc.days:
        f = read_day(conn, d)
        for i in range(len(f.delay)):
            h = f.arr[i] // 3600
            if not sc.h0 <= h < sc.h1:
                continue
            rk = f.route[i]
            m = mode_of_key.get(rk)
            if m is None or m not in sc.modes:
                continue
            dl = f.delay[i]
            all_delays.append(dl)
            by_mode[m].append(dl)
            by_mode_hour[(m, h)].append(dl)
            by_mode_hour[("all", h)].append(dl)
            by_route[rk].append(dl)
            by_route_hour[(rk, h)].append(dl)
            st = ref.station_of_stop.get(f.stop[i])
            if st:
                by_station[st].append(dl)
            trips_by_route[rk].add((d, f.trip[i]))
            if f.dwell[i] >= 0:
                dwell_sum += f.dwell[i]
                dwell_n += 1
    net = delay_stats(all_delays)
    hours = sorted({h for _, h in by_mode_hour})
    routes = []
    for rk, ds in by_route.items():
        r = ref.routes.get(ref.route_by_key[rk])
        if not r:
            continue
        s = delay_stats(ds)
        spark = []
        for h in hours:
            x = by_route_hour.get((rk, h), [])
            spark.append(delay_stats(x)["otp"] if len(x) >= 5 else None)
        routes.append({"route_id": r["route_id"], "short": r["route_short_name"], "long": r["route_long_name"],
                       "color": r["route_color"], "text_color": r["route_text_color"], "mode": r["mode"],
                       "trips": len(trips_by_route[rk]), "spark": spark, **s})
    routes.sort(key=lambda r: (r["otp"] if r["otp"] is not None else 2, r["route_id"]))
    stations = []
    for sid, ds in by_station.items():
        if len(ds) < 8 or sid not in ref.stations:
            continue
        name, lat, lon = ref.stations[sid]
        ds.sort()
        stations.append({"id": sid, "name": name, "lat": lat, "lon": lon, "n": len(ds), "median": q(ds, .5)})
    stations.sort(key=lambda s: s["id"])

    # service delivered: scheduled trips that ran while the collector was polling
    service = {"scheduled": 0, "observed": 0, "in_gaps": 0}
    fleet, gaps, origin = [], [], None
    origins = day_origins(conn, sc.days)
    for d in sc.days:
        dd = day_date(d).isoformat()
        f_origin = origins[d]
        t_first, t_last = covered_window(conn, f_origin)
        if t_first is None:
            continue
        g = poll_gaps(conn, t_first, min(t_last + 60, int(time.time())))
        observed_trips = {r[0] for r in conn.execute(
            "SELECT t.trip_id FROM trip_days td JOIN trip_dim t ON t.key = td.trip WHERE td.day = ? AND td.n_observed > 0",
            (d,))} | {r[0] for r in conn.execute(
                f"SELECT DISTINCT t.trip_id FROM visits_new v JOIN trip_dim t ON t.key = v.trip WHERE v.day = ? AND {observed('v')}",
                (d,))}
        sched = scheduled_trips(conn, dd)
        for trip_id, route_id, _dir, s0, s1 in sched:
            r = ref.routes.get(route_id)
            if not r or r["mode"] not in sc.modes or s0 is None:
                continue
            a, b = f_origin + s0, f_origin + s1
            if a < t_first + 600 or b > t_last - 300 or not sc.h0 <= s0 // 3600 < sc.h1:
                continue          # not fully inside the collected window
            if any(g0 < b and g1 > a for g0, g1 in g):
                if trip_id not in observed_trips:
                    service["in_gaps"] += 1
                continue
            service["scheduled"] += 1
            service["observed"] += trip_id in observed_trips
        if d == sc.d1:
            origin = f_origin
            gaps = [[a - f_origin, b - f_origin] for a, b in g]
            fleet = [x for x in fleet_curve(conn, d, f_origin, t_first, t_last, sched, ref, sc.modes)
                     if sc.h0 * 3600 <= x["t"] <= sc.h1 * 3600]
    now_row = fleet[-1] if fleet else None
    return {
        "scope": sc.describe(),
        "origin": origin,
        "kpi": {**net, "dwell_mean": dwell_sum / dwell_n if dwell_n else None, "service": service,
                "vehicles_now": now_row["actual"] if now_row else None,
                "vehicles_sched_now": now_row["sched"] if now_row else None,
                "vehicles_at": now_row["t"] if now_row else None},
        "modes": [{"mode": m, **delay_stats(by_mode[m])} for m in MODES if m in by_mode],
        "mode_hour": [{"mode": m, "h": h, **{k: v for k, v in delay_stats(x).items() if k in ("n", "median", "otp")}}
                      for (m, h), x in sorted(by_mode_hour.items(), key=lambda kv: (kv[0][0], kv[0][1]))],
        "hours": hours,
        "routes": routes,
        "stations": stations,
        "fleet": fleet,
        "gaps": gaps,
    }


def health_scan(ins, sc) -> dict:
    conn = ins.conn()
    ref = ins.ref()
    d0 = service_day_origin(day_date(sc.d0)) + 3 * 3600
    d1 = service_day_origin(day_date(sc.d1)) + 29 * 3600
    rows = conn.execute("SELECT ts, feed_ts, n_vehicles, n_stop_updates, error FROM polls WHERE ts >= ? AND ts < ? ORDER BY ts",
                        (d0, d1)).fetchall()
    ts = [r[0] for r in rows]
    lags = sorted(r[0] - r[1] for r in rows if r[1])
    errors = Counter(_error_kind(r[4]) for r in rows if r[4])
    gaps = poll_gaps(conn, ts[0], min(ts[-1] + 60, int(time.time()))) if ts else []
    # downsample to at most ~2000 points (per-minute medians when a range covers several days)
    step = max(1, len(rows) // 2000)
    series = {"ts": [], "veh": [], "su": [], "lag": [], "err": []}
    for k in range(0, len(rows), step):
        chunk = rows[k:k + step]
        series["ts"].append(chunk[0][0])
        series["veh"].append(statistics.median(r[2] or 0 for r in chunk) or None)
        series["su"].append(statistics.median(r[3] or 0 for r in chunk) or None)
        lg = [r[0] - r[1] for r in chunk if r[1]]
        series["lag"].append(statistics.median(lg) if lg else None)
        series["err"].append(sum(1 for r in chunk if r[4]))
    span = (ts[-1] - ts[0]) if ts else 0
    offline = sum(b - a for a, b in gaps)

    # coverage: scheduled stop visits outside gaps vs visits the collector wrote, per route
    sched_ex = Counter()
    first_stops = Counter()
    recorded = Counter()
    obs_n = Counter()
    for d in sc.days:
        f = read_day(conn, d)
        t_first, t_last = covered_window(conn, f.origin)
        if t_first is None:
            continue
        g = [(a - f.origin, b - f.origin) for a, b in poll_gaps(conn, t_first, min(t_last + 60, int(time.time())))]
        lo, hi = t_first - f.origin, t_last - f.origin
        for route_id, arr_s, first in conn.execute(
                """SELECT t.route_id, st.arrival_s,
                          st.stop_sequence = (SELECT MIN(stop_sequence) FROM stop_times x WHERE x.trip_id = st.trip_id)
                   FROM trips t JOIN service_dates sd ON sd.service_id = t.service_id AND sd.date = ?
                   JOIN stop_times st USING (trip_id) WHERE st.arrival_s BETWEEN ? AND ?""",
                (day_date(d).isoformat(), lo, hi)):
            if any(a <= arr_s <= b for a, b in g):
                continue
            sched_ex[route_id] += 1
            first_stops[route_id] += bool(first)
        for rk, n in f.recorded.items():
            recorded[ref.route_by_key.get(rk)] += n
        for rk, n in f.obs_count.items():
            obs_n[ref.route_by_key.get(rk)] += n
    coverage = []
    for rid, n in sched_ex.items():
        r = ref.routes.get(rid)
        if not r or n < 20:
            continue
        coverage.append({"route_id": rid, "short": r["route_short_name"], "color": r["route_color"], "mode": r["mode"],
                         "sched": n, "recorded": recorded.get(rid, 0), "observed": obs_n.get(rid, 0),
                         "first": first_stops.get(rid, 0), "share": recorded.get(rid, 0) / n})
    coverage.sort(key=lambda c: c["share"])
    tot_s = sum(sched_ex.values())
    tot_r = sum(v for k, v in recorded.items() if k)
    tot_o = sum(v for k, v in obs_n.items() if k)
    live = [d for d in ins.days_with_data()]
    by_dow = Counter(day_date(d["day"]).weekday() for d in live)
    return {
        "scope": sc.describe(),
        "kpi": {"last_poll": ts[-1] if ts else None, "polls": len(ts), "span_s": span, "offline_s": offline,
                "uptime": (1 - offline / span) if span else None,
                "lag_median": q(lags, .5), "lag_max": lags[-1] if lags else None,
                "errors": sum(errors.values()), "error_kinds": errors.most_common(5),
                "visits": tot_r, "observed": tot_o, "rejected": tot_r - tot_o},
        "series": series,
        "gaps": gaps,
        "coverage": coverage,
        "network_share": tot_r / tot_s if tot_s else None,
        "first_stops": sum(first_stops.values()),
        "maturity": {"days": len(live), "by_dow": [by_dow.get(i, 0) for i in range(7)],
                     "first": live[0]["date"] if live else None, "last": live[-1]["date"] if live else None},
    }
