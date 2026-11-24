> Stale since 2026-11-24. Current: [2026-11-17-1500-insights-rollup-cube](../adr/2026-11-17-1500-insights-rollup-cube.md).

# Plan: per-day rollup cube for the insights aggregates

**Status:** implemented in 2.2.0–2.2.6 ([ADR](../adr/2026-11-17-1500-insights-rollup-cube.md), [changelog](../changelog/2026-11-17-1500-insights-rollup-cube.md)); C4–C7 landed as one commit. Deployed to the collector 2026-11-18 01:27 MST. **Measurements taken 2026-11-17** on a consistent snapshot of
`data/uta.db`: 937 MB (+189 MB WAL), **58 service days**, 10,698,832 rows in `visits` (+78,930 staged in
`visits_new`), **8,546,708 observed visits with a delay**, 86 route keys, 5,315 stop keys, 3,292
stations. Representative complete day 20773 carries 177,181 delay samples. Timings are warm-cache with
the collector running; re-measure before quoting absolutes, but the compression ratios and the grain
conclusions are stable.

## Context

The Network page's default scope is **the whole span of collected data** (`insights.py:236-240`), and
`network_summary` (`insights.py:305-418`) answers it by appending every observed delay into six Python
lists in one loop (`all_delays`, `by_mode`, `by_mode_hour` ×2, `by_route`, `by_route_hour`,
`by_station`; lines 309-340).

Symptoms, measured 2026-10-29/31 at 44 days — not re-measured since, because reproducing them means
re-wedging the server: one day was fine (3.3 s, ~30 MB); seven days in one request cost 2.46 GB; the
full-span default **did not complete in 10 minutes**, at ~2.5 cores and 3.8 GB. Combined with uvicorn
not cancelling sync endpoint work when a client disconnects, this is what wedged `serve` for three weeks
behind a public Tailscale Funnel: scanner traffic triggered the most expensive request available,
abandoned it, and the server kept grinding until all 40 threadpool workers were held by work nobody was
waiting for. (Funnel has since been closed and `serve` restarted; as of 2026-11-17 it has run **18 days
at 422 MB**, so that half is contained.)

The decisive measurement: **SQLite does every one of these groupings over the whole span in 12-15 s,
with no extra storage and no memory.** The cost was never reading the rows — it is aggregating them in
Python. So the cube's job is to shave 13 s scans down to milliseconds, not to make the work possible.

`delay` is an integer, and across all 8.55 M observed samples there are only **2,265 distinct values**
(range `[-1355, 1459]`), so a per-day histogram gives **exact** quantiles. Re-verified 2026-11-17
against a full sort of all 8,546,708 values:

```
from cube:  1232 ms   n=8546708 otp=0.8747487336644706 median=63.0 p10=-19.0 p90=308.0
full sort:  7099 ms   n=8546708 otp=0.8747487336644706 median=63.0 p10=-19.0 p90=308.0
                      -> EXACT MATCH on all seven delay_stats outputs
```

Python values materialised drop from 8,546,708 to 2,265.

**Intended outcome:** the default view answers well under a second with flat memory, every number
byte-identical to today, `visits` untouched as the source of truth.

Related: the full-span default also disagrees with the frontend, where `Network.svelte:46` renders a
"Latest day →" link built from `{from: null, to: null}` — the UI means "latest day", the backend reads
absent dates as "everything". That is a separate, much cheaper fix and is **not** part of this plan.

## Measured grain comparison

`ratio` is delay samples per cube row on day 20773; `rows` and `MB` are from actually building each
table over all 58 days (`dbstat`), not extrapolated.

**Chosen:**

| grain | rows/day | ratio | rows | MB | merge-all |
|---|---|---|---|---|---|
| `(hour, route)` counts | 1,405 | **126:1** | 69,624 | **2.1** | 53 ms |
| `(route, trip)` + hour mask | 5,613 | **32:1** | 267,028 | **4.7** | 108 ms |
| `(hour, mode, delay)` | 20,306 | 8.7:1 | 1,076,348 | 17.6 | 854 ms |
| `(route, delay)` | 33,767 | 5.2:1 | 1,716,087 | 26.0 | 1,097 ms |

**Rejected — they barely compress, so they cost storage without buying speed:**

| grain | rows/day | ratio | rows | MB | merge-all |
|---|---|---|---|---|---|
| `(hour, route, delay)` | 124,711 | 1.40:1 | 6,085,723 | 101.8 | 4.59 s |
| `(stop, delay)` | 154,028 | 1.14:1 | 7,514,955 | 115.2 | 6.47 s |
| `(hour, stop, delay)` | 175,458 | **1.01:1** | 8,470,670 | 148.0 | 8.04 s |

**Same aggregations on the fly over the whole span, no cube at all:**

| query | time | rows |
|---|---|---|
| `GROUP BY route, hour` + early/late sums | 13.22 s | 1,443 |
| `GROUP BY route, delay` | 12.73 s | 86,396 |
| `GROUP BY route, delay` with `arr` in 07:00-09:00 | **2.83 s** | 52,770 |
| `GROUP BY route, hour, delay` | 14.26 s | 785,032 |
| `GROUP BY stop, delay` | 12.20 s | 2,007,225 |
| `GROUP BY station, delay` (joined) | 15.21 s | 1,488,789 |

Two grains fall out on these numbers. A **station cube** is the clearest: `(hour, stop, delay)` is
1.01:1, a verbatim re-encoding of the delay column — 148 MB to take the station read from 12.20 s to
8.04 s. And an **hour column on the route tally** costs 101.8 MB instead of 26.0 MB *and* merges slower
(4.59 s vs 1.10 s), to replace a 2.83 s scan that only ever runs when an hour filter has already
narrowed it.

## Decided scope

**No station cube.** The station map instead reads `GROUP BY stop, delay` over `visits_all` (12.20 s, no
Python materialisation) and folds stops to stations via `ref.station_of_stop`. `network_summary` still
ends up with **zero** `ins.day()` calls, so the memory problem is solved, not merely reduced — the
remaining station cost is CPU in SQLite, which `Scope.key()` memoisation (C9) then amortises.

## The tables

Append to `db.SCHEMA` after the `visits_new` block (`src/uta/db.py:265-269`). **No `SCHEMA_VERSION`
bump** — `db.init` runs `executescript(SCHEMA)` with `CREATE TABLE IF NOT EXISTS` on every start
(`db.py:480`). Versioning follows the `gtfs_static.DERIVE_VERSION` rebuild pattern
(`gtfs_static.py:140-142`, `:181-189`), so there is no backup+VACUUM cycle. All day-leading and
`WITHOUT ROWID` for the same reason `visits` is
([2026-10-06-0040-visits-clustered-on-day](../adr/2026-10-06-0040-visits-clustered-on-day.md)): a
whole-day rebuild rewrites one contiguous run instead of entering every group.

**50.4 MB total at 58 days = 0.87 MB/day**, against 7.2 MB/day for `visits` — about 12% of what history
already costs.

```sql
CREATE TABLE IF NOT EXISTS cube_route_hour (      -- 2.1 MB, 126:1. The workhorse.
    day INTEGER NOT NULL, hour INTEGER NOT NULL, route INTEGER NOT NULL,
    n_visits INTEGER NOT NULL,    -- DayFacts.recorded (health)
    n_observed INTEGER NOT NULL,  -- DayFacts.obs_count (health)
    n INTEGER NOT NULL,           -- observed with arr and delay: the delay sample
    early INTEGER NOT NULL, late INTEGER NOT NULL,
    dwell_sum INTEGER NOT NULL, dwell_n INTEGER NOT NULL,
    PRIMARY KEY (day, hour, route)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS cube_mode_delay (      -- 17.6 MB. Only table with hour AND a histogram.
    day INTEGER NOT NULL, hour INTEGER NOT NULL, mode INTEGER NOT NULL,
    delay INTEGER NOT NULL, n INTEGER NOT NULL,
    PRIMARY KEY (day, hour, mode, delay)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS cube_route_delay (     -- 26.0 MB. No hour column, deliberately.
    day INTEGER NOT NULL, route INTEGER NOT NULL, delay INTEGER NOT NULL, n INTEGER NOT NULL,
    PRIMARY KEY (day, route, delay)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS cube_trip (            -- 4.7 MB. hours = bitmask of hours with a sample.
    day INTEGER NOT NULL, route INTEGER NOT NULL, trip INTEGER NOT NULL,
    hours INTEGER NOT NULL,
    PRIMARY KEY (day, route, trip)) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS cube_days (            -- bookkeeping / staleness marker
    day INTEGER PRIMARY KEY, version INTEGER NOT NULL,
    n_visits INTEGER NOT NULL,    -- day_stats.n_visits when built
    mode_hash TEXT NOT NULL,      -- hash of {route_id: mode}
    built_at INTEGER);
```

Grain rationale:

- `cube_route_hour` serves — exactly, under every filter axis — the KPI counts, `modes[]`,
  `mode_hour[].n/otp`, `routes[].n/otp/early/late`, `routes[].spark` (the **biggest** grouping in the
  current loop, needing only `otp`, `insights.py:352`), the `hours` list, `dwell_mean`, and `health`'s
  per-route counters (`insights.py:1027-1030`). It replaces a 13.22 s scan with a **53 ms** read.
- `cube_mode_delay` → `mode_hour[].median`; summing over hours gives `modes[]` quantiles, over modes the
  KPI quantiles and the `("all", h)` pseudo-mode (`insights.py:331`). 14.26 s → **854 ms**.
- `cube_route_delay` → `routes[].median/p10/p90`. 12.73 s → **1,097 ms**. With an hour filter set, fall
  back to `GROUP BY route, delay` over `visits_all` with `arr` bounds (2.83 s) rather than pay 76 MB for
  an hour column that also merges slower.
- `cube_trip` is a bitmask because `trips` is `len({(day, trip)})` over the *hour-filtered* set
  (`insights.py:337`) and so is **not** summable over hours — a trip spanning 08:59→09:01 counts once
  for `8-9`, once for `9-10`, once for `0-30`. Query as `COUNT(*) WHERE (hours & :mask) <> 0`; the
  `visits_new` top-up uses `UNION`, not `UNION ALL`, to dedupe exactly as the Python set does.

## Maintenance — new `src/uta/cube.py`

Modelled on `gtfs_static.py`'s derive pair. `CUBE_VERSION = 1`; `rebuild_day`, `stale_days`,
`current_days`, `refresh`, `refresh_stale`, `mode_hash`, `status`, and a shared `_select(src, table)`
fragment builder used by **both** the write path and the read top-up, so the two cannot disagree.

- **Whole-day recompute, never deltas.** `upsert_rows` can *update* an existing visit when it returns to
  the feed (`history.py:163-184`), so a delta would need the old row's delay. `DELETE` plus four
  `INSERT..SELECT ... WHERE day = ?` is idempotent and costs **~1.2 s/day** across all four tables
  (58-day full build: 71.3 s). `cube_route_hour` is the bulk of it at ~0.5 s/day, because it is the one
  table that must also count rows *outside* the observed window for `health`.
- **Hook into `History.merge_staged()`** (`history.py:146-157`). `dirty_days` is cleared by
  `refresh_day_stats()` (`history.py:211`), so capture it first and run the cube after, so
  `day_stats.n_visits` is already current:

  ```python
  rows = ...; self.upsert_rows(rows)
  self.conn.execute("DELETE FROM visits_new")
  days = sorted(self.dirty_days)
  self.refresh_day_stats()
  cube.refresh(self.conn, days)
  ```

  This sits inside the single transaction `collector.merge` opens (`collector.py:411-412`), so cube rows,
  `visits`, `trip_days`, `day_stats` and the `visits_new` delete all commit or all roll back together —
  and inside the test fixture's transaction (`tests/test_pipeline.py:115-116`), so `Feeder.flush` builds
  the cube for free. A 6 h merge touches 1-2 days, so it lengthens the merge transaction by ~1-2.5 s.
- **Crash safety without `dirty_days`**, which is in-memory (`history.py:104`) and lost on restart:
  staleness is a *data* comparison, never a remembered set — `cube_days` missing, or `version`,
  `mode_hash` or `n_visits` disagreeing with `day_stats`. 58 rows, O(1) per day. Copying `n_visits` from
  `day_stats` rather than counting `visits` also makes the `test_default_scope_is_the_whole_span` trap
  (`tests/test_insights.py:144-152`: a `day_stats` row with no backing visits) converge to a cube row
  with zero detail rows, contributing nothing — which is what the loop does today.
- **Backfill without blocking polling.** `cube.refresh_stale(conn, limit=2)` at startup after
  `gtfs_static.derive_if_stale` (`collector.py:419`) so today and yesterday work immediately; then one
  day per poll beside the `sealed` job (`collector.py:443-446`) — **not** inside the
  `for name, every, job` block at `:437-442`, which `break`s after one job and would starve merges.
  At one day per 10 s poll, **58 days warm in ~10 minutes** with no missed polls, one transaction per
  day so a restart resumes. During warm-up the read path falls back to detail rows, so numbers stay
  right throughout, just slower. Run `ANALYZE` once the backfill drains (`db.py:487-490` precedent, and
  an existing TODO item).
- **GTFS re-import** does not invalidate `visits` (`trip_dim` carries `feed_version`), and three of the
  four tables are keyed on feed-independent keys. The exception is `cube_mode_delay.mode`, derived from
  the current `routes` table via `insights.mode_of` (`insights.py:44-49`) — hence `cube_days.mode_hash`.
  It changes only when a route's `route_type`/`route_short_name` changes or a new `route_id` appears.
- **Only the collector writes.** `cube.py` gets no caller in `server.py`; `create_app` passes
  `allow_migrate=False` (`server.py:29-31`). A server pointed at a stale snapshot takes the slow path, so
  surface `cube.status` in `/api/status` rather than just being mysteriously slow.

## Read path — `network_summary`

New pure helpers beside `q`/`delay_stats` (`insights.py:64-83`): **`q_hist(vals, counts, p)`** and
**`delay_stats_hist(vals, counts)`**.

Identity details that are byte-visible in the JSON:

- `q` returns a **float** even when `k` is integral (`median == 100` asserts as `100.0`). Use `q`'s own
  expression in the same order, not an algebraic rearrangement.
- `delay_stats` emits keys in the order `n, otp, early, late, median, p10, p90` (`insights.py:82-83`);
  `routes[]` does `{**s}` and `mode_hour` filters to `("n","median","otp")`, preserving source order.
- Wrap every SQL aggregate in `COALESCE(SUM(x), 0)` so an empty group never yields `None` and SQLite
  never promotes to REAL.

Split `sc.days` into cubed days (read cube tables, then top up from `visits_new` — the same
"rollup + staging top-up" shape as `insights.days_with_data()` at `:224-231` and `/api/status` at
`server.py:62-74`) and uncubed days (read `visits_all` with the same `_select` text). Hour predicates:
`hour BETWEEN :h0 AND :h1 - 1` on cube tables, `arr >= :h0*3600 AND arr < :h1*3600` on detail tables,
which also dodges SQLite's `/` truncating toward zero where Python's `//` floors.

**Two ordering hazards to fix first, in their own commit**, so "identical output" has a deterministic
target: `routes.sort` (`insights.py:356`) is stable, so equal-`otp` routes currently emerge in
first-appearance order, and `stations` in `by_station` insertion order. Add explicit tiebreaks
(`route_id`; `s["id"]`). Also clamp `h0`/`h1` to `0..31` in `Insights.scope` (`:245-247` accepts up to
`99-99`) so `cube_trip`'s bitmask is total. Neither changes current output — nothing in
`web/src/pages/Network.svelte` depends on either ordering.

## Commits — smallest and independently valuable first

Branch from 2.1.1 → minor bump. Each commit verified with `pytest`, `npm --prefix web run check`,
`npm --prefix web run build`; version synced in `pyproject.toml`, `flake.nix`, `web/package.json`, and
`npmDepsHash` refreshed after `npm --prefix web install --package-lock-only`.

| # | ver | commit | revert cost |
|---|---|---|---|
| C1 | 2.2.0 | Deterministic route/station ordering; clamp scope hours to 0..31 | 4 lines |
| C2 | 2.2.1 | Drop the two `ins.day()` sites that never needed facts: `insights.py:370` → `days.origin` lookup; `station_view` (`:687-692`) → indexed `visits_all` query. **Large win alone** — the station page stops scanning every `DayFacts` row of every day in scope | trivial, no new tables |
| C3 | 2.2.2 | `src/uta/cube.py` + DDL + `merge_staged` hook + backfill. **No readers.** | drop 5 tables, revert 2 hooks |
| C4 | 2.2.3 | `q_hist` + `delay_stats_hist`, no callers | pure addition |
| C5 | 2.2.4 | `network_summary` reads counts/trips/dwell/hours/sparkline from the cube; quantiles and stations still one `ins.day()` pass. Old body kept as `_network_summary_scan`; the equality test lands here | one function body |
| C6 | 2.2.5 | Quantiles from the cube, including the hour-filter scan fallback | one function body |
| C7 | 2.2.6 | `stations` from `GROUP BY stop, delay`; `network_summary` no longer calls `ins.day()` | one function body |
| C8 | 2.2.7 | `health` reads `cube_route_hour`; `ins.day()` now unused → delete `DayFacts`, `read_day`, `Insights.day`, `CACHE_DAYS`, `LIVE_TTL_S`, `_finished`; rewrite the `insights.py:1-11` docstring | re-add deleted code — do last |
| C9 | 2.2.8 | Memoise the response on `Scope.key()` (`insights.py:263`, **currently dead code** with zero call sites) via `Insights.memo` (`:211-220`); bound the LRU | one wrapper |
| C10 | 2.2.9 | `cube.status` in `/api/status`; ADR + changelog + `docs/TODO.md:26` + `docs/INDEX.md` | docs |

C1 and C2 are worth landing even if the rest is dropped.

## Verification

Reuse `conn`, `loop_conn`, `Feeder`, `trip_update_feed`, `at`, `live_dir` from `tests/test_pipeline.py`
(no `conftest.py`; `pythonpath=["src"]`, `testpaths=["tests"]` in `pyproject.toml:19-21`).
`Feeder.flush(ts)` merges; `Feeder._apply([], ts)` stages without merging — that pair is the
merged/staged control the top-up needs.

**New fixture the suite lacks:** `ride_two_days(conn)`. `ride_t1` only rides 2026-09-21, so cross-day
additivity is never exercised. Ride `T1` Monday and `T4` (scheduled 25:00, `test_pipeline.py:34`) on the
Saturday service day — also covering hours past 24 and the bitmask.

**Centrepiece, new `tests/test_cube.py`** — full `dict` equality, which covers every key, float type,
list and key order at once:

```python
SCOPES = [{}, {"to": "2026-09-21"}, {"h": "0-30"}, {"h": "8-9"}, {"h": "9-10"},
          {"modes": "bus"}, {"modes": "rail"}, {"dows": "0"},
          {"from": "2026-09-21", "to": "2026-09-26"}]
assert insights.network_summary(ins, sc) == insights._network_summary_scan(ins, sc)
```

Run that grid in **three** database states: cube built (the fast path); cube tables emptied (proves the
detail fallback — backfill warm-up and stale snapshots); ridden again with `_apply([], ts)` and no
`flush` (proves the `visits_new` top-up and the `UNION` dedupe when a trip has both merged and staged
visits).

Plus `test_cube_rows_match_a_python_scan`, `test_cube_is_rebuilt_when_a_day_changes` (the
returning-visit upsert path — this is what proves whole-day recompute beats deltas),
`test_stale_cube_is_rebuilt` (mirrors `test_pipeline.py:262-268`),
`test_a_failed_cube_build_rolls_the_merge_back`, `test_backfill_is_incremental`,
`test_trips_bitmask_counts_a_trip_once_across_hours`, and an added equality assertion inside the
existing `test_default_scope_is_the_whole_span` to pin the trap as a regression test.

Every existing assertion stays unedited — they are the regression net: `tests/test_insights.py:27-29`,
`:36-48`, `:104-111`, `:138-142`, `:144-152`.

**Real-data check.** The synthetic feed has 2 routes and 4 stops; only the real database proves exactness
at scale. Run a script under `nix develop -c` against a **copy** of `data/uta.db` — never the original,
per `CLAUDE.md` — asserting `json.dumps` equality of cube vs scan for the default scope and several
filtered ones, recording times and
`SELECT name, SUM(pgsize) FROM dbstat WHERE name LIKE 'cube_%' GROUP BY name`. File the output in
`docs/analysis-artifacts/`. The 2026-11-17 snapshot used for the numbers above is at
`~/.cache/uta-rollup-probe/uta-nov.db`.

Also watch `data/uta.db-wal` across the first post-deploy merge. The cube writes ~0.9 MB of rows per
rebuilt day, but page-level write amplification is the thing the v4 ADR cared about, so measure rather
than assume. Note the live WAL is already 189 MB (41 MB on 2026-10-29) — worth understanding on its own,
separately from this work.

## Known limitation, to be recorded in the ADR

This does **not** make the page O(1) in history. Cube reads grow linearly with the number of days.
Extrapolating the 58-day measurements to a year (×6.3):

| read | at 58 days | projected at 365 days |
|---|---|---|
| counts (route × hour) | 53 ms | ~0.3 s |
| mode × hour histogram | 854 ms | ~5.4 s |
| route histogram | 1,097 ms | ~6.9 s |
| station scan (not cubed) | 12.20 s | ~77 s |

C9's memo makes that a per-process-per-scope cost rather than a per-request one. The "constant-time
however much history there is" property (`server.py:62-74`) holds for `/api/status`, not for
`/api/insights/network`. True constant time needs a second-level all-time rollup, deliberately omitted
here because it serves exactly one scope and the date picker defeats it. **The station scan is the line
item that will force that decision first.**

## Deliberately not in this work

No blob histograms (SQLite cannot `SUM` inside a blob, which returns the merge to Python — the very
problem being solved, despite the `gps_blocks` precedent at `db.py:252-260`). No bucketed delays
anywhere — exactness is the point, and it is free given integer delays. No station or stop cube (1.01:1,
148 MB to save 4 s; measured and rejected). No hour column on `cube_route_delay` (101.8 MB vs 26.0 MB,
and it merges *slower*: 4.59 s vs 1.10 s). No `SCHEMA_VERSION` bump, migration, or backup+VACUUM cycle.
No SQL window functions for order statistics (measured 2026-10-31 at 13.6 s — slower than grouping and
folding in Python). No change to `MERGE_EVERY_S` and no day-boundary or shutdown merge trigger — the
`visits_new` top-up makes the 6 h staging window invisible. Not folding
`service`/`scheduled_trips`/`fleet_curve` (`insights.py:366-400`, ~3-4 s measured 2026-10-31 — the
largest remaining cost once this lands; grain `(day, route, h_start)`, since the filter at `:386` uses
the trip's start hour). Not dropping `visits_new`. No changes to `route_day`, `trip_view`,
`vehicle_view`, `vehicles_on_day`, `analytics.segment`, or anything in `web/` — outputs are identical by
construction, so there is no frontend change at all.
