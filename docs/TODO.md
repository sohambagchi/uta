# TODO

Hosting ([2026-09-22-1159-multi-node-hosting](adr/2026-09-22-1159-multi-node-hosting.md)), in order.
Measurements at 12 days revised the plan: [2026-10-02-1644-migration-plan-at-12-days](analysis-artifacts/2026-10-02-1644-migration-plan-at-12-days.md).

- [ ] 1 Healthchecks.io ping from the collector; nightly zstd snapshot of the office DB to R2 (stopgap until the inbox)
- [ ] 2 Laptop collector (pinned service, linger, lid switch ignored, Wi-Fi power save off)
- [ ] 3 Versioned export (natural ids, `polls.node`, idempotent merge with max `n_updates`), hourly upload to R2 inbox
- [ ] 4 GCP e2-micro merger + `serve`, rebuild-from-R2 script with a tested restore, named Cloudflare Tunnel, $1 budget alert
- [ ] 5 Frontend on Cloudflare Pages (configurable API base, CORS), cache rules for finished-day endpoints

Office move (spore offline for several days):

- [ ] 1 Second collector on buckwheat or malt, seeded from a fresh spore snapshot (`deploy/install.sh --seed`), late evening so the seed-to-first-poll gap is empty; both collect until spore goes down
- [ ] 2 Tracker posts from one machine at a time: install it on the second machine (its own `source`) when spore goes down
- [ ] 3 On return: compare `polls` gaps in both databases. If the second machine has none outside spore's, its database is a superset: snapshot it, `restore` on spore, keep spore's old one beside it. Otherwise merge the overlap (needs the natural-id export)

Tracker ([ADR](adr/2026-11-21-1058-corridor-tracker.md)):

- [ ] 1 Deploy: tracker, then the collector for `stop_predictions`; compare a day of snapshots against GPS
- [ ] 2 Once buckwheat serves estimates: check block-chained departures from Salt Lake Central (2, 220) against first sightings, and FrontRunner predictions against GPS station arrivals
- [ ] 3 Second collector posts too (buckwheat keeps the newest `feed_ts`)

Other:

- [ ] 1 Confirm the first post-migration merge writes ~10 MB rather than ~195 MB (6 h cadence, so the first one lands around 08:46 on 2026-10-06; `ls -l data/uta.db-wal` across it)
- [ ] 2 Cap the FastAPI/anyio thread pool in `serve` (default 40). Bounds the per-thread SQLite connection `threading.local()` hands out at `server.py:36` — 82 fds on `uta.db` for 2 live threads, each with its own ~2 MB page cache
- [ ] 3 Pin `M_MMAP_THRESHOLD` (128 KB) at `serve` startup via `ctypes.mallopt`: halves RSS retention at every pool size. Do **not** set `MALLOC_ARENA_MAX=2` — measured 2.3× worse than default
- [ ] 4 After those land, restart `serve` and watch RSS for a few days before sizing the GCP VM. Reproductions explain ~350 MB of the live process's 770 MB; the rest is unaccounted. Not a leak — Python's live block count is flat
- [ ] 5 Run `ANALYZE` periodically, not only on GTFS import and after a rewriting migration (v4 added that): the segment query skip-scans days (`ANY(day)`), which degrades silently if stats go stale — measured 4.9 ms vs 0.2 ms with no stats at all
- [ ] 6 Re-measure the segment query at a year of history: `ANY(day)` costs one seek per day in range (0.2 ms at 15 days), so it grows with history where the v3 key did not
- [ ] 7 Now unblocked by v4: measure dropping `visits_new` and the `visits_all` union entirely (a merge is an append, so the 6 h cadence earns little, and history would stop being invisible for up to 6 h)
- [ ] 8 Recheck the observed lead window against GPS after a day of 10 s polling
- [ ] 9 Refine observed arrivals with GPS proximity to the stop; would recover the visits outside the lead window (kept since v3)
- [ ] 10 Derive trip-origin departures from GPS (UTA's TripUpdates omit stop_sequence 1)
- [ ] 11 Daily rollup tables if segment payloads get large (the insights aggregates have theirs since 2.2.2: [ADR](adr/2026-11-17-1500-insights-rollup-cube.md))
- [ ] 12 Station delays on the Network page: the whole-span `GROUP BY stop, delay` is ~12–15 s of SQLite CPU at 58 days and grows linearly (~77 s at a year); decide on an all-time rollup or a cap before then
- [ ] 13 Fold the service tally (`scheduled_trips`, `fleet_curve`, ~4.5 s over the whole span) into a `(day, route, h_start)` rollup
- [ ] 14 Network page: absent dates mean "latest day" in the UI (`Network.svelte:46`) but the whole span in `Insights.scope`
- [ ] 15 Buses crossed between two stops, same vs. other route: order of arrival times flips between shared stations (`visits_at`); a prototype took 29 ms for 73 stations
- [ ] 16 Static `corridor` table (shared road between route directions, from `shapes`) for crossings where routes share road but not stops
- [ ] 17 Vehicle continuity: vehicles on several routes, mid-trip swaps (`trip_vehicle`), observed vs. planned `block_id`
- [ ] 18 Delete the old pre-migration backups (`data/uta.db.pre-v*.bak.zst`, and the `offsite-*` copy once it is offsite) once v4 has run cleanly for a while; `db.prune_backups` keeps the newest 3
- [ ] 19 Explain the coverage shortfall on Data health: ~27% of scheduled stop visits outside outages are never recorded, beyond first stops
- [ ] 20 Last stops show no realtime either (Red Line's last two stations, every bus bay at Murray Central): confirm in the feed and document next to the first-stop gap
- [ ] 21 Calendar heatmap (day × hour) and before/after a timetable change, once there are weeks of history
