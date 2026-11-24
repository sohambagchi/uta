# How old is a vehicle position when the tracker reads it?

**Answer:** ~19 s at the median (p99 31 s). Most of that age is already there when UTA publishes. Spore adds ≤ 2 s.

Measured 2026-11-21, 10:45–11:45: 360 reads of the live database, on the four tracker routes.

- Position reports: 19 s old when read (p90 25 s, p99 31 s).
- TripUpdates snapshots: 8 s old (p99 14 s).
- About 8 s of that is UTA's ~10 s publishing cycle plus the wait for the next poll. The vehicle's own report is therefore ~11 s old when UTA publishes it.
- Spore: ≤ 2 s, because the tracker reads right after each poll.
- 0.15% of reports were over 60 s old, up to the 180 s live cutoff.
- Context: [2026-11-21-1058-corridor-tracker](../adr/2026-11-21-1058-corridor-tracker.md) (60 s expiry).
