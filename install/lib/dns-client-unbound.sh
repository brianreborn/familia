#!/bin/sh
# dns-client-unbound.sh — FreeBSD local-unbound: forward *.zone → NSD hub.
#
# Run as root:
#   sudo sh install/lib/dns-client-unbound.sh
#   sudo sh install/lib/dns-client-unbound.sh --dry-run
#
# Hub: overlay dns.authoritative_addr or --listen ADDR.
# Prereqs: local_unbound, nameserver 127.0.0.1 in resolv.conf (prepended if needed).
set -eu

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
CHECKOUT=$ROOT
HUB_IP=
DRY=0
PYTHON=${PYTHON:-python3}

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) DRY=1 ;;
    --checkout) [ $# -ge 2 ] || exit 2; CHECKOUT=$2; shift ;;
    --listen|--hub) [ $# -ge 2 ] || exit 2; HUB_IP=$2; shift ;;
    -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
  shift
done

if [ "$(id -u)" != 0 ]; then
  echo "run as root: sudo sh $0" >&2
  exit 1
fi

_install_home() {
  if [ -n "${SUDO_USER:-}" ]; then
    getent passwd "$SUDO_USER" 2>/dev/null | cut -d: -f6 || echo "$HOME"
  else
    echo "$HOME"
  fi
}

OVERLAY=${FAMILIA_HOSTS_OVERLAY:-$(_install_home)/.config/familia/hosts.local.yaml}
export FAMILIA_HOSTS_OVERLAY="$OVERLAY"
GRAPH="$CHECKOUT/graph.yaml"
DEST=/var/unbound/conf.d/familia.conf
GEN="$CHECKOUT/generated/dns-install"

[ -f "$GRAPH" ] || { echo "missing $GRAPH" >&2; exit 1; }
command -v "$PYTHON" >/dev/null 2>&1 || { command -v python3 >/dev/null 2>&1 && PYTHON=python3; }
command -v "$PYTHON" >/dev/null 2>&1 || { echo "python3 required" >&2; exit 1; }

if [ -z "$HUB_IP" ]; then
  HUB_IP=$("$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" status --json 2>/dev/null \
    | "$PYTHON" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("hub_addr") or "")' 2>/dev/null || true)
fi
if [ -z "$HUB_IP" ]; then
  echo "set dns.authoritative_addr in hosts.local.yaml or pass --listen ADDR" >&2
  exit 1
fi

echo "=== familia split DNS (local-unbound) ==="
echo "  checkout: $CHECKOUT"
echo "  overlay:  $OVERLAY"
echo "  NSD hub:  $HUB_IP"
echo "  dest:     $DEST"
echo ""

mkdir -p "$GEN"
"$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" unbound-stub \
  --nsd-addr "$HUB_IP" >"$GEN/familia-unbound-stub.conf"

echo "--- unbound fragment ---"
sed 's/^/  /' "$GEN/familia-unbound-stub.conf"
echo ""

if [ "$DRY" = 1 ]; then
  echo "dry-run: not writing $DEST"
  exit 0
fi

install -d -m 755 /var/unbound/conf.d
install -m 644 "$GEN/familia-unbound-stub.conf" "$DEST"
echo "installed $DEST"

if command -v local-unbound-checkconf >/dev/null 2>&1; then
  local-unbound-checkconf
elif command -v unbound-checkconf >/dev/null 2>&1; then
  unbound-checkconf -c /var/unbound/unbound.conf
else
  echo "warning: no unbound-checkconf" >&2
fi

service local_unbound restart
echo "restarted local_unbound"

fix_resolv() {
  _res=/etc/resolv.conf
  [ -f "$_res" ] || return 0
  if ! grep -qx 'nameserver 127.0.0.1' "$_res" 2>/dev/null; then
    echo "warning: $_res has no nameserver 127.0.0.1 (local-unbound)" >&2
    return 0
  fi
  _first=$(awk '/^nameserver/{print $2; exit}' "$_res")
  [ "$_first" = "127.0.0.1" ] && return 0
  _bak="${_res}.bak-familia-dns"
  cp "$_res" "$_bak"
  {
    echo "# familia-dns: prepended by dns-client-unbound.sh ($(date -u +%Y-%m-%dT%H:%M:%SZ))"
    echo "nameserver 127.0.0.1"
    awk '!/^nameserver 127\.0\.0\.1$/ && !/^# familia-dns:/' "$_bak"
  } >"$_res"
  echo "prepended nameserver 127.0.0.1 in $_res (backup $_bak)"
}
fix_resolv

_fail=0
if command -v drill >/dev/null 2>&1; then
  if drill -4 @"$HUB_IP" miryam.familia A | grep -qE 'ANSWER SECTION:|IN[[:space:]]+A'; then
    echo "hub check: drill @$HUB_IP OK"
  else
    echo "hub check FAILED: open UDP/TCP 53 on hub for this host (install/lib/dns-hub-firewall.sh on hub)" >&2
    _fail=1
  fi
  if drill -4 @127.0.0.1 miryam.familia A | grep -qE '192\.168\.4\.|IN[[:space:]]+A'; then
    echo "local-unbound check: drill @127.0.0.1 OK"
  else
    echo "local-unbound check FAILED (see /var/log/messages for unbound)" >&2
    _fail=1
  fi
else
  host miryam.familia 127.0.0.1 2>/dev/null || _fail=1
fi
[ "$_fail" = 0 ] || exit 1
echo "Done."