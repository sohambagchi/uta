#!/usr/bin/env bash
# Install or upgrade the corridor tracker (`uta track`) as a systemd user service.
#
# Like install-collector.sh: builds this checkout into its own pinned GC root, then (re)writes and
# restarts uta-tracker.service. The token comes from <repo>/.env (UTA_TOKEN=...) at runtime and
# never enters the build; corridors and the endpoint from ~/.config/uta/tracker.toml.
#
#   deploy/install-tracker.sh            # uses $UTA_DB or <repo>/data/uta.db
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
db=$(realpath -m "${UTA_DB:-$repo/data/uta.db}")
env_file=$repo/.env
config=${XDG_CONFIG_HOME:-$HOME/.config}/uta/tracker.toml
state=${XDG_STATE_HOME:-$HOME/.local/state}/uta
root=$state/tracker
unit_dir=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
unit=$unit_dir/uta-tracker.service
nix=$(command -v nix || echo /nix/var/nix/profiles/default/bin/nix)

for f in "$env_file" "$config"; do
  [[ -f $f ]] || { echo "missing $f" >&2; exit 1; }
  [[ $(stat -c %a "$f") == 600 ]] || { echo "$f should be mode 600" >&2; exit 1; }
done

mkdir -p "$state" "$unit_dir"
echo "building $repo -> $root"
"$nix" build "$repo#uta" -o "$root"
store=$(readlink -f "$root")

cat >"$unit" <<EOF
[Unit]
Description=UTA corridor tracker ($db -> $config)
After=uta-collector.service

[Service]
# $store
ExecStart=$root/bin/uta --db $db track --config $config
EnvironmentFile=$env_file
Environment=TZ=America/Denver
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable uta-tracker.service
systemctl --user restart uta-tracker.service
systemctl --user --no-pager status uta-tracker.service | head -5
