#!/bin/sh
# miryam-root-dns-hub.sh — run ON MIRYAM as root (hub DNS for *.familia)
#
# What this does:
#   1. Regenerates zone + configs from ~/familia graph + ~/.config/familia/hosts.local.yaml
#   2. Installs authoritative NSD on 192.168.4.29:53 only (not 0.0.0.0 — avoids systemd-resolved conflict)
#   3. Installs systemd-resolved drop-in: Domains=~familia → NSD hub; other names → router upstream
#   4. Restarts nsd + systemd-resolved and runs quick checks
#
# Review, then on miryam:
#   sudo sh /home/green/familia/install/lib/miryam-root-dns-hub.sh
#
# Dry-run (print paths, no system changes):
#   sudo sh /home/green/familia/install/lib/miryam-root-dns-hub.sh --dry-run
#
# Prereqs: nsd package installed (apt install nsd), green checkout at /home/green/familia
set -eu

CHECKOUT=/home/green/familia
HUB_IP=192.168.4.29
ZONE=familia
DRY=0
PYTHON=${PYTHON:-python3}

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) DRY=1 ;;
    --checkout) [ $# -ge 2 ] || { echo "usage: --checkout PATH" >&2; exit 2; }
                CHECKOUT=$2; shift ;;
    --listen) [ $# -ge 2 ] || { echo "usage: --listen ADDR" >&2; exit 2; }
              HUB_IP=$2; shift ;;
    -h|--help) sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown arg: $1" >&2; exit 2 ;;
  esac
  shift
done

if [ "$(id -u)" != 0 ]; then
  echo "run as root: sudo sh $0" >&2
  exit 1
fi

if [ ! -x "$CHECKOUT/familia" ] && [ ! -f "$CHECKOUT/scripts/emit_dns_zone.py" ]; then
  echo "familia checkout not found at $CHECKOUT" >&2
  exit 1
fi

OVERLAY=/home/green/.config/familia/hosts.local.yaml
export FAMILIA_HOSTS_OVERLAY="$OVERLAY"
GRAPH="$CHECKOUT/graph.yaml"

GEN="$CHECKOUT/generated/dns-install"
ZONE_FILE=/etc/nsd/familia.zone
NSD_FRAG=/etc/nsd/nsd.conf.d/familia.conf
RESOLVED_FRAG=/etc/systemd/resolved.conf.d/familia.conf

echo "=== familia hub DNS (miryam) ==="
echo "  checkout:  $CHECKOUT"
echo "  overlay:   $OVERLAY"
echo "  NSD bind:  ${HUB_IP}:53"
echo "  zone:      $ZONE"
echo "  dry-run:   $DRY"
echo ""

if [ ! -f "$OVERLAY" ]; then
  echo "warning: overlay missing ($OVERLAY); hub IP may fall back to graph only" >&2
fi

command -v "$PYTHON" >/dev/null 2>&1 || { echo "python3 required" >&2; exit 1; }
command -v nsd >/dev/null 2>&1 || { echo "install nsd first: apt install nsd" >&2; exit 1; }

mkdir -p "$GEN"
"$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" zone >"$GEN/familia.zone"
"$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" nsd-conf \
  --listen "$HUB_IP" --zonefile "$ZONE_FILE" >"$GEN/familia-nsd.conf"
"$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" resolved >"$GEN/familia-resolved.conf"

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
  drill @"$HUB_IP" miryam."$ZONE" A || true
fi
if command -v resolvectl >/dev/null 2>&1; then
  resolvectl query miryam."$ZONE" || true
fi
echo ""
echo "Done. Apps using systemd-resolved should resolve *.${ZONE} via the hub."