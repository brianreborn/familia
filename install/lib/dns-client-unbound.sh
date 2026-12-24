#!/bin/sh
# dns-client-unbound.sh — local-unbound: forward *.zone → NSD hub.
#
# Run as root:
#   sudo sh install/lib/dns-client-unbound.sh
#   sudo sh install/lib/dns-client-unbound.sh --dry-run
#
# Hub: overlay dns.authoritative_addr, advisory-hosts.yaml, or --listen ADDR.
# The unsigned internal zone needs domain-insecure or the validator SERVFAILs.
set -eu

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
CHECKOUT=$ROOT
HUB_IP=
DRY=0
PYTHON=${PYTHON:-}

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
if [ -z "$PYTHON" ] || ! "$PYTHON" -c 'import sys' >/dev/null 2>&1; then
  PYTHON=
  for _c in python3.11 python3 /usr/local/bin/python3; do
    if command -v "$_c" >/dev/null 2>&1 && "$_c" -c 'import sys' >/dev/null 2>&1; then
      PYTHON=$_c
      break
    fi
  done
fi
[ -n "$PYTHON" ] || { echo "python3 required" >&2; exit 1; }

if [ -z "$HUB_IP" ]; then
  HUB_IP=$("$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" status --json 2>/dev/null \
    | "$PYTHON" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("hub_addr") or "")' 2>/dev/null || true)
fi
if [ -z "$HUB_IP" ]; then
  echo "set dns.authoritative_addr in hosts.local.yaml or config/dns/advisory-hosts.yaml, or pass --listen ADDR" >&2
  exit 1
fi

ZONE=$("$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" status --json 2>/dev/null \
  | "$PYTHON" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("zone") or "familia")' 2>/dev/null || echo familia)
PROBE="miryam.${ZONE}"

echo "=== familia split DNS (local-unbound) ==="
echo "  checkout: $CHECKOUT"
echo "  overlay:  $OVERLAY"
echo "  NSD hub:  $HUB_IP"
echo "  dest:     $DEST"
echo ""

mkdir -p "$GEN"
"$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" unbound-stub \
  --nsd-addr "$HUB_IP" >"$GEN/familia-unbound-stub.conf"
grep -q 'domain-insecure:' "$GEN/familia-unbound-stub.conf" || {
  echo "unbound fragment missing domain-insecure (unsigned zone would SERVFAIL)" >&2
  exit 1
}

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
  unbound-checkconf /var/unbound/unbound.conf
else
  echo "warning: no unbound-checkconf" >&2
fi

if [ -x /usr/sbin/service ]; then
  /usr/sbin/service local_unbound restart
elif command -v service >/dev/null 2>&1; then
  service local_unbound restart
else
  echo "warning: could not restart local_unbound" >&2
fi
echo "restarted local_unbound"

if [ -x /usr/sbin/local-unbound-control ]; then
  /usr/sbin/local-unbound-control flush_zone "$ZONE" >/dev/null 2>&1 || true
  /usr/sbin/local-unbound-control flush_infra "$HUB_IP" >/dev/null 2>&1 || true
fi

_prepend_loopback() {
  _res=$1
  [ -e "$_res" ] || return 0
  _real=$_res
  if [ -L "$_res" ]; then
    _real=$(readlink "$_res" 2>/dev/null || echo "$_res")
    case "$_real" in
      /*) ;;
      *) _real=$(dirname -- "$_res")/$_real ;;
    esac
  fi
  [ -f "$_real" ] || return 0
  _first=$(awk '/^nameserver/{print $2; exit}' "$_real" 2>/dev/null || true)
  [ "$_first" = "127.0.0.1" ] && return 0
  _bak="${_real}.bak-familia-dns"
  cp "$_real" "$_bak"
  {
    echo "# familia-dns: prepended by dns-client-unbound.sh ($(date -u +%Y-%m-%dT%H:%M:%SZ))"
    echo "nameserver 127.0.0.1"
    awk '!/^nameserver 127\.0\.0\.1$/ && !/^# familia-dns:/' "$_bak"
  } >"$_real"
  echo "prepended nameserver 127.0.0.1 in $_real (backup $_bak)"
}

_prepend_loopback /etc/resolv.conf
_prepend_loopback /compat/linux/etc/resolv.conf
_prepend_loopback /compat/linux/run/systemd/resolve/stub-resolv.conf
_prepend_loopback /run/systemd/resolve/stub-resolv.conf

_answer_ok() {
  # drill on FreeBSD uses -p for port; libc getaddrinfo uses resolv.conf.
  if command -v drill >/dev/null 2>&1; then
    drill -4 @"$1" "$PROBE" A 2>/dev/null | grep -qE 'IN[[:space:]]+A'
  else
    "$PYTHON" -c "import socket; socket.getaddrinfo('$PROBE', None)" >/dev/null 2>&1
  fi
}

_fail=0
if _answer_ok "$HUB_IP"; then
  echo "hub check: $PROBE @$HUB_IP OK"
else
  echo "hub check FAILED: open UDP/TCP 53 on hub for this host (install/lib/dns-hub-firewall.sh on hub)" >&2
  _fail=1
fi
if command -v drill >/dev/null 2>&1 && drill -4 @127.0.0.1 "$PROBE" A 2>/dev/null | grep -qE 'IN[[:space:]]+A'; then
  echo "local-unbound check: drill @127.0.0.1 OK"
else
  echo "local-unbound check FAILED (unsigned zone needs domain-insecure; see /var/log/messages)" >&2
  _fail=1
fi
if "$PYTHON" -c "import socket; socket.getaddrinfo('$PROBE', None)" >/dev/null 2>&1; then
  echo "libc check: $PROBE resolves"
else
  echo "libc check FAILED: this personality's resolv.conf is not using local-unbound" >&2
  _fail=1
fi
[ "$_fail" = 0 ] || exit 1
echo "Done."
