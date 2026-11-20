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

## Deploying and rolling back

Collector restart only (`deploy/install-collector.sh`), in the overnight gap like 2.2.x. Rollback:
point `~/.local/state/uta/collector` back at the 2.2.6 build (pinned as
`~/.local/state/uta/collector-pre-feed-client`) and restart. No data changes.
