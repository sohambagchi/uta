# TODO

Hosting ([2026-09-22-1159-multi-node-hosting](adr/2026-09-22-1159-multi-node-hosting.md)), in order.
Measurements at 12 days revised the plan: [2026-10-02-1644-migration-plan-at-12-days](analysis-artifacts/2026-10-02-1644-migration-plan-at-12-days.md).

- [ ] Phase 0: healthchecks.io ping from the collector; nightly zstd snapshot of the office DB to R2 (stopgap until the inbox)
- [ ] Phase 1: laptop collector (pinned service, linger, lid switch ignored, Wi-Fi power save off)
- [x] Phase 1.5: schema v4, `visits` re-clustered on `PK(day,route,stop,trip,seq)` with `visits_at` as `(day,stop,arr)` ([ADR](adr/2026-10-06-0040-visits-clustered-on-day.md), [changelog](changelog/2026-10-06-0040-schema-v4-day-clustered-visits.md)). The same 13,993-row merge: 10.3 MB of WAL in 0.13 s, against 105.9 MB in 0.49 s. **Deployed 2026-10-06 02:46**, three polls missed, data identical
- [ ] Phase 2: versioned export (natural ids, `polls.node`, idempotent merge with max `n_updates`), hourly upload to R2 inbox
- [ ] Phase 3: e2-micro merger + `serve`, rebuild-from-R2 script with a tested restore, named Cloudflare Tunnel, $1 budget alert
- [ ] Phase 4: frontend on Cloudflare Pages (configurable API base, CORS), cache rules for finished-day endpoints

Tracker ([ADR](adr/2026-11-21-1058-corridor-tracker.md)):

- [ ] Deploy: `install-tracker.sh`, then the collector for `stop_predictions`; compare a day of snapshots against GPS
- [ ] Once buckwheat serves estimates: check block-chained departures from Salt Lake Central (2, 220) against first sightings, and FrontRunner predictions against GPS station arrivals
- [ ] Second collector posts too (buckwheat keeps the newest `feed_ts`)

Other:

- [ ] Confirm the first post-migration merge writes ~10 MB rather than ~195 MB (6 h cadence, so the first one lands around 08:46 on 2026-10-06; `ls -l data/uta.db-wal` across it)
- [ ] Cap the FastAPI/anyio thread pool in `serve` (default 40). Bounds the per-thread SQLite connection `threading.local()` hands out at `server.py:36` — 82 fds on `uta.db` for 2 live threads, each with its own ~2 MB page cache
- [ ] Pin `M_MMAP_THRESHOLD` (128 KB) at `serve` startup via `ctypes.mallopt`: halves RSS retention at every pool size. Do **not** set `MALLOC_ARENA_MAX=2` — measured 2.3× worse than default
- [x] ~~Append to the live day's DayFacts incrementally~~: DayFacts removed in 2.2.4 ([ADR](adr/2026-11-17-1500-insights-rollup-cube.md)); no request holds a scope's visits in memory
- [ ] After those land, restart `serve` and watch RSS for a few days before sizing the GCP VM. Reproductions explain ~350 MB of the live process's 770 MB; the rest is unaccounted. Not a leak — Python's live block count is flat
- [ ] Run `ANALYZE` periodically, not only on GTFS import and after a rewriting migration (v4 added that): the segment query skip-scans days (`ANY(day)`), which degrades silently if stats go stale — measured 4.9 ms vs 0.2 ms with no stats at all
- [ ] Re-measure the segment query at a year of history: `ANY(day)` costs one seek per day in range (0.2 ms at 15 days), so it grows with history where the v3 key did not
- [ ] Now unblocked by v4: measure dropping `visits_new` and the `visits_all` union entirely (a merge is an append, so the 6 h cadence earns little, and history would stop being invisible for up to 6 h)
- [ ] Recheck the observed lead window against GPS after a day of 10 s polling
- [ ] Refine observed arrivals with GPS proximity to the stop; would recover the visits outside the lead window (kept since v3)
- [ ] Derive trip-origin departures from GPS (UTA's TripUpdates omit stop_sequence 1)
- [ ] Daily rollup tables if segment payloads get large (the insights aggregates have theirs since 2.2.2: [ADR](adr/2026-11-17-1500-insights-rollup-cube.md))
- [ ] Station delays on the Network page: the whole-span `GROUP BY stop, delay` is ~12–15 s of SQLite CPU at 58 days and grows linearly (~77 s at a year); decide on an all-time rollup or a cap before then
- [ ] Fold the service tally (`scheduled_trips`, `fleet_curve`, ~4.5 s over the whole span) into a `(day, route, h_start)` rollup
- [ ] Network page: absent dates mean "latest day" in the UI (`Network.svelte:46`) but the whole span in `Insights.scope`
- [ ] Buses crossed between two stops, same vs. other route: order of arrival times flips between shared stations (`visits_at`); a prototype took 29 ms for 73 stations
- [ ] Static `corridor` table (shared road between route directions, from `shapes`) for crossings where routes share road but not stops
- [ ] Vehicle continuity: vehicles on several routes, mid-trip swaps (`trip_vehicle`), observed vs. planned `block_id`
- [ ] Delete the old pre-migration backups (`data/uta.db.pre-v*.bak.zst`, and the `offsite-*` copy once it is offsite) once v4 has run cleanly for a while; `db.prune_backups` keeps the newest 3
- [ ] Explain the coverage shortfall on Data health: ~27% of scheduled stop visits outside outages are never recorded, beyond first stops
- [ ] Last stops show no realtime either (Red Line's last two stations, every bus bay at Murray Central): confirm in the feed and document next to the first-stop gap
- [ ] Calendar heatmap (day × hour) and before/after a timetable change, once there are weeks of history
