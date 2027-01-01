#!/bin/sh
# Point this host's OS resolver at the familia NSD hub (split DNS).
#
#   sudo sh install/lib/dns-client-local.sh
#   sudo sh install/lib/dns-client-local.sh --dry-run
#
# FreeBSD / local-unbound → dns-client-unbound.sh
# Linux systemd-resolved → resolved-familia.sh
# Termux → install/termux/dns-local.sh
set -eu

ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)

if [ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux ]; then
  exec sh "$ROOT/install/termux/dns-local.sh" "$@"
fi

if [ -x /usr/sbin/local-unbound ] || [ -f /var/unbound/unbound.conf ]; then
  exec sh "$ROOT/install/lib/dns-client-unbound.sh" "$@"
fi

if [ -d /run/systemd/system ] && command -v resolvectl >/dev/null 2>&1; then
  exec sh "$ROOT/install/lib/resolved-familia.sh" "$@"
fi

echo "dns-client-local: no local-unbound, systemd-resolved, or Termux resolver path found" >&2
exit 1
