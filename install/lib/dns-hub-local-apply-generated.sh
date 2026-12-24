#!/bin/sh
# Apply ~/familia/generated/dns-install/* with sudo (after generate-dns-install-bundle.sh).
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
MK_TAG=familia-dns; . "$ROOT/lib/msg.mk"
GEN="${FAMILIA_DNS_INSTALL_DIR:-$ROOT/generated/dns-install}"
[ -f "$GEN/familia.zone" ] || die "missing $GEN/familia.zone (run: sh scripts/generate-dns-install-bundle.sh)" 2
[ -s "$GEN/familia-nsd.conf" ] || die "empty $GEN/familia-nsd.conf — regenerate as the checkout owner (not sudo) so overlay dns.authoritative_addr is visible" 2
grep -q 'ip-address:' "$GEN/familia-nsd.conf" || die "$GEN/familia-nsd.conf has no ip-address: bind; refusing to install (NSD would bind 0.0.0.0:53)" 2
[ "$(id -u)" != 0 ] && exec sudo sh "$0" "$@"

install -d -m 755 /etc/nsd/nsd.conf.d /etc/systemd/resolved.conf.d
install -m 644 "$GEN/familia.zone" /etc/nsd/familia.zone
install -m 644 "$GEN/familia-nsd.conf" /etc/nsd/nsd.conf.d/familia.conf
if [ -f "$GEN/familia-resolved.conf" ]; then
  install -m 644 "$GEN/familia-resolved.conf" /etc/systemd/resolved.conf.d/familia.conf
fi

CHECKZONE=$(command -v nsd-checkzone 2>/dev/null || true)
CHECKCONF=$(command -v nsd-checkconf 2>/dev/null || true)
[ -n "$CHECKZONE" ] && "$CHECKZONE" familia /etc/nsd/familia.zone
[ -n "$CHECKCONF" ] && "$CHECKCONF" -v /etc/nsd/nsd.conf

systemctl enable nsd 2>/dev/null || true
systemctl restart nsd
systemctl restart systemd-resolved
resolvectl flush-caches 2>/dev/null || true

say "NSD + resolved installed; try: resolvectl query miryam.familia"