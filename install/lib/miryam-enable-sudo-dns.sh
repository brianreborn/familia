#!/bin/sh
# One-time on miryam (needs your sudo password once): passwordless familia DNS scripts for green.
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." && pwd)
SRC="$ROOT/install/lib/sudoers-familia-dns.example"
DEST=/etc/sudoers.d/familia-dns
[ -f "$SRC" ] || { echo "missing $SRC" >&2; exit 1; }
sudo install -m 440 "$SRC" "$DEST"
sudo visudo -c -f "$DEST"
echo "OK: $DEST (passwordless DNS install for green)"