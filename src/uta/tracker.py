"""Corridor tracker: vehicles on, or about to reach, configured stretches of route.

A corridor is a route and two of its stations, tracked in both directions; each direction is
a Leg. After every successful collector poll, `uta track` reads the live database
(vehicle_state, stop_predictions) and the timetable, places each relevant trip on its leg, and
POSTs the whole state as one uta-tracker/1 snapshot. Nothing is diffed: the receiver replaces
what it holds, and stops serving it at expires_at, so a dead collector reads as "no data"
rather than "no buses". See docs/adr/2026-11-21-1058-corridor-tracker.md.

Where a trip is comes from, in order: its TripUpdates predictions; the next stop and delay in
vehicle_state; its GPS position against the timetable. A prediction already a minute in the
past is not trusted (FrontRunner's linger there; see the ADR), so GPS is used instead.
"""

import json
import logging
import math
import os
import sqlite3
import time
import tomllib
from dataclasses import dataclass, field
from datetime import date
from importlib import metadata

import requests

from . import db
from .timeutil import infer_service_date, service_day_origin

log = logging.getLogger(__name__)

SCHEMA = "uta-tracker/1"
MODES = {3: "bus", 0: "trax", 2: "frontrunner"}   # GTFS route_type -> the receiver's names
APPROACH_S = 15 * 60        # approaching: reaches `from` within this ...
APPROACH_STOPS = 5          # ... or, with no estimate, is this many stations away or fewer
SCHEDULED_S = 45 * 60       # scheduled: not started / not yet near, but due at `from` within this
STALE_PREDICTION_S = 60     # a prediction this far in the past no longer tracks the vehicle
ARRIVED_M = 150             # this close to its trip's last stop, a vehicle has finished the trip
NEXT_TRIPS = 3              # later block trips tried for a vehicle whose named trip should be over
EXPIRES_S = 60              # the receiver stops serving a snapshot this long after it was made
POLL_MAX_AGE_S = 60         # no successful collector poll for this long: stop posting
CHECK_EVERY_S = 2.0
POST_TIMEOUT_S = 5.0
TRIP_CACHE = 8000

try:
    USER_AGENT = f"uta-tracker/{metadata.version('uta')}"
except metadata.PackageNotFoundError:
    USER_AGENT = "uta-tracker"


@dataclass(frozen=True)
class Stop:
    seq: int
    stop_id: str
    arr_s: int | None       # seconds after service-day midnight
    dep_s: int | None
    lat: float
    lon: float


@dataclass(frozen=True)
class Trip:
    trip_id: str
    route_id: str
    direction_id: int
    block_id: str | None
    service_id: str
    stops: tuple[Stop, ...]

    @property
    def start_s(self) -> int:
        return self.stops[0].dep_s

    @property
    def end_s(self) -> int:
        return self.stops[-1].arr_s


@dataclass
class Leg:
    """One direction of a corridor: from `from_station` to `to_station` along the route."""
    id: str
    route: dict
    direction_id: int
    headsign: str | None
    frm: dict               # {station_id, name, seq}
    to: dict
    station_seq: dict       # stop_id -> station position along this route direction (route_stops.seq)


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 12742000 * math.asin(math.sqrt(a))


def load_config(path: str) -> dict:
    with open(path, "rb") as fh:
        cfg = tomllib.load(fh)
    if not cfg.get("corridor"):
        raise ValueError(f"{path}: no [[corridor]] entries")
    return cfg


class Static:
    """Timetable lookups for the configured corridors (history database, read-only)."""

    def __init__(self, conn: sqlite3.Connection, corridors: list[dict]):
        self.conn = conn
        self.feed_version = db.get_meta(conn, "gtfs_feed_version")
        self.legs: dict[tuple[str, int], Leg] = {}
        self._trips: dict[str, Trip | None] = {}
        self._blocks: dict[str, dict[str, list[tuple[int, str]]]] = {}
        names = dict(conn.execute("SELECT station_id, name FROM stations"))
        for c in corridors:
            for leg in self._legs(c, names):
                self.legs[(leg.route["id"], leg.direction_id)] = leg

    def _legs(self, c: dict, names: dict):
        route = self.conn.execute(
            "SELECT route_id, route_short_name, route_long_name, route_type, route_color FROM routes "
            "WHERE route_short_name = ?", (str(c["route"]),)).fetchone()
        if route is None:
            log.warning("corridor %s: unknown route", c["route"])
            return
        mode = MODES.get(route["route_type"])
        if mode is None:    # the receiver rejects the whole snapshot (422) for an unknown mode
            log.warning("corridor %s: route_type %s has no receiver mode; left out", c["route"], route["route_type"])
            return
        a, b = str(c["from"]), str(c["to"])
        for d in (0, 1):
            rows = self.conn.execute(
                "SELECT seq, station_id, stop_ids FROM route_stops WHERE route_id = ? AND direction_id = ? ORDER BY seq",
                (route["route_id"], d)).fetchall()
            seq = {r["station_id"]: r["seq"] for r in rows}
            if a not in seq or b not in seq:
                log.warning("corridor %s: direction %d doesn't serve both stations", c["route"], d)
                continue
            f, t = (a, b) if seq[a] < seq[b] else (b, a)
            headsign = self.conn.execute(
                "SELECT trip_headsign FROM trips WHERE route_id = ? AND direction_id = ? "
                "GROUP BY trip_headsign ORDER BY COUNT(*) DESC LIMIT 1", (route["route_id"], d)).fetchone()
            yield Leg(
                id=f"{route['route_short_name']}-{d}",
                route={"id": route["route_id"], "short_name": route["route_short_name"],
                       "name": route["route_long_name"], "mode": mode, "color": route["route_color"]},
                direction_id=d, headsign=headsign[0] if headsign else None,
                frm={"station_id": f, "name": names.get(f), "seq": seq[f]},
                to={"station_id": t, "name": names.get(t), "seq": seq[t]},
                station_seq={s: r["seq"] for r in rows for s in r["stop_ids"].split()},
            )

    def trip(self, trip_id: str) -> Trip | None:
        if trip_id not in self._trips:
            row = self.conn.execute(
                "SELECT route_id, direction_id, block_id, service_id FROM trips WHERE trip_id = ?", (trip_id,)).fetchone()
            # a stop with only one of its times uses it for both; one with neither is left out
            stops = tuple(Stop(seq, sid, arr if arr is not None else dep, dep if dep is not None else arr, lat, lon)
                          for seq, sid, arr, dep, lat, lon in self.conn.execute(
                "SELECT st.stop_sequence, st.stop_id, st.arrival_s, st.departure_s, s.stop_lat, s.stop_lon "
                "FROM stop_times st JOIN stops s USING (stop_id) WHERE st.trip_id = ? ORDER BY st.stop_sequence",
                (trip_id,)) if arr is not None or dep is not None)
            if len(self._trips) >= TRIP_CACHE:      # ~4,000 trips run a day; start over rather than grow
                self._trips.clear()
            self._trips[trip_id] = Trip(trip_id, row[0], row[1], row[2] or None, row[3], stops) if row and stops else None
        return self._trips[trip_id]

    def block(self, service_date: date, block_id: str) -> list[tuple[int, str]]:
        """The block's trips that run on a service date, as (start_s, trip_id) in order."""
        key = service_date.isoformat()
        if key not in self._blocks:
            out: dict[str, list] = {}
            for b, trip_id, start in self.conn.execute(
                    "SELECT t.block_id, t.trip_id, MIN(st.departure_s) FROM trips t "
                    "JOIN service_dates sd ON sd.service_id = t.service_id AND sd.date = ? "
                    "JOIN stop_times st ON st.trip_id = t.trip_id WHERE t.block_id <> '' GROUP BY t.trip_id", (key,)):
                out.setdefault(b, []).append((start, trip_id))
            for v in out.values():
                v.sort()
            self._blocks = {key: out, **{k: v for k, v in self._blocks.items() if k >= key}}  # keep today and later
        return self._blocks[key].get(block_id, [])


@dataclass
class Progress:
    """Where a vehicle is on its trip: the index of its next stop, and how late it runs."""
    next_i: int
    delay_s: int | None
    basis: str              # where delay_s came from: realtime | gps | schedule
    preds: dict = field(default_factory=dict)   # stop index -> predicted arrival (fresh ones only)


def trip_origin(trip: Trip, now: int) -> tuple[date, int]:
    d = infer_service_date(now, trip.start_s)
    return d, service_day_origin(d)


def gps_progress(trip: Trip, lat: float, lon: float, now: int, origin: int) -> Progress:
    """Nearest stop, then before or after it by distance to the following stop; delay from the
    schedule interpolated to that point. A vehicle at its first stop waits for its departure."""
    dist = [haversine_m(lat, lon, s.lat, s.lon) for s in trip.stops]
    k = min(range(len(dist)), key=dist.__getitem__)
    if k <= 1 and now < origin + trip.start_s:
        # laying over: a bus parked past its first bay is still waiting, not running early
        return Progress(0, 0, "schedule")
    if k + 1 < len(trip.stops):
        a, b = trip.stops[k], trip.stops[k + 1]
        span = haversine_m(a.lat, a.lon, b.lat, b.lon)
        if span > 0 and haversine_m(lat, lon, b.lat, b.lon) < span:
            frac = min(1.0, dist[k] / span)
            at_s = a.dep_s + frac * (b.arr_s - a.dep_s)
            return Progress(k + 1, round(now - origin - at_s), "gps")
    if k == 0:
        return Progress(0, max(0, now - origin - trip.start_s), "schedule")
    if k == len(trip.stops) - 1 and (dist[k] < ARRIVED_M or now > origin + trip.end_s):
        # finished: at the last stop, or nearest it once the trip should be over (a hub's layover
        # spot can be well away from the bay in the timetable)
        return Progress(len(trip.stops), round(now - origin - trip.stops[k].arr_s), "gps")
    return Progress(k, round(now - origin - trip.stops[k].arr_s), "gps")


def progress(trip: Trip, v: sqlite3.Row, preds: list, now: int, origin: int) -> Progress:
    by_seq = {s.seq: i for i, s in enumerate(trip.stops)}
    fresh = {by_seq[p["stop_sequence"]]: p["arr"] for p in preds
             if p["stop_sequence"] in by_seq and p["arr"] is not None and p["arr"] >= now - STALE_PREDICTION_S}
    if fresh:
        i = min(fresh)
        delay = fresh[i] - origin - trip.stops[i].arr_s
        # TripUpdates never carry a trip's first stop, so a bus still waiting there looks as if
        # it had left: it hasn't, while its departure (stop 2's prediction less the scheduled run) is ahead
        if i == 1 and origin + trip.start_s + delay > now:
            i = 0
        return Progress(i, delay, "realtime", fresh)
    if not preds and v["next_stop_id"] is not None and v["delay_s"] is not None:
        # before the collector writes stop_predictions: vehicle_state's next stop and delay
        i = next((i for i, s in enumerate(trip.stops) if s.stop_id == v["next_stop_id"]), None)
        if i is not None and origin + trip.stops[i].arr_s + v["delay_s"] >= now - STALE_PREDICTION_S:
            return Progress(i, v["delay_s"], "realtime", {i: origin + trip.stops[i].arr_s + v["delay_s"]})
    return gps_progress(trip, v["lat"], v["lon"], now, origin)


def reassign(static: "Static", trip: Trip, v: sqlite3.Row, pr: Progress, sdate: date, origin: int,
             now: int, claimed: set) -> tuple[Trip, Progress]:
    """Feeds keep naming a vehicle's previous trip for a while after it ends (measured 2026-11-21:
    a bus at 200 S / State "36 min late" on a trip that had finished, while it ran the next one in
    its block). Without fresh predictions, once the named trip is finished or should be over,
    the vehicle is put on whichever of it and its next block trips its position fits best,
    leaving out trips the feeds name for another vehicle (claimed)."""
    if pr.basis == "realtime" or trip.block_id is None:
        return trip, pr
    if pr.next_i < len(trip.stops) and now <= origin + trip.end_s:
        return trip, pr
    order = [t for _, t in static.block(sdate, trip.block_id)]
    after = order[order.index(trip.trip_id) + 1:][:NEXT_TRIPS] if trip.trip_id in order else []
    best = (abs(pr.delay_s) if pr.next_i < len(trip.stops) and pr.delay_s is not None else math.inf, trip, pr)
    for trip_id in after:
        nxt = static.trip(trip_id)
        if nxt is None or origin + nxt.start_s > now + APPROACH_S:
            break
        if trip_id in claimed:
            continue
        p = gps_progress(nxt, v["lat"], v["lon"], now, origin)
        if p.next_i < len(nxt.stops) and abs(p.delay_s) < best[0]:
            best = (abs(p.delay_s), nxt, p)
    return best[1], best[2]


def _eta(trip: Trip, leg: Leg, target: dict, pr: Progress, origin: int, basis_rest: str):
    """The trip at one of the leg's stations: scheduled and estimated times, and whether it's passed."""
    i = next((i for i, s in enumerate(trip.stops) if leg.station_seq.get(s.stop_id) == target["seq"]), None)
    if i is None:
        return None, None
    s = trip.stops[i]
    sched = origin + (s.arr_s if s.arr_s is not None else s.dep_s)
    if i == 0:      # first stop: the departure is what a rider waits for
        sched = origin + s.dep_s
    if i < pr.next_i:
        return i, {"sched": sched, "est": None, "basis": pr.basis, "passed": True}
    if i in pr.preds:
        return i, {"sched": sched, "est": pr.preds[i], "basis": "realtime", "passed": False}
    est = sched + pr.delay_s if pr.delay_s is not None else None
    if i == 0 and est is not None:
        est = max(sched, est)
    return i, {"sched": sched, "est": est, "basis": basis_rest if pr.delay_s is not None else "schedule", "passed": False}


def _vehicle(v: sqlite3.Row, extra: dict | None = None) -> dict:
    out = {"id": v["vehicle_id"], "ts": v["ts"], "lat": v["lat"], "lon": v["lon"]}
    if v["bearing"] is not None:
        out["bearing"] = v["bearing"]
    if v["speed"] is not None:
        out["speed"] = v["speed"]
    return {**out, **(extra or {})}


def place(leg: Leg, trip: Trip, v: sqlite3.Row, pr: Progress, origin: int, now: int, names: dict) -> dict | None:
    """The trip's entry on its leg, or None if it's past the corridor or not due soon."""
    if pr.next_i >= len(trip.stops):
        return None
    next_stop = trip.stops[pr.next_i]
    s = leg.station_seq.get(next_stop.stop_id)
    if s is None or s > leg.to["seq"]:
        return None
    rest = "extrapolated" if pr.basis == "realtime" else pr.basis
    _, at_from = _eta(trip, leg, leg.frm, pr, origin, rest)
    _, at_to = _eta(trip, leg, leg.to, pr, origin, rest)
    if s > leg.frm["seq"]:
        status, stops_away = "in_corridor", leg.to["seq"] - s
    else:
        stops_away = leg.frm["seq"] - s
        due = at_from["est"] - now if at_from and at_from["est"] is not None else None
        if due is not None and due <= APPROACH_S or due is None and stops_away <= APPROACH_STOPS:
            status = "approaching"
        elif due is not None and due <= SCHEDULED_S:
            status = "scheduled"
        else:
            return None
    station = next((sid for sid, q in ((leg.frm["station_id"], leg.frm["seq"]), (leg.to["station_id"], leg.to["seq"])) if q == s), None)
    return {
        "trip_id": trip.trip_id, "block_id": trip.block_id, "status": status,
        "vehicle": _vehicle(v, {
            "next_stop": {"stop_id": next_stop.stop_id, "seq": s, "name": names.get(next_stop.stop_id),
                          **({"station_id": station} if station else {})},
            "delay_s": pr.delay_s}),
        "stops_away": stops_away, "at_from": at_from, "at_to": at_to,
    }


def block_entries(static: Static, trip: Trip, v: sqlite3.Row, pr: Progress, sdate: date, origin: int,
                  now: int, taken: set) -> list[tuple[Leg, dict]]:
    """The vehicle's later trips in its block that run on a leg and are due within SCHEDULED_S.
    Each later trip starts at its scheduled time or when the one before it ends, if that's later."""
    if trip.block_id is None:
        return []
    order = static.block(sdate, trip.block_id)
    after = [t for _, t in order[next((i for i, (_, t) in enumerate(order) if t == trip.trip_id), len(order)) + 1:]]
    end = origin + trip.end_s + (pr.delay_s or 0)
    out = []
    for trip_id in after:
        nxt = static.trip(trip_id)
        if nxt is None:
            continue
        start = max(origin + nxt.start_s, end)
        shift = start - (origin + nxt.start_s)
        if start - now > SCHEDULED_S:
            break
        end = origin + nxt.end_s + shift
        leg = static.legs.get((nxt.route_id, nxt.direction_id))
        if leg is None or trip_id in taken:
            continue
        pr_next = Progress(0, shift, "block")
        _, at_from = _eta(nxt, leg, leg.frm, pr_next, origin, "block")
        _, at_to = _eta(nxt, leg, leg.to, pr_next, origin, "block")
        if at_from is None or at_from["est"] - now > SCHEDULED_S:
            continue
        taken.add(trip_id)
        out.append((leg, {
            "trip_id": trip_id, "block_id": nxt.block_id, "status": "scheduled",
            "vehicle": _vehicle(v, {"on_trip": trip.trip_id}),
            "stops_away": None, "at_from": at_from, "at_to": at_to,
        }))
    return out


def snapshot(static: Static, live: sqlite3.Connection, now: int, source: str) -> dict | None:
    """The uta-tracker/1 body, or None when the collector hasn't polled successfully lately."""
    ok = live.execute("SELECT ts, feed_ts FROM last_poll WHERE kind = 'ok'").fetchone()
    if ok is None or now - ok["ts"] > POLL_MAX_AGE_S:
        return None
    vehicles = live.execute("SELECT * FROM vehicle_state WHERE ts >= ?", (now - db.LIVE_MAX_AGE_S,)).fetchall()
    has_preds = live.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'stop_predictions'").fetchone() is not None
    names = {}
    per_leg: dict[str, list] = {leg.id: [] for leg in static.legs.values()}
    taken: set[str] = set()
    claimed = {v["trip_id"] for v in vehicles}
    current = []
    for v in vehicles:
        trip = static.trip(v["trip_id"]) if v["trip_id"] else None
        if trip is None:
            continue
        sdate, origin = trip_origin(trip, now)
        preds = live.execute(
            "SELECT stop_sequence, arr FROM stop_predictions WHERE trip_id = ?", (trip.trip_id,)).fetchall() if has_preds else []
        pr = progress(trip, v, preds, now, origin)
        named = trip.trip_id
        trip, pr = reassign(static, trip, v, pr, sdate, origin, now, claimed)
        current.append((v, trip, pr, sdate, origin, named))
    stop_ids = {s.stop_id for _, trip, *_ in current for s in trip.stops}
    if stop_ids:
        names = dict(static.conn.execute(
            f"SELECT stop_id, stop_name FROM stops WHERE stop_id IN ({','.join('?' * len(stop_ids))})", sorted(stop_ids)))
    # the trips vehicles are running first, so a block copy never displaces one
    for v, trip, pr, sdate, origin, named in current:
        leg = static.legs.get((trip.route_id, trip.direction_id))
        if leg is not None and (entry := place(leg, trip, v, pr, origin, now, names)) is not None:
            if named != trip.trip_id:
                entry["feed_trip_id"] = named       # what the feeds still say it runs
            per_leg[leg.id].append(entry)
            taken.add(trip.trip_id)
    for v, trip, pr, sdate, origin, _ in current:
        for leg, entry in block_entries(static, trip, v, pr, sdate, origin, now, taken):
            per_leg[leg.id].append(entry)

    def when(e):
        at = e["at_to"] if e["status"] == "in_corridor" else e["at_from"]
        return (at or {}).get("est") or (at or {}).get("sched") or 0

    corridors = []
    for leg in sorted(static.legs.values(), key=lambda l: l.id):
        corridors.append({
            "id": leg.id, "route": leg.route, "direction_id": leg.direction_id, "headsign": leg.headsign,
            "from": leg.frm, "to": leg.to, "trips": sorted(per_leg[leg.id], key=when),
        })
    return {
        "schema": SCHEMA, "source": source, "generated_at": now,
        "feed_ts": ok["feed_ts"], "vehicle_feed_ts": max((v["ts"] for v in vehicles), default=None),
        "expires_at": now + EXPIRES_S, "corridors": corridors,
    }


class Poster:
    """POSTs snapshots; a failure is logged and dropped (the next one is 10 s away)."""

    def __init__(self, url: str, token: str):
        self.url = url
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT})

    def post(self, body: dict) -> int | None:
        try:
            resp = self.session.post(self.url, json=body, timeout=POST_TIMEOUT_S)
        except requests.RequestException as exc:
            log.warning("post failed: %s", exc)
            return None
        if resp.status_code in (401, 403, 422):     # won't fix itself: token or payload
            log.error("post rejected: %d %s", resp.status_code, resp.text[:300])
        elif not resp.ok:
            log.warning("post: %d %s", resp.status_code, resp.text[:200])
        return resp.status_code


def run(db_path: str | None, config_path: str, dry_run: bool = False, stop_flag=None) -> None:
    cfg = load_config(config_path)
    source = cfg.get("source") or os.uname().nodename
    poster = None
    if not dry_run:
        token = os.environ.get(cfg.get("token_env", "UTA_TOKEN"))
        if not token:
            raise SystemExit(f"${cfg.get('token_env', 'UTA_TOKEN')} is not set")
        poster = Poster(cfg["endpoint"], token)
    conn = db.connect(db_path, readonly=True)
    static = Static(conn, cfg["corridor"])
    log.info("legs: %s", ", ".join(f"{l.id} {l.frm['name']} -> {l.to['name']}" for l in static.legs.values()))
    live, last = None, None
    while stop_flag is None or not stop_flag.is_set():
        try:
            if db.get_meta(conn, "gtfs_feed_version") != static.feed_version:
                static = Static(conn, cfg["corridor"])
                log.info("timetable changed: %s", static.feed_version)
            live = live or db.connect_live(db_path, readonly=True)
            ok = live.execute("SELECT ts FROM last_poll WHERE kind = 'ok'").fetchone() if live else None
            if ok is not None and ok["ts"] != last:
                last = ok["ts"]
                now = int(time.time())
                body = snapshot(static, live, now, source)
                if body is not None:
                    n = sum(len(c["trips"]) for c in body["corridors"])
                    if poster is None:
                        print(json.dumps(body), flush=True)
                    else:
                        code = poster.post(body)
                        log.info("posted %d trips: %s", n, code)
        except sqlite3.Error as exc:     # live database replaced (collector restart) or busy
            log.warning("live read failed: %s", exc)
            live = None
        (stop_flag.wait if stop_flag is not None else time.sleep)(CHECK_EVERY_S)
