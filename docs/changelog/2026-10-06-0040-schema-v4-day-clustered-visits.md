# Schema v4: visits clustered on day

Decision and measurements: [2026-10-06-0040-visits-clustered-on-day](../adr/2026-10-06-0040-visits-clustered-on-day.md),
[2026-10-02-1644-migration-plan-at-12-days](../analysis-artifacts/2026-10-02-1644-migration-plan-at-12-days.md).

- `visits` keyed `(day, route, stop, trip, seq)` and `visits_at` rebuilt as `(day, stop, arr)`; same columns in the same order, so nothing that reads the table positionally changed. `merge_staged` orders by `day` first.
- `history.recluster_v3` migrates an existing database from `db.migrate`: rewrite in key order, verify row for row (`EXCEPT` both ways + a count) and raise `MigrationError` on any mismatch, then swap the table in. The views that select from `visits` are dropped first, because `ALTER TABLE … RENAME` validates every view; `db.init`'s `POST_SCHEMA` recreates them.
- `db.init` checkpoints `TRUNCATE` after a migration VACUUM, which otherwise leaves a WAL as large as the database (294 MB on the rehearsal).
- Measured on the live database at 15 days: one identical 13,993-row merge writes **10.3 MB of WAL in 0.13 s**, against 105.9 MB in 0.49 s before. Raw day read 67.6 ms, down from ~196 ms.
- Removed the `visits(day)` index from the Phase 2 plan; with `day` leading it is redundant.
- `db.init` runs `ANALYZE` after a rewriting migration. `DROP TABLE` takes the table's `sqlite_stat1` rows with it, and the planner then guesses: on the live database straight after the migration the segment query took 4.9 ms on a covering-index scan of `visits_at`, against 0.2 ms on the key once stats existed. The rehearsal missed this because the rehearsal script ran `ANALYZE` itself.

## Deployed 2026-10-06 02:46

In the overnight gap, with the feed empty (0 vehicles, 0 visits in flight), so no observation
was mid-flight and the before/after checksums could be compared exactly.

- **36 s between consecutive polls** (02:46:07 → 02:46:43), three polls missed. The migration
  itself ran 02:46:15.6 → 02:46:40.1: backup, `re-clustered 2728331 visits on day`, VACUUM,
  ANALYZE, checkpoint.
- Data identical across the migration: the `visits` checksum (count and sums of `arr`, `delay`,
  `n_updates`, `vehicle`, `span`, `dwell`, `lead_s`), 8,404 staged rows, `day_stats`,
  `trip_days`, `days`, `stop_events`, GPS counts, `trip_vehicle` and all four key tables.
  `integrity_check` and `quick_check` ok.
- 303.2 MB → 271.0 MB, WAL 114.2 MB → 0.
- Dashboard latency is unchanged, measured against the pre-migration backup served by the
  pinned 2.0.3 build: `/api/insights/network` 13.4 s cold and 7.09 s warm on v3, 13.2 s and
  7.09 s on v4. That cost is the insights pass in Python, not the day read, so re-clustering
  neither helped nor hurt it — the win is write amplification.

## Deploying it

The migration runs inside the collector's `db.init` at startup, so the only window is the
restart — measured **23.3 s** end to end on a restored copy (backup, rewrite, VACUUM,
checkpoint), about three missed polls. Do it in the overnight gap when no trips are running.

1. Copy `data/uta.db.offsite-*.bak.zst` offsite (a consistent online backup, safe to take while collecting).
2. `systemctl --user stop uta-collector` is not needed separately — `deploy/install-collector.sh` builds first and restarts once, so the nix build is outside the window.
3. Stop `uta serve` first: it keeps a connection per worker thread, and VACUUM would rather not contend with them.
4. `deploy/install-collector.sh`, then watch `journalctl --user -u uta-collector -f` for `re-clustered N visits on day`. Exit code 2 means the schema guard tripped and systemd will not retry.
5. Check `schema_version` is 4, the visit count is unchanged, and the next merge's WAL is ~10 MB rather than ~195 MB.
6. Start `serve` on the new build.

## Rolling back

- **Code:** tag `pre-schema-v4` (2.0.3, what was running before this). The build that was running
  is pinned as a GC root at `~/.local/state/uta/collector-pre-v4`, so rollback needs no rebuild:
  point the unit's `ExecStart` at it and restart.
- **Data:** v4 cannot be read by v3 code (`db.init` refuses a database newer than the code), so a
  code rollback needs the database rolled back with it. `db.init` writes
  `data/uta.db.pre-v4-*.bak.zst` before migrating; restore it with `db.restore_backup`. Everything
  collected after the migration is lost in that case, so roll back promptly or not at all.
