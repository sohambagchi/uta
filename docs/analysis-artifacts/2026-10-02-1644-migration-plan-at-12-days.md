# Migration plan at 12 days

**Question:** after 12 days of collection, does [2026-09-22-1159-multi-node-hosting](../adr/2026-09-22-1159-multi-node-hosting.md) still hold, and does the scalability strategy need reassessing?

**Answer:** the hosting architecture holds — local collectors, R2 inbox, merged copy on a VM all survive the numbers. Three of the ADR's figures are wrong and one planned phase item should be dropped. The largest correction is to the 6-hourly `visits_new` → `visits` merge: it writes ~50× the data it stores (~780 MB/day for ~15 MB), a constant tax set by the shape of the bus network rather than by history. Cheap to fix, but not urgent on its own; do it before Phase 2 because Phase 2 freezes the merge contract.

> Revised 2026-10-05 after testing against synthetic 36- and 96-day histories. An earlier version of this
> report called the merge an escalating cliff reaching ~17 GB/day within a year. That was wrong — it
> extrapolated a straight line fitted between 2 and 12 days, a range where the cost happens to track
> table size for an unrelated reason (see finding 1). The cost plateaus at ~195 MB per merge.

## Findings

1. **The merge writes ~50× the data it stores, and the cost is a plateau, not a trend.** `visits` is `WITHOUT ROWID`, so rows live on disk in primary-key order — and `PK (route, stop, day, trip, seq)` puts `day` *third*. A day's visits are therefore not contiguous; they are smeared across the ~6,655 `(route, stop)` groups that exist in the network. A 6 h batch is ~11 rows per group (~640 B, a fraction of a 4 KB page), but it must enter *every* group, dirtying each group's tail page plus rebalancing neighbours — ~7.4 pages per group. Cost ≈ `groups × ~7.4 pages` ≈ **195 MB per merge**, independent of history, because group count is a property of the route network, not of elapsed time.
2. **The ADR's write-cost prediction is 65× optimistic.** It projected 0.5 MB of pages written per hour of data for a 6-hourly merge. Actual at steady state: ~780 MB/day ÷ 24 h ≈ **32.5 MB per hour of data**. The prediction was measured when the whole database was 42 MB, where every group fitted inside a page or two. The *choice* of a 6 h cadence still holds — merging per poll would touch far more pages in total — but its absolute cost does not.
3. **Growth is ~2× the ADR's estimate:** ~15 MB/day and ~5.4 GB/yr, not 6–8 MB/day and ~3 GB/yr. Per-visit cost was right (57.3 B measured vs 58 B predicted); visit *volume* was underestimated. The ADR's own v2 figure (100 MB/weekday at 231 B/visit) implies ~25 MB/day at 58 B, which never squared with 6–8.
4. **Drop the `visits(day)` index from Phase 2.** It does not help. Because `day` is third, SQLite skip-scans instead: it loops the ~6,655 `(route, stop)` prefixes and seeks `day=X` within each, reading ~31 rows per prefix. Rows-per-day-per-group is constant, so a day read costs the same at any history size. A real index on `day` would find 185k keys and then need 185k separate lookups into the main tree for the remaining columns; at ~8% selectivity that loses to the scan, and it measured *slower* for 36 MB of space.
5. **`serve`'s memory is allocator behaviour, not a leak, and not the day cache.** The live process holds 770 MB RSS after 12 days up; a cold process caching all 12 days needs 26–94 MB. Across every reproduction Python's own live block count stays flat while RSS climbs, so the objects *are* freed — glibc keeps the memory. Two terms, both driven by `read_day` rebuilding ~6 MB of `array("i")` columns for the live day every 60 s (~17,000 times over the uptime): arena retention, and the concurrent working set of N pool threads each building a DayFacts at once. The ADR's planned mitigation (shrink `CACHE_DAYS`) targets neither. **Not fully closed:** the reproductions account for ~350 MB, not 770 MB.
6. **`serve` leaks SQLite connections across the thread pool** — a separate finding from 5. `server.py:36` caches a connection per thread in `threading.local()`, so every FastAPI pool thread that ever served a request holds one permanently. Measured: **82 fds on `uta.db`** (~27 connections) with 2 live threads, each carrying its own ~2 MB page cache. The collector, by comparison, holds 3.
7. **The 101 MB WAL is a symptom of finding 1,** not a checkpointing failure — its header shows only 1019 live frames, so it is reused space from merge spikes.

## Evidence

Measured 2026-10-02/05 against `VACUUM INTO` copies of the live database. 12 service days (20717–20728), 2,227,414 visits, 9.8 full-weekday equivalents, 212 MB of pages. Longer histories synthesised by replicating those 12 days with shifted `day` values.

**Where the bytes are** (compacted; static GTFS ≈ 26 MB, matching the ADR):

| | MB | note |
|---|---|---|
| `visits` | 77.5 | 57.3 B/visit including `visits_at` |
| `visits_at` | 44.2 | |
| `gps_blocks` | 34.0 | 11 sealed days → 3.1 MB/day |
| `gps_recent` | 21.2 | 1 unsealed day; sealing works |
| `stop_times` + index | 21.7 | static |
| `polls` | 2.2 | |

Volume: ~227,000 visits on a weekday, ~151,000 at the weekend → 205,300/day over a week. Growth: visits+index 11.2 + GPS 3.1 + poll log 0.18 + trip tables 0.38 ≈ **14.9 MB/day → 5.4 GB/yr.**

**Merge cost vs history** (same 6 h weekday batch throughout: 74,377 visits = 4.0 MB of data):

| history | table+index | merge WAL | pages per group |
|---|---|---|---|
| 2 days | 20.6 MB | 27.1 MB | — |
| 4 days | 45.5 MB | 54.4 MB | — |
| 8 days | 81.4 MB | 89.9 MB | — |
| 12 days | 146 MB | 133.8 MB | 5.1 |
| 36 days | 437 MB | 179.4 MB | 6.9 |
| 96 days | 1,165 MB | 193.6 MB | 7.4 |

The 2–12 day rows look linear in table size, which is what misled the first version of this report. They are not a trend: in that range each group is only ~0.5–3 pages long, so "touch every group" coincides with "touch every page" and table size is the binding limit. Past ~36 days the group is many pages long, only its tail is touched, and the cost converges on `groups × ~7.5 pages`. Merge duration stays sub-second throughout (0.4 s at 12 days, 0.7 s at 96), so this is SSD wear, not a collector stall.

**Layouts, same batch:**

| layout | 12 days | 96 days |
|---|---|---|
| current `PK(route,stop,day,…)` + `visits_at(stop,day,arr)` | 133.8 MB | 193.6 MB |
| append to `visits_new` (what the collector does every 60 s) | 2.8 MB | — |
| `PK(day,route,stop,…)` + `(day,stop,arr)` | **4.6 MB** | **4.6 MB** |

Day-leading makes one day a single contiguous run at the end of the table, so a merge is an append: one insertion point instead of 6,655. Flat in history, and merge time 0.2 s at both sizes.

**Query effects of re-clustering.** Measured on a day-first table with the index rebuilt as `(day, stop, arr)`, at 99 days of synthetic history, busiest `(route, stop)`:

| span | `day BETWEEN ?` | `day IN (…)` |
|---|---|---|
| 7 days | 2.7 ms | 0.5 ms |
| 30 days | 4.2 ms | 2.6 ms |
| 96 days | 9.4 ms | 8.2 ms |

**No predicate rewriting is needed.** An earlier version of this report measured `BETWEEN` at 188.7 ms and concluded the query code had to move to `day IN (…)`. That measurement paired the new day-first key with the *old* `(stop, day, arr)` index — a half-migrated state that would never ship. With both changed together, `BETWEEN` stays in single-digit milliseconds at 99 days, well inside the "sub-second is fine for long queries" bar. Single-day queries get faster than today (0.088 ms).

**Read path is fine as it stands.** Raw day read: 196 / 198 / 199 ms at 4 / 8 / 12 days — flat, per finding 4. The `read_day` comment ("no index on day, so this scans the table") is inaccurate; it skip-scans. The full `insights.read_day` path takes 394 ms/day, and adding `visits(day)` made it 480 ms.

**Memory, static:** DayFacts 5.8 MB/day average (~6.4 MB a weekday), `Ref` 5 MB. `Insights` is created once per app (`server.py:161`), so DayFacts is shared across threads, not per-thread. `CACHE_DAYS = 60` would be 346 MB at steady state; the ADR's 10–14 days would be 58–81 MB. A cold process holding all 12 days measures 94 MB, and 26 MB before any day is read.

**Memory, under churn.** `insights.LIVE_TTL_S` forced to 0 so each call re-reads, reproducing the 60 s live-day reload at speed. Read-only against the live database:

| threads | allocator | 60 reloads | Python live blocks |
|---|---|---|---|
| 4 | default | 26 → 41 MB | +269 |
| 4 | `M_MMAP_THRESHOLD` pinned at 128 KB | 26 → **33 MB** | +272 |
| 8 | default | 26 → 45 MB | +360 |
| 8 | `MALLOC_ARENA_MAX=2` | 26 → **69 MB** | +361 |
| 8 | `malloc_trim(0)` every 10 reloads | 26 → 38 MB | +361 |
| 8 | `M_MMAP_THRESHOLD` pinned | 26 → **33 MB** | +362 |
| 24 | default | 26 → 57 MB | +712 |
| 24 | `M_MMAP_THRESHOLD` pinned | 26 → **40 MB** | +715 |

Block counts are flat everywhere — a few hundred blocks against RSS multiplying — so nothing is leaking at the Python level. Pinning `M_MMAP_THRESHOLD` roughly halves retention at every pool size: `read_day`'s ~700 KB array buffers belong above glibc's default 128 KB mmap threshold, where `free()` returns them to the OS, but glibc raises that threshold adaptively once it sees freed mmap blocks, after which the buffers come from arenas and stay there. **`MALLOC_ARENA_MAX=2` is counterproductive** — 2.3× worse than doing nothing, from contention and intra-arena fragmentation.

A separate, larger term: an earlier 24-thread run measured *mid-flight* reached 357 MB, against 57 MB for the same thread count measured after the threads joined. The difference is concurrent working set — N pool threads each holding a ~6 MB DayFacts under construction. At anyio's default 40 threads that is ~240 MB of transient allocation, independent of fragmentation.

Together these account for roughly 350 MB, not the live process's 770 MB, so the ledger does not balance yet. Fragmentation clearly saturates rather than accumulating linearly (17,000 production reloads at the measured per-reload rate would be far past 770 MB).

## Consequences for the plan

- **Re-cluster `visits` on `day` (schema v4) before Phase 2** — not because the merge is about to fall over, but because Phase 2 freezes the export format *and* the idempotent merge contract, which is exactly what changes here. Doing it after means revising a format the ADR calls "a compatibility contract between nodes". The win is ~780 MB/day of writes down to ~18 MB/day.
- Rebuild `visits_at` as `(day, stop, arr)` in the same change as the key. No query rewriting is needed as long as both move together.
- Drop the `visits(day)` index from Phase 2.
- `ANALYZE` runs only on GTFS import (`gtfs_static.py`). Skip-scan depends on those stats, so the read path degrades silently if they go stale — make it periodic.
- Checkpoint `TRUNCATE` after each merge, and never ship the WAL to R2 as part of a batch or snapshot.
- Budget correction: ~15 MB/day. R2's free 10 GB still holds ~4 years of batches (GPS blocks are already zstd; visit rows compress well), so that conclusion survives with different arithmetic. A 30 GB VM disk holds ~2–3 years, but `VACUUM` needs roughly double transiently.
- **The e2-micro is not threatened by data scale.** `serve`'s 770 MB is allocator behaviour in one read-only process, not working set. Three changes, in order of measured value: cap the FastAPI/anyio thread pool (bounds both the concurrent-DayFacts term and the per-thread connections of finding 6); pin `M_MMAP_THRESHOLD` at startup (halves retention); do **not** set `MALLOC_ARENA_MAX=2`. `CACHE_DAYS` is not the lever the ADR thought it was, though a byte budget is still tidier than a day count.
- The root fix for the churn is to stop rebuilding the live day's DayFacts from scratch every 60 s and append to it incrementally. That removes the allocation pressure instead of mitigating the allocator's response to it.
- Confirm on the real process before sizing the VM: restart `serve` with a capped pool and the pinned threshold, then watch RSS for a few days. The reproductions explain ~350 MB of 770 MB.
- Possible simplification once day-leading lands: at ~1.15× amplification the 6 h cadence stops mattering, so `visits_new`, the `visits_all` union and the "history is invisible for up to 6 h" consequence could all go. Worth measuring separately.
- **Method note:** the first version of this report extrapolated a 4-point linear fit across one order of magnitude. Projections here should be measured at the target scale — synthesising history by replicating days with shifted `day` values costs minutes.
