#!/bin/sh
# Hub host: authoritative NSD (LAN-bound :53) + systemd-resolved split DNS for *.zone.
# Usage: sudo sh install/lib/dns-hub-local.sh [--graph PATH] [--listen ADDR]
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
MK_TAG=familia-dns; . "$ROOT/lib/msg.mk"

GRAPH=$ROOT/graph.yaml
LISTEN=
DRY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --graph) [ $# -ge 2 ] || die "--graph needs a path" 2; GRAPH=$2; shift ;;
    --graph=*) GRAPH=${1#--graph=} ;;
    --listen) [ $# -ge 2 ] || die "--listen needs an address" 2; LISTEN=$2; shift ;;
    --listen=*) LISTEN=${1#--listen=} ;;
    --dry-run|-n) DRY=1 ;;
    -h|--help)
      echo "Usage: sudo sh install/lib/dns-hub-local.sh [--graph PATH] [--listen HUB_IP]"
      exit 0
      ;;
    *) die "unknown argument '$1'" 2 ;;
  esac
  shift
done

_nsd_args="--graph $GRAPH"
[ -n "$LISTEN" ] && _nsd_args="$_nsd_args --listen $LISTEN"
[ "$DRY" = 1 ] && _nsd_args="$_nsd_args --dry-run"

# shellcheck disable=SC2086
sh "$ROOT/install/lib/nsd-familia.sh" $_nsd_args
# shellcheck disable=SC2086
sh "$ROOT/install/lib/resolved-familia.sh" --graph "$GRAPH" $([ "$DRY" = 1 ] && echo --dry-run)

say "hub-local DNS install pass complete (NSD + systemd-resolved)"