#!/usr/bin/env bash
# Host-side setup for the SIMPLEX sandbox (run on the LXC host).
set -euo pipefail

NAME=simplex
SRC="$(cd "$(dirname "$0")/.." && pwd)"

# 1) Create the container from Ubuntu 24.04
if ! lxc info "$NAME" >/dev/null 2>&1; then
  lxc init images:ubuntu/24.04 "$NAME" --config "$SRC/config/lxc/config.yaml"
fi

lxc start "$NAME" || true

# 2) One-time setup with egress still unlocked (package install)
lxc config unset "$NAME" raw.nftables
lxc exec "$NAME" -- bash -lc '
  apt-get update -y
  apt-get install -y --no-install-recommends python3 python3-pip git ca-certificates
  pip3 install --break-system-packages httpx PyYAML
'

# 3) Push the project
lxc exec "$NAME" -- mkdir -p /project
lxc file push "$SRC" "$NAME/project."

# 4) Lock down egress (the security boundary) and restart
lxc config set "$NAME" raw.nftables "$(cat "$SRC/config/lxc/simplex.nft")"
lxc restart "$NAME"

cat <<EOF

Sandbox ready.  Run the agent:

  lxc exec $NAME -- bash -lc "cd /project && python3 agent/loop.py --prompt \\"...\""

Useful checks:

  lxc exec $NAME -- bash -lc "cd /project && python3 agent/memory.py --db /project/simplex.db context"

Wipe and rebuild:

  lxc stop $NAME && lxc delete $NAME && ./scripts/setup-lxc.sh
EOF
