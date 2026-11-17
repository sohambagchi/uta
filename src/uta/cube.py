"""Per-day rollups ("the cube") of stop visits, for the network and data-health pages.

visits stays the source of truth. A service day's rollup rows are recomputed whole from that
day's merged visits, never patched with deltas: a visit that returns to the feed is updated
in place (History.upsert_rows), so a delta would need the old row. A day's rollup is current
while its cube_days row matches day_stats, CUBE_VERSION and the route modes it was built
with; readers take current days from the rollup plus a top-up from visits_new, and any other
day from detail rows, so a missing or stale day is slower, never wrong.

Delays are integers (a few thousand distinct values), so the delay histograms give exact
quantiles. Grains and what each one serves: docs/adr/2026-11-17-1500-insights-rollup-cube.md.

Only the collector writes: inside the merge transaction (History.merge_staged) and, for
days that are missing or stale, one day per poll in the background (refresh_stale).
"""

import hashlib
import json
import sqlite3
import time

from . import db, insights

CUBE_VERSION = 1
TABLES = ("cube_route_hour", "cube_mode_delay", "cube_route_delay", "cube_trip")
COLUMNS = {
    "cube_route_hour": "day, hour, route, n_visits, n_observed, n, early, late, dwell_sum, dwell_n",
    "cube_mode_delay": "day, hour, mode, delay, n",
    "cube_route_delay": "day, route, delay, n",
    "cube_trip": "day, route, trip, hours",
}
# cube_route_delay has no hour column: it holds the default scope's hours only, and serves
# only that scope (other hour ranges read detail rows).
ROUTE_DELAY_HOURS = (0, 30)
# cube_trip.hours has bits 0 .. MAX_HOUR - 1; Insights.scope clamps hours to MAX_HOUR.
MAX_HOUR = 31
# hour of a visit with no arrival time (unobserved; counted by health only)
NO_HOUR = -100

# Service-day hour of arr, floored like Python's // (SQLite's / truncates toward zero).
HOUR = (f"CASE WHEN arr IS NULL THEN {NO_HOUR} WHEN arr >= 0 THEN arr / 3600 "
        "ELSE -((3599 - arr) / 3600) END")
OBS = db.observed()
# a delay sample: what insights aggregates (observed, with an arrival and a delay)
SAMPLE = f"({OBS} AND delay IS NOT NULL AND arr IS NOT NULL)"


def ints(xs) -> str:
    """Integers inlined into SQL (keys and day numbers, never user text)."""
    return ",".join(str(int(x)) for x in xs)


def mode_map(conn: sqlite3.Connection) -> dict[int, int]:
    """route_keys.key -> index into insights.MODES, for keys whose route is in the current feed."""
    return {k: insights.MODES.index(insights.mode_of(rt, sn)) for k, rt, sn in conn.execute(
        "SELECT rk.key, r.route_type, r.route_short_name FROM route_keys rk JOIN routes r USING (route_id)")}


def mode_hash(mm: dict[int, int]) -> str:
    return hashlib.sha1(json.dumps(sorted(mm.items())).encode()).hexdigest()[:16]


def _mode_case(mm: dict[int, int]) -> str:
    if not mm:
        return "NULL"
    return "CASE route " + " ".join(f"WHEN {int(k)} THEN {int(m)}" for k, m in sorted(mm.items())) + " END"


def _select(src: str, table: str, where: str, mm: dict[int, int]) -> str:
    """SQL giving `table`'s rows (COLUMNS order) for the rows of src matching where.

    The one definition of every rollup: the writer runs it over visits, readers over
    visits_new (top-up) and visits_all (days without a current rollup)."""
    if table == "cube_route_hour":
        early, late = insights.EARLY_S, insights.LATE_S
        return f"""SELECT day, {HOUR} AS hour, route, COUNT(*) AS n_visits,
                          SUM(CASE WHEN {OBS} THEN 1 ELSE 0 END) AS n_observed,
                          SUM(CASE WHEN {SAMPLE} THEN 1 ELSE 0 END) AS n,
                          SUM(CASE WHEN {SAMPLE} AND delay < {early} THEN 1 ELSE 0 END) AS early,
                          SUM(CASE WHEN {SAMPLE} AND delay > {late} THEN 1 ELSE 0 END) AS late,
                          SUM(CASE WHEN {SAMPLE} AND dwell >= 0 THEN dwell ELSE 0 END) AS dwell_sum,
                          SUM(CASE WHEN {SAMPLE} AND dwell >= 0 THEN 1 ELSE 0 END) AS dwell_n
                   FROM {src} WHERE {where} GROUP BY day, hour, route"""
    if table == "cube_mode_delay":
        return f"""SELECT day, hour, mode, delay, COUNT(*) AS n FROM (
                       SELECT day, {HOUR} AS hour, {_mode_case(mm)} AS mode, delay
                       FROM {src} WHERE ({where}) AND {SAMPLE})
                   WHERE mode IS NOT NULL GROUP BY day, hour, mode, delay"""
    if table == "cube_route_delay":
        h0, h1 = ROUTE_DELAY_HOURS
        return f"""SELECT day, route, delay, COUNT(*) AS n FROM {src}
                   WHERE ({where}) AND {SAMPLE} AND arr >= {h0 * 3600} AND arr < {h1 * 3600}
                   GROUP BY day, route, delay"""
    if table == "cube_trip":
        # SUM of distinct powers of two is their bitwise OR
        return f"""SELECT day, route, trip,
                          SUM(DISTINCT CASE WHEN hour BETWEEN 0 AND {MAX_HOUR - 1} THEN 1 << hour ELSE 0 END) AS hours
                   FROM (SELECT day, route, trip, {HOUR} AS hour FROM {src} WHERE ({where}) AND {SAMPLE})
                   GROUP BY day, route, trip"""
    raise ValueError(table)


def source(table: str, cubed, uncubed, mm: dict[int, int]) -> str | None:
    """SQL giving `table`'s rows for the days in cubed (rollup plus staged top-up) and in
    uncubed (from detail rows); None when both are empty."""
    parts = []
    if cubed:
        w = f"day IN ({ints(cubed)})"
        parts += [f"SELECT {COLUMNS[table]} FROM {table} WHERE {w}", _select("visits_new", table, w, mm)]
    if uncubed:
        parts.append(_select("visits_all", table, f"day IN ({ints(uncubed)})", mm))
    return " UNION ALL ".join(parts) or None


# ---------------------------------------------------------------- maintenance

def rebuild_day(conn: sqlite3.Connection, day: int, mm: dict[int, int], mh: str) -> None:
    """Recompute one day's rollup from its merged visits. Runs in the caller's transaction."""
    for t in TABLES:
        conn.execute(f"DELETE FROM {t} WHERE day = ?", (day,))
        conn.execute(f"INSERT INTO {t} ({COLUMNS[t]}) {_select('visits', t, f'day = {int(day)}', mm)}")
    conn.execute("DELETE FROM cube_days WHERE day = ?", (day,))
    # copied from day_stats, which the caller has brought up to date with visits
    conn.execute("INSERT INTO cube_days (day, version, n_visits, n_observed, mode_hash, built_at) "
                 "SELECT day, ?, n_visits, n_observed, ?, ? FROM day_stats WHERE day = ?",
                 (CUBE_VERSION, mh, int(time.time()), day))


def refresh(conn: sqlite3.Connection, days) -> None:
    """Rebuild the rollup of these days (the merge's dirty days), in the caller's transaction."""
    if not days:
        return
    mm = mode_map(conn)
    mh = mode_hash(mm)
    for d in days:
        rebuild_day(conn, d, mm, mh)


def forget(conn: sqlite3.Connection, days) -> None:
    """Mark days stale (readers then use detail rows until the backfill rebuilds them)."""
    if days:
        conn.execute(f"DELETE FROM cube_days WHERE day IN ({ints(days)})")


_STALE = """FROM day_stats s LEFT JOIN cube_days c USING (day)
            WHERE c.day IS NULL OR c.version != ? OR c.mode_hash != ?
               OR c.n_visits IS NOT s.n_visits OR c.n_observed IS NOT s.n_observed"""


def stale_days(conn: sqlite3.Connection, mh: str | None = None) -> list[int]:
    """Days with history whose rollup is missing or out of date, newest first."""
    mh = mh or mode_hash(mode_map(conn))
    return [r[0] for r in conn.execute(f"SELECT s.day {_STALE} ORDER BY s.day DESC", (CUBE_VERSION, mh))]


def current_days(conn: sqlite3.Connection, days, mh: str) -> set[int]:
    """The days among `days` whose rollup is current."""
    if not days:
        return set()
    return {r[0] for r in conn.execute(
        f"""SELECT c.day FROM cube_days c JOIN day_stats s USING (day)
            WHERE c.day IN ({ints(days)}) AND c.version = ? AND c.mode_hash = ?
              AND c.n_visits IS s.n_visits AND c.n_observed IS s.n_observed""", (CUBE_VERSION, mh))}


def refresh_stale(conn: sqlite3.Connection, limit: int = 1) -> list[int]:
    """Rebuild up to `limit` stale days, newest first, one transaction each (a restart resumes)."""
    mm = mode_map(conn)
    mh = mode_hash(mm)
    days = stale_days(conn, mh)[:limit]
    for d in days:
        with conn:
            rebuild_day(conn, d, mm, mh)
    return days


def analyze(conn: sqlite3.Connection) -> None:
    """Planner statistics for the rollup tables (after a backfill drains)."""
    for t in TABLES:
        conn.execute(f"ANALYZE {t}")
    conn.commit()


def status(conn: sqlite3.Connection) -> dict:
    mh = mode_hash(mode_map(conn))
    days = conn.execute("SELECT COUNT(*) FROM day_stats").fetchone()[0]
    stale = conn.execute(f"SELECT COUNT(*) {_STALE}", (CUBE_VERSION, mh)).fetchone()[0]
    return {"version": CUBE_VERSION, "days": days, "current": days - stale, "stale": stale}
