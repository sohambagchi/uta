# Corridor tracker: spore computes, buckwheat serves

**Status:** accepted (2.3.0)

**Context:** A transit tracker for a few fixed stretches of route, read by `malt`. The data is on
spore: the collector's live state (tmpfs), the timetable and the history. `serve` stays on the
tailnet. `buckwheat` already runs an API with a public hostname (`api.sohambagchi.com`) and a
tailnet one. The second collector (hosting ADR) will also have live state; the GCP VM won't.

**Decision:**
- **Push, not pull.** `uta track` (its own user service, `deploy/install-tracker.sh`) POSTs a full
  `uta-tracker/1` snapshot to buckwheat after every successful collector poll. The receiver
  replaces what it holds and keeps the newest `feed_ts`, so two collectors can both post. No
  diffs, so no enter/leave state or change thresholds.
- **Corridors, not a radius:** a route and two stations, both directions (`~/.config/uta/tracker.toml`,
  outside git). A trip is placed by the station position of its next stop
  (`route_stops.seq`): `in_corridor` between the two, `approaching` within 15 min or 5 stations
  of the first, `scheduled` within 45 min (a trip not yet running, or the next trip in a running
  vehicle's block).
- **Where a vehicle is**, in order: fresh TripUpdates predictions (now in the live database,
  `stop_predictions`); vehicle_state's next stop and delay; GPS against the timetable. A
  prediction a minute in the past is not trusted.
- **Feed gaps handled on spore:** TripUpdates never carry a trip's first stop (a bus waiting at
  Salt Lake Central for a 2 or 220 would look departed) nor, often, its last; feeds keep naming a
  finished trip after the bus starts the next one in its block (`reassign`, `feed_trip_id`).
- **Expiry over heartbeat:** no successful poll for 60 s → no post; buckwheat stops serving at
  `expires_at` (60 s), so "collector down" differs from "no buses".
- Receiver contract: `route.mode` ∈ bus|trax|frontrunner (else 422 for the whole snapshot, so
  unmapped corridors are dropped on spore); `vehicle.id` raw GTFS-RT; unknown fields ignored.
  Endpoint `http://100.77.198.14:8090/uta` (the tailnet hostname needs `--accept-routes` on spore),
  bearer token from `.env`.

**Measured (2026-11-21):**
- `stop_predictions`: ~4,300 rows replaced in 11 ms median (13 ms p95) per poll on tmpfs; polls take 0.5–0.7 s.
- Peak trips at once over 7 days, all eight legs: 8–16. Snapshot 13–15 KB with every field.
- Realtime at the corridor ends: none at Salt Lake Central for the 2 or 220 (first / last stop);
  93% of FrontRunner predictions stay in the feed over a minute past their time (21% for route 1).
- Layovers at Salt Lake Central: no 2/220 GPS ping without a trip; 618 of 1,131 name the next
  (direction 0) trip before TripUpdates do.

**Alternatives:** pull from `serve` (malt would need to know both collectors; no public path
without exposing spore); a radius around an address (catches buses leaving and other routes;
misses a train 4 min out); clients reading UTA directly (a third load on UTA's feeds, no history).

**Consequences:**
- buckwheat keeps only vehicle positions; `at_from`/`at_to` are sent but dropped until it adds a
  second GET. ETA-accuracy work (block-chained departures, FrontRunner GPS ETAs) waits on that.
- The collector writes one more live table; an older pinned collector ignores it and the tracker
  falls back to vehicle_state.
