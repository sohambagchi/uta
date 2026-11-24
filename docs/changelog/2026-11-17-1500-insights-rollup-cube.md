# Per-day rollup for the insights aggregates (2.2.0 – 2.2.6)

Decision: [2026-11-17-1500-insights-rollup-cube](../adr/2026-11-17-1500-insights-rollup-cube.md).
Plan: [2026-11-17-1333-insights-rollup-cube](../stale/2026-11-17-1333-insights-rollup-cube.md).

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

## Deployed 2026-11-18 01:27 MST (2.2.6)

- Gate: 2 vehicles live, ≤ 3 in the previous 5 min (from 01:26:47; the count fell below 5 at ~01:25).
- Backup: `data/uta.db.offsite-20261118-012656.bak.zst`, 490,936,607 bytes, sha256
  `ed5181e4ace69c717ded38ce3b245f8f558848e7a6f3b89772c1e24f7b0337a2`; restored copy passes `quick_check`.
- Stop saved 59 in-flight visits; `uta merge` 27,739 staged visits in 2.3 s; collector down ~14 s
  between polls.
- Backfill: 58 days current by 01:36:52, polls median 1.8 s / max 3.1 s during it.
- Every live rollup row equals `cube._select` over `visits` (58 days). Post-switch snapshot:
  48 station, 13 network (incl. whole span) and 3 health scopes byte-identical to 2.2.0; whole-span
  health 50 s → 31 s.
- First automatic merge 07:28:04 (26,890 visits): no errors, 59/59 days current. The poll took
  15.1 s, ~12 s of it the static GTFS download sharing that poll; merge and rollup ~3 s.
- No `WARNING`/`ERROR` from 01:27:39 to 07:29.

## Rolling back

- **Code:** tag `pre-rollup` (2.1.0, the build that was running). That build is pinned as a GC root
  at `~/.local/state/uta/collector-pre-rollup`: point `~/.local/state/uta/collector` at it (or the
  unit's `ExecStart`) and restart. No rebuild.
- **Data:** nothing to restore. Old code ignores the rollup tables; drop them so a later deploy
  starts clean: `DROP TABLE cube_route_hour; DROP TABLE cube_mode_delay; DROP TABLE cube_route_delay;
  DROP TABLE cube_trip; DROP TABLE cube_days;`.
