# Schema v4: visits clustered on day, not on route

**Status:** accepted

**Context:** `visits` is `WITHOUT ROWID` keyed `(route, stop, day, trip, seq)`, so rows live on disk grouped by `(route, stop)` with `day` third. A service day's visits are therefore not contiguous: they are smeared across the ~6,655 `(route, stop)` groups the network has. The collector stages finished visits in `visits_new` and merges them every 6 h (`MERGE_EVERY_S`), and that merge must enter *every* group, dirtying each group's tail page. Measured on the live database at 15 days (2,728,331 visits, 270 MB), merging one identical batch of 13,993 staged rows: **105.9 MB of WAL in 0.49 s** with the route-leading key, against **10.3 MB in 0.13 s** with a day-leading one. The cost is set by the group count, so it is a constant tax rather than something that grows with history ([2026-10-02-1644-migration-plan-at-12-days](../analysis-artifacts/2026-10-02-1644-migration-plan-at-12-days.md) measures it out to 96 days). Phase 2 of [multi-node hosting](2026-09-22-1159-multi-node-hosting.md) freezes the export format *and* the idempotent merge contract, which is exactly what changes here, so this goes first.

**Decision:**
- `visits` is keyed `(day, route, stop, trip, seq)` and `visits_at` is rebuilt as `(day, stop, arr)`. Both move together: the day-leading key paired with the old `(stop, day, arr)` index is a half-migrated state that measures far worse than either end.
- **The column order stays exactly as v3 left it.** `visits_all`, `analytics.segment` and `History.upsert_rows` read `visits` and `visits_new` positionally, so only the key order changed and no query or encoder needed rewriting. `merge_staged` now orders by `day` first so a batch lands as an append.
- Existing databases are re-clustered by `history.recluster_v3`, called from `db.migrate`: build the new table with `INSERT … SELECT … ORDER BY`, verify it reproduces the original row for row (`EXCEPT` both ways, plus a count), then drop the views that select from `visits`, drop the old table, rename, and rebuild the index. `db.init` recreates the views, VACUUMs, and now also checkpoints `TRUNCATE`, because a rewrite plus VACUUM otherwise leaves a WAL the size of the database.
- No `visits(day)` index: with `day` leading it would be redundant, and the measurements that put it in Phase 2 were wrong about the read path anyway.

**Alternatives:**
- **Keep v3 and add `visits(day)`:** rejected. It does not help the day read (SQLite skip-scans the key prefix instead, and the real index measured *slower* for 36 MB of space) and it does nothing about the merge.
- **Reorder the columns to match the key:** rejected. It would ripple through every positional `SELECT *`, the upsert's parameter order and the staging table, for no storage gain.
- **Merge per poll instead of every 6 h:** rejected earlier and still worse — it touches more pages in total.
- **Drop `visits_new` and the `visits_all` union now:** deferred. At ~10x less amplification the 6 h cadence stops earning its keep, but that is a separate measurement.

**Consequences:**
- A merge is an append, so the write cost no longer scales with how much of the network ran that day.
- The day read gets faster as a side effect: a contiguous run per day instead of a skip-scan over ~6,655 prefixes (67.6 ms vs ~196 ms raw).
- The segment query (`route = ? AND stop IN (…) AND day BETWEEN ? AND ?`) becomes a skip-scan over days — `SEARCH visits USING PRIMARY KEY (ANY(day) AND route=? AND stop=?)`, 0.2 ms at 15 days. It is bounded by the number of days, so re-measure it at a year of history.
- Migrating is a one-off stop of the collector. Measured end to end on a restored copy of the live database: **23.3 s**, including the pre-migration backup, the verified rewrite, VACUUM and the checkpoint. About three missed polls, which cannot be backfilled, so it belongs in the overnight gap when no trips are running.
- `visits_new` is untouched by the migration, so staged visits survive it and merge afterwards in the new order.
