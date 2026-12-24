#!/bin/sh
# install/lib/resolved-familia.sh — systemd-resolved split DNS for the familia zone.
# Needs root. Writes /etc/systemd/resolved.conf.d/familia.conf and restarts resolved.
#
# Usage:
#   sudo familia dns resolved
#   sudo sh install/lib/resolved-familia.sh [--graph PATH] [--dry-run]
#
# See docs/design/dns-fleet.md.
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
MK_TAG=familia-resolved; . "$ROOT/lib/msg.mk"

GRAPH=$ROOT/graph.yaml
DRY=0
PYTHON=${PYTHON:-}

pick_python() {
  if [ -n "$PYTHON" ] && command -v "$PYTHON" >/dev/null 2>&1; then
    return 0
  fi
  for c in /usr/local/bin/python3 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0)' 2>/dev/null; then
      PYTHON=$c
      return 0
    fi
  done
  die "need python3 for emit_dns_zone.py" 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --graph) [ $# -ge 2 ] || die "--graph needs a path" 2; GRAPH=$2; shift ;;
    --graph=*) GRAPH=${1#--graph=} ;;
    --dry-run|-n) DRY=1 ;;
    --yes|-y) true ;;
    -h|--help) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument '$1' (see --help)" 2 ;;
  esac
  shift
done

pick_python

case "$GRAPH" in
  /*) ;;
  *) GRAPH="$ROOT/$GRAPH" ;;
esac

if [ -z "${FAMILIA_HOSTS_OVERLAY:-}" ] && [ -f "${HOME}/.config/familia/hosts.local.yaml" ]; then
  export FAMILIA_HOSTS_OVERLAY="${HOME}/.config/familia/hosts.local.yaml"
fi

if [ -n "${SUDO_USER:-}" ] && [ -z "${FAMILIA_HOSTS_OVERLAY:-}" ]; then
  _ov=$(eval echo "~$SUDO_USER/.config/familia/hosts.local.yaml")
  if [ -f "$_ov" ]; then
    export FAMILIA_HOSTS_OVERLAY="$_ov"
  fi
fi

DEST=/etc/systemd/resolved.conf.d/familia.conf

if [ ! -d /run/systemd/system ] 2>/dev/null; then
  die "systemd-resolved not present on this host (no /run/systemd/system)" 2
fi

if [ "$(id -u 2>/dev/null || echo 1)" != 0 ]; then
  if [ "${FAMILIA_RESOLVED_REEXEC:-}" != 1 ] && [ -t 0 ] && command -v sudo >/dev/null 2>&1; then
    say "elevating to root (sudo) for systemd-resolved split DNS..."
  _args="--graph $GRAPH"
  [ "$DRY" = 1 ] && _args="$_args --dry-run"
  # shellcheck disable=SC2086
    exec sudo -E env FAMILIA_HOSTS_OVERLAY="${FAMILIA_HOSTS_OVERLAY:-}" FAMILIA_RESOLVED_REEXEC=1 \
      sh "$ROOT/install/lib/resolved-familia.sh" $_args
  fi
  die "resolved install needs root: sudo familia dns resolved" 2
fi

if [ "$DRY" = 1 ]; then
  say "[dry-run] would write $DEST and restart systemd-resolved"
  "$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" resolved | sed 's/^/    /'
  exit 0
fi

mkdir -p "$(dirname -- "$DEST")"
"$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" resolved >"$DEST"
chmod 644 "$DEST"
say "wrote $DEST"

if command -v systemctl >/dev/null 2>&1; then
  systemctl restart systemd-resolved
  say "restarted systemd-resolved"
fi

if command -v resolvectl >/dev/null 2>&1; then
  resolvectl flush-caches 2>/dev/null || true
fi

say "split DNS active: *.familia (and linked domains) use the NSD hub; other names use FallbackDNS"
say "  resolvectl query miryam.familia"
say "  drill miryam.familia A"