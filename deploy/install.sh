#!/usr/bin/env bash
# Install or upgrade uta's services on this machine, from a plain clone: needs only nix and
# systemd (Debian, NixOS, ...). Each service gets its own build of this checkout, pinned as a GC
# root under ~/.local/state/uta/<service>, so later builds and dev work don't change what runs.
# Re-run to upgrade; it rewrites and restarts only the services named.
#
#   deploy/install.sh [options] [collector] [tracker] [serve]     (no service named: collector)
#
#   --db PATH              history database (default: $UTA_DB, else <repo>/data/uta.db)
#   --seed FILE            start from a snapshot (`uta snapshot seed.db.zst` on another machine)
#                          when --db doesn't exist yet; refused when it does
#   --tracker-config PATH  corridors, endpoint, source name (default: ~/.config/uta/tracker.toml)
#   --env-file PATH        UTA_TOKEN for the tracker (default: <repo>/.env); both files mode 600
#   --host ADDR            serve's bind address (default: this machine's Tailscale IPv4).
#                          All-interface addresses are refused: serve must stay off the internet
#   --port N               serve's port (default: 8000)
#   --dry-run              build and print the units, change nothing
set -euo pipefail

repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
db=${UTA_DB:-$repo/data/uta.db}
seed= host= port=8000 dry=0
config=${XDG_CONFIG_HOME:-$HOME/.config}/uta/tracker.toml
env_file=$repo/.env
services=()

usage() { sed -n '2,/^set -/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'; exit "${1:-0}"; }
while (($#)); do
  case $1 in
    --db) db=$2; shift ;;
    --seed) seed=$2; shift ;;
    --tracker-config) config=$2; shift ;;
    --env-file) env_file=$2; shift ;;
    --host) host=$2; shift ;;
    --port) port=$2; shift ;;
    --dry-run) dry=1 ;;
    -h|--help) usage ;;
    collector|tracker|serve) services+=("$1") ;;
    *) echo "unknown argument: $1" >&2; usage 1 ;;
  esac
  shift
done
((${#services[@]})) || services=(collector)
want() { [[ " ${services[*]} " == *" $1 "* ]]; }
die() { echo "error: $*" >&2; exit 1; }

db=$(realpath -m "$db")
state=${XDG_STATE_HOME:-$HOME/.local/state}/uta
unit_dir=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
nix=$(command -v nix || echo /nix/var/nix/profiles/default/bin/nix)
nixf=("$nix" --extra-experimental-features "nix-command flakes")

# --- checks first, so nothing is half-installed -------------------------------------------
if want tracker; then
  for f in "$env_file" "$config"; do
    [[ -f $f ]] || die "tracker needs $f"
    [[ $(stat -c %a "$f") == 600 ]] || die "$f should be mode 600 (chmod 600 $f)"
  done
fi
if want serve; then
  if [[ -z $host ]]; then
    host=$(tailscale ip -4 2>/dev/null | head -1) || true
    [[ -n $host ]] || die "serve: no Tailscale IPv4 found; pass --host"
  fi
  case $host in 0.0.0.0|::|'[::]'|'') die "serve: refusing to bind $host (all interfaces = public internet)" ;; esac
fi
if [[ -n $seed ]]; then
  [[ -f $seed ]] || die "seed $seed not found"
  [[ -e $db || -e $db-wal ]] && die "--seed: $db already exists; not replacing history"
fi
if ! want collector && [[ ! -e $db ]]; then
  echo "note: $db doesn't exist yet; it appears once the collector runs" >&2
fi

# --- build ------------------------------------------------------------------------------
# one build of the checkout; each service's root pins it separately so they upgrade independently
echo "building $repo"
store=$("${nixf[@]}" build "$repo#uta" --no-link --print-out-paths)
echo "  -> $store"

# --- units -------------------------------------------------------------------------------
unit_collector() { cat <<EOF
[Unit]
Description=UTA realtime collector ($db)

[Service]
# $store
ExecStart=$state/collector/bin/uta --db $db collect
Environment=TZ=America/Denver
Restart=always
RestartSec=10
# exit 2 = schema mismatch (see db.init); restarting won't fix it
RestartPreventExitStatus=2

[Install]
WantedBy=default.target
EOF
}
unit_tracker() { cat <<EOF
[Unit]
Description=UTA corridor tracker ($db -> $config)
After=uta-collector.service

[Service]
# $store
ExecStart=$state/tracker/bin/uta --db $db track --config $config
EnvironmentFile=$env_file
Environment=TZ=America/Denver
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
EOF
}
unit_serve() { cat <<EOF
[Unit]
Description=UTA dashboard (read-only, $host:$port)
After=uta-collector.service

[Service]
# $store
ExecStart=$state/serve/bin/uta --db $db serve --host $host --port $port
Environment=TZ=America/Denver
# a wide unscoped request can climb to GBs; cap it rather than the machine
MemoryMax=3G
MemorySwapMax=0
Restart=always
RestartSec=10

[Install]
WantedBy=default.target
EOF
}

if ((dry)); then
  [[ -n $seed ]] && echo "would restore $seed -> $db"
  for s in "${services[@]}"; do echo "--- $unit_dir/uta-$s.service"; "unit_$s"; done
  exit 0
fi

mkdir -p "$state" "$unit_dir" "$(dirname "$db")"
if [[ -n $seed ]]; then
  echo "restoring $seed -> $db"
  "$store/bin/uta" --db "$db" restore "$seed"
fi
for s in "${services[@]}"; do
  "${nixf[@]}" build "$store" -o "$state/$s"     # GC root; the store path is already built
  "unit_$s" >"$unit_dir/uta-$s.service"
done
systemctl --user daemon-reload
for s in collector tracker serve; do   # collector first: it alone migrates the database
  want "$s" || continue
  systemctl --user enable "uta-$s.service"
  systemctl --user restart "uta-$s.service"
done

if [[ $(loginctl show-user "$USER" -p Linger --value 2>/dev/null) != yes ]]; then
  loginctl enable-linger "$USER" 2>/dev/null && echo "enabled lingering: services keep running after logout" ||
    echo "warning: lingering is off, so services stop at logout. Run: loginctl enable-linger $USER" \
         "(NixOS: users.users.$USER.linger = true)" >&2
fi
for s in "${services[@]}"; do systemctl --user --no-pager status "uta-$s.service" | head -3; done
