#!/usr/bin/env bash
# Proxmox (sutton-tech, node01) — SIMPLEX base template + per-project clones.
#
#   MODE=lan ./scripts/setup-proxmox.sh template              # one-time, ~5 min
#   MODE=lan ./scripts/setup-proxmox.sh clone jump-runner 301 [path/to/repo]
#   ./scripts/setup-proxmox.sh destroy 301
#
# MODE=lan    (default) container reaches Ollama on DGX via LAN 192.168.0.229:11434
# MODE=tailnet  container joins the tailnet (needs TS_AUTHKEY) and uses 100.64.0.0/10
#
# Prereqs:
#   - Ubuntu 24.04 template in local:vztmpl (Datacenter → local → Templates → Add,
#     search "ubuntu-24.04") — this is the only manual step.
#   - MODE=tailnet: export TS_AUTHKEY=<tailscale auth key>
#
# VMID plan (matches Petri conventions):
#   901   simplex-base template          (Petri planned 900 for its own base)
#   300-399  simplex workspaces          (Petri owns 200-299)
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
MODE="${MODE:-lan}"
BASE_VMID=901
NAME_PREFIX=simplex

find_ubuntu_template() {
  # returns the vmid of the ubuntu 24.04 OS template
  pct list | awk '$2 ~ /ubuntu/ && $3 ~ /24\.04/ {print $1; exit}'
}

cmd_template() {
  local tmo
  tmo="$(find_ubuntu_template)"
  [ -n "$tmo" ] || { echo "ERROR: no ubuntu-24.04 template in local:vztmpl — add it in the Proxmox UI first"; exit 1; }
  echo ">>> base from OS template $tmo"

  pct clone "$tmo" "$BASE_VMID" "${NAME_PREFIX}-base"
  pct start "$BASE_VMID"

  echo ">>> installing runtime (egress still open)"
  pct exec "$BASE_VMID" -- bash -lc '
    apt-get update -y
    apt-get install -y --no-install-recommends python3 python3-pip git ca-certificates
    pip3 install --break-system-packages httpx PyYAML
  '

  if [ "$MODE" = "tailnet" ]; then
    : "${TS_AUTHKEY:?MODE=tailnet requires TS_AUTHKEY}"
    echo ">>> joining tailnet"
    pct exec "$BASE_VMID" -- bash -lc '
      apt-get install -y --no-install-recommends tailscale
      tailscaled --statedir=/var/lib/tailscale --socket=/var/run/tailscale/tailscaled.sock >/dev/null 2>&1 &
      sleep 3
      tailscale up --hostname simplex-base --authkey '"$TS_AUTHKEY"' --state-dir=/var/lib/tailscale
    '
  fi

  echo ">>> pushing SIMPLEX runtime to /project"
  pct exec "$BASE_VMID" -- mkdir -p /project
  pct push "$BASE_VMID" "$SRC" /project

  echo ">>> locking down egress"
  pct set "$BASE_VMID" raw.nftables="$(cat "$SRC/config/lxc/simplex.nft")"

  pct stop "$BASE_VMID"
  # PVE 8 supports LXC snapshots on LVM-thin; if this fails on local-lvm,
  # use:  vzdump $BASE_VMID --mode stop   and import the backup instead.
  pct snapshot "$BASE_VMID" 0-simplex-base
  echo
  echo "TEMPLATE READY: vmid $BASE_VMID (${NAME_PREFIX}-base)"
  echo "Clone a project:  $0 clone <name> <vmid 300-399> [path/to/project-repo]"
}

cmd_clone() {
  local name="${1:?usage: clone <name> <vmid> [repo-path]}"
  local vmid="${2:?missing vmid}"
  local repo="${3:-}"
  case "$vmid" in
    3[0-9][0-9]) : ;;
    *) echo "ABORT: vmid $vmid outside allowed range 300-399"; exit 1 ;;
  esac

  pct clone "$BASE_VMID" "$vmid" "${NAME_PREFIX}-${name}-${vmid}"
  if [ -n "$repo" ] && [ -d "$repo" ]; then
    echo ">>> pushing project to /project/${name} (sub-repo; runtime stays at root)"
    pct push "$vmid" "$repo" "/project/${name}"
  fi
  pct start "$vmid"
  echo
  echo "WORKSPACE READY: vmid $vmid (${NAME_PREFIX}-${name}-${vmid})"
  echo "Project lives at /project/${name} (own .git); agent uses git -C ${name} for it."
  echo "Run the agent:"
  echo "  pct exec $vmid -- bash -lc 'cd /project && python3 agent/loop.py --prompt \"work on ${name}: ...\"'"
  echo "Harvest results (clean, game repo only):"
  echo "  pct pull $vmid /project/${name} ~/${name}-out"
  echo "Inspect memory:"
  echo "  pct exec $vmid -- bash -lc 'cd /project && python3 agent/memory.py --db /project/simplex.db context'"
}

cmd_destroy() {
  local vmid="${1:?usage: destroy <vmid>}"
  # triple-guard style: range + live hostname + not the base template
  case "$vmid" in 3[0-9][0-9]) : ;; *) echo "ABORT: vmid $vmid outside 300-399"; exit 1 ;; esac
  [ "$vmid" != "$BASE_VMID" ] || { echo "ABORT: refusing to destroy the base template"; exit 1; }
  local host
  host="$(pct config "$vmid" | awk -F= '/^hostname/ {print $2}')"
  case "$host" in ${NAME_PREFIX}-*) : ;; *) echo "ABORT: hostname '$host' is not a ${NAME_PREFIX}- workspace"; exit 1 ;; esac
  pct stop "$vmid" 2>/dev/null || true
  pct delete "$vmid"
  echo "destroyed $vmid (${host})"
}

case "${1:-}" in
  template) cmd_template ;;
  clone)    shift; cmd_clone "$@" ;;
  destroy)  shift; cmd_destroy "$@" ;;
  *) echo "usage: $0 {template | clone <name> <vmid> [repo] | destroy <vmid>}"; exit 1 ;;
esac
