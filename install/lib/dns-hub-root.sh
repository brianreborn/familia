#!/bin/sh
# dns-hub-root.sh — authoritative hub: NSD (LAN-bound :53) + systemd-resolved split DNS.
#
# Run as root on the DNS hub host:
#   sudo sh install/lib/dns-hub-root.sh
#   sudo sh install/lib/dns-hub-root.sh --dry-run
#
# Hub IP: overlay dns.authoritative_addr or --listen ADDR.
# Prereqs: nsd package (apt/pkg install nsd), familia checkout.
set -eu

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
CHECKOUT=$ROOT
HUB_IP=
ZONE=familia
DRY=0
PYTHON=${PYTHON:-python3}

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) DRY=1 ;;
    --checkout) [ $# -ge 2 ] || { echo "usage: --checkout PATH" >&2; exit 2; }
                CHECKOUT=$2; shift ;;
    --listen|--hub) [ $# -ge 2 ] || { echo "usage: --listen ADDR" >&2; exit 2; }
              HUB_IP=$2; shift ;;
    -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
  shift
done

if [ "$(id -u)" != 0 ]; then
  echo "run as root: sudo sh $0" >&2
  exit 1
fi

if [ ! -f "$CHECKOUT/scripts/emit_dns_zone.py" ]; then
  echo "familia checkout not found at $CHECKOUT" >&2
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

GEN="$CHECKOUT/generated/dns-install"
ZONE_FILE=/etc/nsd/familia.zone
NSD_FRAG=/etc/nsd/nsd.conf.d/familia.conf
RESOLVED_FRAG=/etc/systemd/resolved.conf.d/familia.conf

command -v "$PYTHON" >/dev/null 2>&1 || { echo "python3 required" >&2; exit 1; }

if [ -z "$HUB_IP" ]; then
  HUB_IP=$("$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" status --json 2>/dev/null \
    | "$PYTHON" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("hub_addr") or "")' 2>/dev/null || true)
fi
if [ -z "$HUB_IP" ]; then
  echo "set dns.authoritative_addr in hosts.local.yaml or pass --listen ADDR" >&2
  exit 1
fi

echo "=== familia hub DNS ==="
echo "  checkout:  $CHECKOUT"
echo "  overlay:   $OVERLAY"
echo "  NSD bind:  ${HUB_IP}:53"
echo "  zone:      $ZONE"
echo "  dry-run:   $DRY"
echo ""

if [ ! -f "$OVERLAY" ]; then
  echo "warning: overlay missing ($OVERLAY); hub IP may fall back to graph only" >&2
fi

command -v nsd >/dev/null 2>&1 || { echo "install nsd first: apt install nsd" >&2; exit 1; }

mkdir -p "$GEN"
"$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" zone >"$GEN/familia.zone"
"$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" nsd-conf \
  --listen "$HUB_IP" --zonefile "$ZONE_FILE" >"$GEN/familia-nsd.conf"
"$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" resolved >"$GEN/familia-resolved.conf"
grep -q 'ip-address:' "$GEN/familia-nsd.conf" || {
  echo "nsd-conf missing ip-address; not installing" >&2
  exit 1
}

echo "Generated (review):"
echo "  $GEN/familia.zone"
echo "  $GEN/familia-nsd.conf"
echo "  $GEN/familia-resolved.conf"
echo ""
echo "--- NSD fragment ---"
sed 's/^/  /' "$GEN/familia-nsd.conf"
echo "--- resolved drop-in ---"
sed 's/^/  /' "$GEN/familia-resolved.conf"
echo ""

if [ "$DRY" = 1 ]; then
  echo "dry-run: no files under /etc, no service restart"
  exit 0
fi

install -d -m 755 /etc/nsd/nsd.conf.d /etc/systemd/resolved.conf.d
install -m 644 "$GEN/familia.zone" "$ZONE_FILE"
install -m 644 "$GEN/familia-nsd.conf" "$NSD_FRAG"
install -m 644 "$GEN/familia-resolved.conf" "$RESOLVED_FRAG"

echo "Installed:"
echo "  $ZONE_FILE"
echo "  $NSD_FRAG"
echo "  $RESOLVED_FRAG"

if command -v nsd-checkzone >/dev/null 2>&1; then
  nsd-checkzone "$ZONE" "$ZONE_FILE"
fi
if command -v nsd-checkconf >/dev/null 2>&1; then
  nsd-checkconf -v /etc/nsd/nsd.conf
fi

systemctl enable nsd 2>/dev/null || true
systemctl restart nsd
systemctl is-active nsd || { echo "nsd failed; journalctl -u nsd -n 30" >&2; exit 1; }

systemctl restart systemd-resolved
resolvectl flush-caches 2>/dev/null || true

echo ""
echo "=== checks ==="
if command -v drill >/dev/null 2>&1; then
  drill @"$HUB_IP" "miryam.$ZONE" A 2>/dev/null || drill @"$HUB_IP" "ns1.$ZONE" A 2>/dev/null || true
fi
if command -v resolvectl >/dev/null 2>&1; then
  resolvectl query "miryam.$ZONE" 2>/dev/null || true
fi
echo ""
echo "Done. Install dns-hub-firewall.sh on the hub if LAN clients cannot reach :53."
echo "Apps using systemd-resolved should resolve *.${ZONE} via the hub."