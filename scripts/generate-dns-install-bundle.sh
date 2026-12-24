#!/bin/sh
# Write generated/dns-install/{familia.zone,familia-nsd.conf,familia-resolved.conf}
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
GRAPH=${GRAPH:-$ROOT/graph.yaml}
LISTEN=${LISTEN:-}
OUT="$ROOT/generated/dns-install"
mkdir -p "$OUT"
PYTHON=${PYTHON:-python3}

# sudo makes HOME=/root; keep the invoking user's overlay so the hub IP and A records stay.
if [ -z "${FAMILIA_HOSTS_OVERLAY:-}" ] && [ -n "${SUDO_USER:-}" ]; then
  _ov=$(eval echo "~$SUDO_USER/.config/familia/hosts.local.yaml")
  [ -f "$_ov" ] && export FAMILIA_HOSTS_OVERLAY="$_ov"
fi
if [ -z "${FAMILIA_HOSTS_OVERLAY:-}" ] && [ -f "${HOME}/.config/familia/hosts.local.yaml" ]; then
  export FAMILIA_HOSTS_OVERLAY="${HOME}/.config/familia/hosts.local.yaml"
fi

_nsd_extra="--zonefile /etc/nsd/familia.zone"
[ -n "$LISTEN" ] && _nsd_extra="$_nsd_extra --listen $LISTEN"

_zone_tmp=$(mktemp "${TMPDIR:-/tmp}/familia.zone.XXXXXX")
_nsd_tmp=$(mktemp "${TMPDIR:-/tmp}/familia-nsd.XXXXXX")
_res_tmp=$(mktemp "${TMPDIR:-/tmp}/familia-resolved.XXXXXX")
trap 'rm -f "$_zone_tmp" "$_nsd_tmp" "$_res_tmp"' EXIT

"$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" zone >"$_zone_tmp"
# shellcheck disable=SC2086
"$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" nsd-conf $_nsd_extra >"$_nsd_tmp"
"$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" resolved >"$_res_tmp"

[ -s "$_zone_tmp" ] || { echo "generate-dns-install-bundle: empty zone" >&2; exit 1; }
grep -q 'ip-address:' "$_nsd_tmp" || {
  echo "generate-dns-install-bundle: nsd-conf missing ip-address (set dns.authoritative_addr or LISTEN=)" >&2
  exit 1
}
[ -s "$_res_tmp" ] || { echo "generate-dns-install-bundle: empty resolved drop-in" >&2; exit 1; }

mv "$_zone_tmp" "$OUT/familia.zone"
mv "$_nsd_tmp" "$OUT/familia-nsd.conf"
mv "$_res_tmp" "$OUT/familia-resolved.conf"
trap - EXIT
echo "wrote $OUT/"