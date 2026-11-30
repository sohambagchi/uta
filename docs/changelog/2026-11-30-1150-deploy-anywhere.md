# Deploy anywhere (2.4.0)

- `deploy/install.sh [collector] [tracker] [serve]` replaces `install-collector.sh` and
  `install-tracker.sh`: one build per run, a pinned root per service, units written and
  restarted collector first. Flags: `--db`, `--seed`, `--tracker-config`, `--env-file`, `--host`,
  `--port`, `--dry-run`. Enables flakes per call and lingering when it can, so a fresh clone on
  Debian or NixOS needs only nix and systemd.
- `serve` gets a unit (it was a transient `systemd-run`): Tailscale IPv4 by default, 0.0.0.0 and
  `::` refused, `MemoryMax=3G`.
- `uta snapshot X.zst` writes a compressed online backup; `uta --db X restore S` creates a
  database from one (plain or `.zst`) after a `quick_check`, and refuses an existing database or
  WAL. `install.sh --seed` uses it.
- The running units on spore were not reinstalled; their unit files keep the old scripts' layout,
  which `install.sh` reproduces.
