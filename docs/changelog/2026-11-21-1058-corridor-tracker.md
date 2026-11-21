# Corridor tracker (2.3.0)

[ADR](../adr/2026-11-21-1058-corridor-tracker.md).

- Collector: `stop_predictions` in the live database, every stop prediction of the latest
  TripUpdates snapshot (~4,300 rows, ~11 ms per poll).
- `uta/tracker.py` + `uta track [--config] [--dry-run]`: places trips on configured corridors and
  POSTs `uta-tracker/1` snapshots; `--dry-run` prints them as JSON lines.
- `deploy/install-tracker.sh`: pinned build, `uta-tracker.service`, token from `.env` at runtime;
  refuses a `.env` or config that isn't mode 600.
- Dry runs against the live state (pre-collector-change, so vehicle_state + GPS only) found three
  feed behaviours now handled: a bus laying over parked past its first bay; a bus still named on
  its finished trip while it runs the next one in its block (two of ~20 corridor buses at 10:52);
  a bus laid over at a hub well away from its last bay.
- 2.3.1: the first-stop rule also covers the vehicle_state fallback, which the tracker uses
  until the collector writes `stop_predictions` (a 2 or 220 waiting at Salt Lake Central read as
  `in_corridor` once TripUpdates predicted its trip).

## Deploying and rolling back

Two steps. Tracker first (`deploy/install-tracker.sh`): no effect on collection. Then the
collector (`deploy/install-collector.sh`), for `stop_predictions`; until then the tracker uses
vehicle_state. Rollback: `systemctl --user disable --now uta-tracker`; point
`~/.local/state/uta/collector` back at the 2.2.8 build and restart. The history database is
untouched.
