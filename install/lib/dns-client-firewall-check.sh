#!/bin/sh
# Run as root on a DNS client — dump PF/sysctl state relevant to queries to the NSD hub.
# Usage: sudo sh install/lib/dns-client-firewall-check.sh [HUB_IP]
set -eu
HUB=${1:-}
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
PYTHON=${PYTHON:-python3}
CHECKOUT=$ROOT
GRAPH="$CHECKOUT/graph.yaml"

if [ -z "$HUB" ] && [ -f "$GRAPH" ]; then
  HUB=$("$PYTHON" "$CHECKOUT/scripts/emit_dns_zone.py" --graph "$GRAPH" status --json 2>/dev/null \
    | "$PYTHON" -c 'import json,sys; d=json.load(sys.stdin); print(d.get("hub_addr") or "")' 2>/dev/null || true)
fi
HUB=${HUB:-?}

echo "=== sysctl (security / pf) ==="
sysctl kern.securelevel security.bsd.securelevel 2>/dev/null || true
sysctl net.pf.default_to_drop net.pf.filter_local 2>/dev/null || true
echo ""
echo "=== pf ==="
pfctl -si 2>/dev/null || pfctl -s info
echo "--- rules ---"
pfctl -sr 2>/dev/null || pfctl -s rules
echo ""
echo "=== rc.conf pf ==="
grep -E '^pf_' /etc/rc.conf /etc/rc.conf.local 2>/dev/null || true
echo ""
echo "=== query hub (UDP/TCP 53) HUB=$HUB ==="
drill -4 @"$HUB" miryam.familia A 2>&1 | tail -8 || true
drill -4 -T @"$HUB" miryam.familia A 2>&1 | tail -5 || true
nc -uzw2 "$HUB" 53 2>&1 || true
nc -vz -w2 "$HUB" 53 2>&1 || true