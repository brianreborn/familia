#!/bin/sh
# install/lib/nsd-familia.sh — deploy authoritative NSD for the familia zone (hub host).
# Needs root (package install, :53, /etc). Regenerates zone data from graph + overlay.
#
# Usage:
#   sudo familia dns nsd
#   sudo sh install/lib/nsd-familia.sh [--graph PATH] [--listen ADDR] [--dry-run]
#   familia dns status
#
# See docs/design/dns-fleet.md.
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
MK_TAG=familia-nsd; . "$ROOT/lib/msg.mk"

GRAPH=$ROOT/graph.yaml
LISTEN=
DRY=0
STATUS=0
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
    --listen) [ $# -ge 2 ] || die "--listen needs an address" 2; LISTEN=$2; shift ;;
    --listen=*) LISTEN=${1#--listen=} ;;
    --dry-run|-n) DRY=1 ;;
    --yes|-y) true ;;
    --status) STATUS=1 ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown argument '$1' (see --help)" 2 ;;
  esac
  shift
done

pick_python

# Relative --graph is resolved against the checkout (sudo often runs with cwd=/root).
case "$GRAPH" in
  /*) ;;
  *) GRAPH="$ROOT/$GRAPH" ;;
esac

# Under sudo, overlay defaults to root's ~/.config; use the invoking user's overlay.
if [ -n "${SUDO_USER:-}" ] && [ -z "${FAMILIA_HOSTS_OVERLAY:-}" ]; then
  _ov=$(eval echo "~$SUDO_USER/.config/familia/hosts.local.yaml")
  if [ -f "$_ov" ]; then
    export FAMILIA_HOSTS_OVERLAY="$_ov"
  fi
fi

if [ "$STATUS" = 1 ]; then
  exec "$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" status
fi

if [ -z "${FAMILIA_HOSTS_OVERLAY:-}" ] && [ -f "${HOME}/.config/familia/hosts.local.yaml" ]; then
  export FAMILIA_HOSTS_OVERLAY="${HOME}/.config/familia/hosts.local.yaml"
fi

if [ "$(id -u 2>/dev/null || echo 1)" != 0 ]; then
  if [ "${FAMILIA_NSD_REEXEC:-}" != 1 ] && [ -t 0 ] && command -v sudo >/dev/null 2>&1; then
    say "elevating to root (sudo) for NSD install on this hub..."
    _nsd_args="--graph $GRAPH"
    [ -n "$LISTEN" ] && _nsd_args="$_nsd_args --listen $LISTEN"
    [ "$DRY" = 1 ] && _nsd_args="$_nsd_args --dry-run"
    # shellcheck disable=SC2086
    exec sudo -E env FAMILIA_HOSTS_OVERLAY="${FAMILIA_HOSTS_OVERLAY:-}" FAMILIA_NSD_REEXEC=1 \
      sh "$ROOT/install/lib/nsd-familia.sh" $_nsd_args
  fi
  say "NSD deploy needs root on the authoritative hub."
  say "  sudo familia dns nsd"
  say "  familia dns status   (no sudo)"
  exit 1
fi

emit() {
  # shellcheck disable=SC2086
  "$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" "$@"
}

_deploy_vars=$(
  "$PYTHON" - "$ROOT" "$GRAPH" "$LISTEN" 2>&1 <<'PY'
import os, sys
sys.path.insert(0, os.path.join(sys.argv[1], "scripts"))
import emit_dns_zone as edz
import hosts_overlay as ho
root, graph_path, listen = sys.argv[1], sys.argv[2], sys.argv[3]
env = os.environ.copy()
g = ho.load_graph_with_overlay(graph_path, environ=env)
ov = ho.load_overlay(graph_path=graph_path, environ=env)
etcdir, main, frag, zone = edz.nsd_deploy_paths()
hub = listen or edz.authoritative_hub_ip(edz.dns_config(ov), g, ov)
if not hub:
    raise SystemExit(
        "emit_dns_zone: set dns.authoritative_addr in hosts.local.yaml "
        "or pass --listen ADDR (e.g. --listen 192.168.4.29)"
    )
z = edz.normalize_zone(edz.dns_config(ov)["zone"])
print(f'ETCDIR="{etcdir}"')
print(f'MAIN_CONF="{main}"')
print(f'FRAG_CONF="{frag}"')
print(f'ZONEFILE="{zone}"')
print(f'HUB="{hub}"')
print(f'ZONE="{z}"')
PY
) || die "$_deploy_vars" 2
eval "$_deploy_vars"
: "${HUB:?nsd-familia: hub IP missing (set dns.authoritative_addr or --listen)}"
: "${ZONE:?nsd-familia: zone name missing}"
: "${ZONEFILE:?nsd-familia: zonefile path missing}"
: "${FRAG_CONF:?nsd-familia: NSD fragment path missing}"
: "${MAIN_CONF:?nsd-familia: NSD main config path missing}"

install_pkg() {
  if command -v nsd >/dev/null 2>&1; then
    say "NSD already on PATH"
    return 0
  fi
  if command -v pkg >/dev/null 2>&1; then
    [ "$DRY" = 1 ] && { say "[dry-run] pkg install -y nsd"; return 0; }
    pkg install -y nsd || die "pkg install nsd failed" 2
    return 0
  fi
  if command -v apt-get >/dev/null 2>&1; then
    [ "$DRY" = 1 ] && { say "[dry-run] apt-get install -y nsd"; return 0; }
    apt-get install -y nsd || die "apt-get install nsd failed" 2
    return 0
  fi
  if command -v dnf >/dev/null 2>&1; then
    [ "$DRY" = 1 ] && { say "[dry-run] dnf install -y nsd"; return 0; }
    dnf install -y nsd || die "dnf install nsd failed" 2
    return 0
  fi
  die "install nsd from your package manager, then re-run" 2
}

ensure_main_include() {
  BEGIN='# >>> familia-nsd >>>'
  END='# <<< familia-nsd <<<'
  INC_LINE="include: \"$FRAG_CONF\""
  # Debian/Ubuntu ship include: "/etc/nsd/nsd.conf.d/*.conf" — fragment alone is enough.
  if [ -f "$MAIN_CONF" ] && grep -Eq 'nsd\.conf\.d/\*\.conf' "$MAIN_CONF" 2>/dev/null; then
    say "distro $MAIN_CONF already includes $(dirname -- "$FRAG_CONF")/*.conf (wrote $(basename -- "$FRAG_CONF"))"
    return 0
  fi
  if [ -f "$MAIN_CONF" ] && grep -Fq 'familia-nsd' "$MAIN_CONF" 2>/dev/null; then
    say "main config already includes familia ($MAIN_CONF)"
    return 0
  fi
  if [ "$DRY" = 1 ]; then
    say "[dry-run] ensure include in $MAIN_CONF"
    return 0
  fi
  mkdir -p "$(dirname -- "$MAIN_CONF")"
  if [ ! -f "$MAIN_CONF" ]; then
    printf '%s\n' "# minimal NSD config (familia)" "$BEGIN" "$INC_LINE" "$END" >"$MAIN_CONF"
  else
    printf '\n%s\n%s\n%s\n' "$BEGIN" "$INC_LINE" "$END" >>"$MAIN_CONF"
  fi
  say "included $FRAG_CONF from $MAIN_CONF"
}

write_zone_and_conf() {
  NSARG="--nsd-addr $HUB"
  if [ "$DRY" = 1 ]; then
    say "[dry-run] write $ZONEFILE and $FRAG_CONF (listen $HUB)"
    return 0
  fi
  mkdir -p "$(dirname -- "$ZONEFILE")" "$(dirname -- "$FRAG_CONF")"
  # shellcheck disable=SC2086
  emit zone $NSARG >"$ZONEFILE"
  chmod 644 "$ZONEFILE"
  # shellcheck disable=SC2086
  emit nsd-conf --zonefile "$ZONEFILE" --listen "$HUB" $NSARG >"$FRAG_CONF"
  chmod 644 "$FRAG_CONF"
  say "wrote $ZONEFILE"
  say "wrote $FRAG_CONF"
}

check_and_reload() {
  CHECKZONE=$(command -v nsd-checkzone 2>/dev/null || true)
  CHECKCONF=$(command -v nsd-checkconf 2>/dev/null || true)
  CTL=$(command -v nsd-control 2>/dev/null || true)
  if [ "$DRY" = 1 ]; then
    say "[dry-run] nsd-checkzone / nsd-checkconf / service reload"
    return 0
  fi
  if [ -n "$CHECKZONE" ]; then
    "$CHECKZONE" "$ZONE" "$ZONEFILE" || die "nsd-checkzone failed" 2
  fi
  if [ -n "$CHECKCONF" ]; then
    "$CHECKCONF" -v "$MAIN_CONF" || die "nsd-checkconf failed" 2
  fi
  if command -v service >/dev/null 2>&1; then
    service nsd enable 2>/dev/null || true
    service nsd restart 2>/dev/null || service nsd start 2>/dev/null || true
  elif command -v systemctl >/dev/null 2>&1; then
    systemctl enable nsd 2>/dev/null || true
    systemctl restart nsd 2>/dev/null || systemctl start nsd 2>/dev/null || true
  elif command -v rcctl >/dev/null 2>&1; then
    rcctl enable nsd 2>/dev/null || true
    rcctl start nsd 2>/dev/null || true
  fi
  if [ -n "$CTL" ]; then
    "$CTL" reload 2>/dev/null || "$CTL" restart 2>/dev/null || true
  fi
}

install_pkg
write_zone_and_conf
ensure_main_include
check_and_reload

say "NSD deployed for zone $ZONE on $HUB:53"
say "  familia dns status"
say "  drill @$HUB miryam.$ZONE A"