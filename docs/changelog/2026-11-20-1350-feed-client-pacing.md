# Feed client: one connection, backoff, named requests (2.2.8)

Load on UTA's server was about 17,000 requests a day (two feeds every 10 s, a fresh TLS connection
each), unchanged through outages, and a failed static download was retried every poll.

- `uta/http.py`: one `requests.Session` for the realtime feeds and the static zip, replaced every
  hour (`SESSION_MAX_AGE_S`). Checked 2026-11-20: UTA's server keeps it open across 10 s gaps
  (second request 0.12–0.22 s against 0.38–0.55 s with a new connection).
- `User-Agent: uta-collector/<version>` instead of `python-requests`; no contact details.
- Consecutive failed polls wait 10, 20, 40, then 60 s (`BACKOFF_MAX_S`) and log `backoff_s`; a
  success resets. Failures alternating with successes (one backend down, as on 2026-11-18
  17:00–20:00) never back off, so no snapshots are dropped while one server answers.
- A failed static download is retried after 30 min (`STATIC_RETRY_S`); with no feed imported yet,
  every minute.

Not possible: conditional or compressed downloads. The server answers `HEAD` with 405 and sends no
`ETag`, `Last-Modified` or `Content-Encoding`. Realtime is ~200 KB per poll (~2 GB a day); the
4.4 MB static zip 4 times a day is under 1% of it.

## Deployed 2026-11-21 01:17 MST (2.2.8)

- Gate: 3 vehicles live, ≤ 3 in the previous 5 min. Backup `data/uta.db.offsite-20261121-011558.bak.zst`,
  534,982,722 bytes, sha256 `57a4730b9e8c269645d99f12d166973eb7819913bea1729fe08e67f06df19529`;
  restored copy passes `quick_check`.
- 100 in-flight visits saved and resumed; 11 s between the last old and first new poll.
- 01:20–08:00: one connection to UTA at every 5-minute sample, a new one each hour (02:20, 03:20, …
  07:20). Poll median 0.6 → 0.3 s, p99 3.0 → 1.6 s against Saturday 2026-11-14; polls per hour
  the same (360). No `WARNING`/`ERROR`.
- First merge 07:17:28 (44,500 visits, 6.6 s with the static check); rollup 62/62 days current.
  Slowest polls: the nightly GPS seal 13.4 s (15.9 s on 2026-11-20) and one 23.9 s fetch at 06:47
  (the old build had 1–34 polls ≥ 13 s a day).

## Deploying and rolling back

Collector restart only (`deploy/install-collector.sh`), in the overnight gap like 2.2.x. Rollback:
point `~/.local/state/uta/collector` back at the 2.2.6 build (pinned as
`~/.local/state/uta/collector-pre-feed-client`) and restart. No data changes.
