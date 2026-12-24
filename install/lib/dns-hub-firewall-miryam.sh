#!/bin/sh
# miryam: allow LAN → NSD on hub IP (UFW/iptables). Run once as root on miryam.
# Required when host firewall blocks inbound UDP/TCP 53 to the hub address.
#
#   sudo sh install/lib/dns-hub-firewall-miryam.sh
set -eu
MK_TAG=familia-dns-fw
say() { printf '%s: %s\n' "$MK_TAG" "$*"; }

[ "$(id -u)" = 0 ] || exec sudo sh "$0" "$@"

chmod +x "$0" 2>/dev/null || true

LAN=${FAMILIA_DNS_LAN:-192.168.4.0/22}
HUB=${FAMILIA_DNS_HUB:-192.168.4.29}

if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi active; then
  say "ufw: allow DNS to hub from $LAN"
  ufw allow from "$LAN" to "$HUB" port 53 proto udp comment 'familia NSD'
  ufw allow from "$LAN" to "$HUB" port 53 proto tcp comment 'familia NSD tcp'
  ufw status numbered | tail -10
  exit 0
fi

if command -v iptables >/dev/null 2>&1; then
  say "iptables: INPUT allow $LAN -> :53"
  iptables -I INPUT -p udp -s "$LAN" -d "$HUB" --dport 53 -j ACCEPT
  iptables -I INPUT -p tcp -s "$LAN" -d "$HUB" --dport 53 -j ACCEPT
  exit 0
fi

say "no ufw/iptables handler; open UDP/TCP 53 on $HUB from $LAN manually"
exit 1