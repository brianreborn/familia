#!/bin/sh
# Install the FreeBSD qualification jail scripts. Run as root, by a person:
#   sh install-familia-jail.sh USER
# USER is the account that runs swarm-pull; it owns the work directory the
# jail mounts read-only. This installer never edits sudoers: add the one
# line printed at the end yourself (visudo -f ...). ASCII only.
set -eu
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ $# -eq 1 ] || { echo "usage: sh install-familia-jail.sh USER" >&2; exit 64; }
USER_NAME=$1
id "$USER_NAME" >/dev/null 2>&1 || { echo "no such user" >&2; exit 1; }
SRC=$(cd "$(dirname "$0")" && pwd)
LIBEXEC=/usr/local/libexec/familia-jail
BASE=/var/familia-qual

install -d -o root -g wheel -m 0755 "$LIBEXEC" "$BASE" "$BASE/root"
install -o root -g wheel -m 0755 "$SRC/familia-jail-create" "$LIBEXEC/familia-jail-create"
install -o root -g wheel -m 0755 "$SRC/familia-jail-remove" "$LIBEXEC/familia-jail-remove"
install -o root -g wheel -m 0644 "$SRC/familia-jail-lib.sh" "$LIBEXEC/familia-jail-lib.sh"
# The one place the user writes: the job file and the runner, mounted read-only into the jail.
install -d -o "$USER_NAME" -g "$(id -gn "$USER_NAME")" -m 0755 "$BASE/work"

echo "installed. Add this line with visudo -f /usr/local/etc/sudoers.d/familia-jail :"
echo "$USER_NAME ALL=(root) NOPASSWD: $LIBEXEC/familia-jail-create \"\", $LIBEXEC/familia-jail-remove \"\""
