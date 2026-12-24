#!/bin/sh
# Run as root on angel — dump PF/sysctl state relevant to DNS to the hub (192.168.4.29:53).
set -eu
HUB=${1:-192.168.4.29}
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
echo "=== query hub (UDP/TCP 53) ==="
drill -4 @"$HUB" miryam.familia A 2>&1 | tail -8 || true
drill -4 -T @"$HUB" miryam.familia A 2>&1 | tail -5 || true
nc -uzw2 "$HUB" 53 2>&1 || true
nc -vz -w2 "$HUB" 53 2>&1 || true