# Per-day rollup for the insights aggregates (2.2.0 – 2.2.6)

Decision: [2026-11-17-1500-insights-rollup-cube](../adr/2026-11-17-1500-insights-rollup-cube.md).
Plan: [2026-11-17-1333-insights-rollup-cube](../plan/2026-11-17-1333-insights-rollup-cube.md).

- 2.2.0 — equal-otp routes ordered by `route_id`, stations by id; scope hours clamped to 0..31.
- 2.2.1 — `station_view` reads its own stops' visits by index; the service tally reads only day origins.
- 2.2.2 — `cube.py`, five tables, merge hook, one-day-per-poll backfill (two at startup), `ANALYZE` once drained, `uta merge [--backfill]`. A rollup failure in a merge logs an error and merges without it.
- 2.2.3 — `network_summary` reads the rollup (`q_hist`, `delay_stats_hist`).
- 2.2.4 — `health` reads the rollup; `DayFacts`, `read_day`, `Insights.day` removed.
- 2.2.5 — network results memoised once a scope's days are over (LRU 64).
- 2.2.6 — `/api/status` reports `rollup: {version, days, current, stale}`.

Verification: `tests/test_cube.py` compares every response as JSON with the all-in-memory scan
(`tests/reference_scan.py`) over 14 scopes in four database states (rollup built, emptied, staged
top-up with a returning visit, partly stale). On the 2026-11-17 snapshot: rollup rows equal a
Python rebuild for sampled days; network (whole span and 12 filtered scopes), health (day, week,
span) and 48 station scopes are byte-identical to 2.2.0. Rehearsed on a copy with the 2.2.2
build: `uta merge` of 78,930 staged visits 1.7 s; backfill of 58 days in 9 min at one per poll,
no warnings.

## Deploying it

Only the collector changes behaviour (it builds the rollup); `serve` is not running. No migration:
the tables are created by `db.init` and filled by the backfill. Do it in the overnight gap (fewer
than 5 vehicles, ~01:15–03:20 MST on weeknights).

1. Consistent backup: `data/uta.db.offsite-<stamp>.bak.zst` (`db.backup_compressed`).
2. Check fewer than 5 vehicles in the live feed.
3. `systemctl --user stop uta-collector` (saves in-flight visits).
4. `<new build>/bin/uta --db data/uta.db merge`: exercises the merge hook on real data.
5. `deploy/install-collector.sh`; watch `journalctl --user -u uta-collector -f` for
   `rollup: rebuilt days`, a `cube` entry per poll, then `rollup backfill done`.
6. Check: no `WARNING`/`ERROR`; every rollup row equal to `cube._select` over `visits`.

## Rolling back

- **Code:** tag `pre-rollup` (2.1.0, the build that was running). That build is pinned as a GC root
  at `~/.local/state/uta/collector-pre-rollup`: point `~/.local/state/uta/collector` at it (or the
  unit's `ExecStart`) and restart. No rebuild.
- **Data:** nothing to restore. Old code ignores the rollup tables; drop them so a later deploy
  starts clean: `DROP TABLE cube_route_hour; DROP TABLE cube_mode_delay; DROP TABLE cube_route_delay;
  DROP TABLE cube_trip; DROP TABLE cube_days;`.
