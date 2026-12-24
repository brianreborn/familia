#!/bin/sh
# Write generated/dns-install/{familia.zone,familia-nsd.conf,familia-resolved.conf}
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
GRAPH=${GRAPH:-$ROOT/graph.yaml}
LISTEN=${LISTEN:-}
OUT="$ROOT/generated/dns-install"
mkdir -p "$OUT"
PYTHON=${PYTHON:-python3}
_nsd_extra="--zonefile /etc/nsd/familia.zone"
[ -n "$LISTEN" ] && _nsd_extra="$_nsd_extra --listen $LISTEN"
"$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" zone >"$OUT/familia.zone"
# shellcheck disable=SC2086
"$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" nsd-conf $_nsd_extra >"$OUT/familia-nsd.conf"
"$PYTHON" "$ROOT/scripts/emit_dns_zone.py" --graph "$GRAPH" resolved >"$OUT/familia-resolved.conf"
echo "wrote $OUT/"