# Per-day rollup for the network and health aggregates

**Status:** accepted. Plan and grain measurements: [2026-11-17-1333-insights-rollup-cube](../stale/2026-11-17-1333-insights-rollup-cube.md).

**Context:** `network_summary` read every observed visit of every day in scope into Python (`DayFacts`) and appended each delay to six lists. The default scope is the whole span, which at 44 days did not finish in 10 minutes under the server's thread pool and, with uvicorn not cancelling abandoned sync work, wedged `serve` for three weeks. SQLite does each of those groupings over the whole span in 12–15 s with no memory; the cost was materialising the rows in Python, not reading them. Delays are integers with ~2,265 distinct values, so a per-day histogram gives exact quantiles.

**Decision:**
- Four day-leading `WITHOUT ROWID` tables plus `cube_days` (`db.SCHEMA`, `cube.py`): `cube_route_hour` (counts, early/late, dwell; also every visit and observed visit, for health), `cube_mode_delay` (histogram per hour × mode), `cube_route_delay` (histogram per route, hours 0–30 only), `cube_trip` (hour bitmask per trip, because distinct trips don't sum over hours).
- **Whole-day recompute, never deltas**: a returning visit is updated in place, so a delta would need the old row. Rebuilt inside the merge transaction for the merge's days, and one stale day per poll in the background.
- **Staleness is data, not memory**: a day is current while `cube_days` matches `day_stats` (`n_visits`, `n_observed`), `CUBE_VERSION`, and a hash of the route → mode map. No `SCHEMA_VERSION` bump.
- **One definition** (`cube._select`) produces every rollup row, from `visits` for the writer, `visits_new` for the read top-up and `visits_all` for days without a current rollup. A missing or stale day is slower, never wrong.
- **Reads stay exact**: `q_hist` repeats `q()`'s arithmetic on the list a histogram stands for. Station medians and route quantiles under an hour filter are grouped from detail rows in SQL (no station cube: 1.01:1, 148 MB to save 4 s).
- **The rollup can't stop collection**: a rollup failure rolls the merge back, and the collector retries the merge without it, marking those days stale for the backfill.
- `DayFacts` and its LRU are deleted; network results for finished scopes are memoised (LRU of 64).

**Alternatives:** blob histograms (SQLite can't `SUM` inside a blob, which sends the merge back to Python); bucketed delays (inexact); an hour column on the route histogram (101.8 MB vs 26.0 MB, and merges slower); window functions for order statistics (13.6 s); a second-level all-time rollup (serves one scope; deferred).

**Consequences:**
- 2026-11-17 snapshot, 58 days: 48.5 MB, ~1.0 s per day to build. Whole-span network 51 s / 956 MB peak → 38 s / 321 MB, every response byte-identical to 2.2.0. The rest is the station grouping (CPU in SQLite) and the service tally, both outside the rollup.
- **Not O(1) in history**: rollup reads grow linearly with days, and the station grouping is the line item that forces the next decision (projected ~77 s at a year). The memo makes that a cost per process and scope, not per request.
- A merge transaction is ~1–2.5 s longer (1–2 days rebuilt).
- A server pointed at a stale snapshot reads detail rows; `/api/status` reports `rollup` so that slowness is visible.
