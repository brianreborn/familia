#!/bin/sh
# Install passwordless sudo for familia DNS hub scripts (optional; hub hosts only).
# Edit install/lib/sudoers-familia-dns.example paths to match your checkout, then:
#   sudo sh install/lib/dns-sudoers-install.sh
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
SRC="$ROOT/install/lib/sudoers-familia-dns.example"
DEST=/etc/sudoers.d/familia-dns
[ -f "$SRC" ] || { echo "missing $SRC" >&2; exit 1; }
if [ "$(id -u)" != 0 ]; then
  exec sudo sh "$0" "$@"
fi
install -m 440 "$SRC" "$DEST"
visudo -c -f "$DEST"
echo "OK: $DEST (edit sudoers example if checkout path is not /home/green/familia)"