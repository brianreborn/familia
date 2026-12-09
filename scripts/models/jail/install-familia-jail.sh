#!/bin/sh
# familia-jail-setup: one-shot setup for the FreeBSD qualification jail.
# Run as root, by a person, after reading it:   sh install-familia-jail.sh USER
# (USER = the account that runs swarm-pull.) It does exactly this:
#   1. installs familia-jail-create, familia-jail-remove (root:wheel 0555) and
#      familia-jail-lib.sh (root:wheel 0444) into /usr/local/libexec/familia-jail
#      (root:wheel 0755), from the copies embedded below;
#   2. creates /var/familia-qual (root:wheel 0755), its root/ and backup/
#      directories, and work/ owned by USER (mounted read-only into the jail);
#   3. writes /usr/local/etc/sudoers.d/familia-jail allowing USER to run only
#      those two scripts, NOPASSWD, with an empty argument list (""), after
#      checking the candidate with visudo -cf (and the whole config again).
# Idempotent: unchanged files are left alone, a changed existing file is
# copied to /var/familia-qual/backup first. It never creates or runs a jail.
# The embedded scripts must equal scripts/models/jail/* in the repo (a test
# checks this). ASCII only.
set -eu
umask 077
PATH=/sbin:/bin:/usr/sbin:/usr/bin:/usr/local/sbin:/usr/local/bin
export PATH
[ "$(id -u)" = 0 ] || { echo "run as root" >&2; exit 1; }
[ $# -eq 1 ] || { echo "usage: sh install-familia-jail.sh USER" >&2; exit 64; }
SWARM_USER=$1
id "$SWARM_USER" >/dev/null 2>&1 || { echo "no such user: $SWARM_USER" >&2; exit 1; }
case "$SWARM_USER" in *[!A-Za-z0-9._-]*|"") echo "bad user name" >&2; exit 1 ;; esac
[ "$SWARM_USER" != root ] || { echo "refusing root" >&2; exit 1; }

LIBEXEC=/usr/local/libexec/familia-jail
BASE=/var/familia-qual
SUDOERS=/usr/local/etc/sudoers.d/familia-jail
VISUDO=/usr/local/sbin/visudo
TS=$(date +%Y%m%d-%H%M%S)

[ -x "$VISUDO" ] || { echo "visudo not found at $VISUDO" >&2; exit 1; }
[ -d /usr/local/etc/sudoers.d ] || { echo "no /usr/local/etc/sudoers.d" >&2; exit 1; }
grep -Eq '^[#@]includedir[[:space:]]+/usr/local/etc/sudoers\.d' /usr/local/etc/sudoers \
    || echo "warning: /usr/local/etc/sudoers does not include sudoers.d; the rule would be inert" >&2

TMP=$(mktemp -d /tmp/familia-jail-setup.XXXXXX)
trap 'rm -rf "$TMP"' EXIT HUP INT TERM

install -d -o root -g wheel -m 0755 "$LIBEXEC" "$BASE" "$BASE/root"
install -d -o root -g wheel -m 0700 "$BASE/backup"
install -d -o "$SWARM_USER" -g "$(id -gn "$SWARM_USER")" -m 0755 "$BASE/work"

# put CANDIDATE DEST MODE: install when different, backing up the old one.
put() {
    cand=$1 dest=$2 mode=$3
    LAST_BAK=
    CHANGED=
    if [ -f "$dest" ] && cmp -s "$cand" "$dest" \
        && [ "$(stat -f %Lp "$dest")" = "${mode#0}" ] && [ "$(stat -f %Su:%Sg "$dest")" = root:wheel ]; then
        echo "unchanged: $dest"
        return 0
    fi
    if [ -e "$dest" ]; then
        bak=$BASE/backup/$(basename "$dest").$TS
        cp -p "$dest" "$bak"
        LAST_BAK=$bak
        echo "backup: $bak"
    fi
    install -o root -g wheel -m "$mode" "$cand" "$dest"
    CHANGED=1
    echo "installed: $dest"
}

cat > "$TMP/familia-jail-create" <<'EOF_FJ_create'
#!/bin/sh
# familia-jail-create: run the qualification code worker inside the fixed
# jail "familia-qual", in the foreground, on the caller's stdin and stdout.
# Takes NO arguments. Every name, path and parameter is fixed in this file
# and in familia-jail-lib.sh. Install root:wheel 0755 in a root-owned
# directory (see scripts/models/jail/README.md); allow it in sudoers with an
# empty argument list.
#
# The jail: no network (ip4 and ip6 disabled), no children, securelevel 3,
# not persistent, runs as nobody, sees only read-only system directories, a
# private devfs and the work directory mounted read-only. No exec.prestart,
# exec.poststart, exec.start or any other hook is used. The jail ends when
# the worker exits; the EXIT trap removes it again and unmounts everything.
LIB=/usr/local/libexec/familia-jail/familia-jail-lib.sh
[ -f "$LIB" ] || { echo "familia-jail-create: missing $LIB" >&2; exit 1; }
# shellcheck source=/dev/null
. "$LIB"

[ $# -eq 0 ] || { echo "familia-jail-create: takes no arguments" >&2; exit 64; }
[ "$(id -u)" = 0 ] || die "must run as root through sudo"
LOCKD=$BASE/lock.d
check_layout

# One run at a time: an atomic mkdir lock; a lock whose pid is gone is stale.
if ! mkdir "$LOCKD" 2>/dev/null; then
    old=$(cat "$LOCKD/pid" 2>/dev/null)
    if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then
        die "another run is active"
    fi
    rm -rf "$LOCKD"
    mkdir "$LOCKD" || die "cannot take the lock"
fi
echo $$ > "$LOCKD/pid"

trap 'jail_cleanup; rm -rf "$LOCKD"' EXIT
trap 'exit 143' HUP INT TERM

jail_cleanup

for m in $RO_MOUNTS; do
    mkdir -p "$ROOT$m" || die "cannot create $ROOT$m"
    mount -t nullfs -o ro,nosuid "$m" "$ROOT$m" || die "cannot mount $m"
done
mkdir -p "$ROOT/work" "$ROOT/dev" || die "cannot create mount points"
# The jail looks up exec.jail_user in the jail's own /etc/passwd, so put a
# fixed minimal one in the root-owned root (no mount of the host /etc).
mkdir -p "$ROOT/etc" || die "cannot create $ROOT/etc"
chmod 0755 "$ROOT/etc"
printf '%s\n' 'nobody:*:65534:65534:Unprivileged user:/nonexistent:/usr/sbin/nologin' > "$ROOT/etc/passwd"
printf '%s\n' 'nobody:*:65534:' > "$ROOT/etc/group"
chmod 0444 "$ROOT/etc/passwd" "$ROOT/etc/group"
# FreeBSD libc reads users from /etc/pwd.db, not the text file, so build the
# database from the fixed text files (pwd_mkdb -d puts it in that directory).
# master.passwd format has ten fields (class, change and expire between gid
# and gecos); the seven-field passwd format is rejected as "corrupted entry".
printf '%s\n' 'nobody:*:65534:65534::0:0:Unprivileged user:/nonexistent:/usr/sbin/nologin' > "$ROOT/etc/master.passwd"
chmod 0600 "$ROOT/etc/master.passwd"
pwd_mkdb -d "$ROOT/etc" -p "$ROOT/etc/master.passwd" || die "pwd_mkdb failed"
chmod 0444 "$ROOT/etc/pwd.db"
# Python needs the dynamic linker's hints file (host path /var/run). Copy it
# into the root-owned root instead of adding a mount; refreshed on every run.
mkdir -p "$ROOT/var/run" || die "cannot create $ROOT/var/run"
cp -f /var/run/ld-elf.so.hints "$ROOT/var/run/ld-elf.so.hints" || die "cannot copy ld-elf.so.hints"
chmod 0444 "$ROOT/var/run/ld-elf.so.hints"
mkdir -p "$ROOT/usr/libexec" || die "cannot create $ROOT/usr/libexec"
ln -sf ../../libexec/ld-elf.so.1 "$ROOT/usr/libexec/ld-elf.so.1"
mount -t nullfs -o ro,nosuid,noexec "$WORK" "$ROOT/work" || die "cannot mount the work directory"

# The dynamic linker has no hints file inside the jail.
LD_LIBRARY_PATH=/usr/local/lib:/usr/lib:/lib
export LD_LIBRARY_PATH

timeout -k 5 900 jail -c \
    name=familia-qual \
    path=/var/familia-qual/root \
    host.hostname=familia-qual \
    ip4=disable ip6=disable \
    mount.devfs devfs_ruleset=4 \
    securelevel=3 children.max=0 enforce_statfs=2 \
    exec.jail_user=nobody \
    command=/usr/local/bin/python3 -I -S /work/qual_code_sandbox.py --jail-worker
EOF_FJ_create
cat > "$TMP/familia-jail-remove" <<'EOF_FJ_remove'
#!/bin/sh
# familia-jail-remove: remove the fixed jail "familia-qual" if it exists
# (this ends every process in it) and unmount what familia-jail-create
# mounted. Takes NO arguments. Safe to run when nothing exists.
LIB=/usr/local/libexec/familia-jail/familia-jail-lib.sh
[ -f "$LIB" ] || { echo "familia-jail-remove: missing $LIB" >&2; exit 1; }
# shellcheck source=/dev/null
. "$LIB"

[ $# -eq 0 ] || { echo "familia-jail-remove: takes no arguments" >&2; exit 64; }
[ "$(id -u)" = 0 ] || die "must run as root through sudo"
[ -d "$ROOT" ] && [ ! -L "$ROOT" ] && [ "$(stat -f %u "$ROOT")" = 0 ] || exit 0
jail_cleanup
exit 0
EOF_FJ_remove
cat > "$TMP/familia-jail-lib.sh" <<'EOF_FJ_lib'
# shellcheck shell=sh
# Shared by familia-jail-create and familia-jail-remove. Installed root:wheel
# mode 0644 next to them. Fixed values only: nothing here reads arguments or
# the environment. ASCII only.

PATH=/sbin:/bin:/usr/sbin:/usr/bin
export PATH
umask 022

JAIL_NAME=familia-qual
BASE=/var/familia-qual
ROOT=$BASE/root
WORK=$BASE/work
# Read-only system mounts (source and mount point below $ROOT).
RO_MOUNTS="/lib /libexec /usr/lib /usr/local/bin /usr/local/lib"

die() {
    echo "$(basename "$0"): $*" >&2
    exit 1
}

# $BASE and $ROOT must be real directories owned by root, writable by root only.
check_layout() {
    for d in "$BASE" "$ROOT"; do
        [ -d "$d" ] && [ ! -L "$d" ] || die "missing directory $d (run the installer)"
        [ "$(stat -f %u "$d")" = 0 ] || die "$d must be owned by root"
        case "$(stat -f %Sp "$d")" in
            d????-??-?) ;;
            *) die "$d must not be group or world writable" ;;
        esac
    done
    [ -d "$WORK" ] && [ ! -L "$WORK" ] || die "missing work directory $WORK (run the installer)"
    [ -f "$WORK/job.json" ] && [ ! -L "$WORK/job.json" ] || die "no job file in the work directory"
    [ -f "$WORK/qual_code_sandbox.py" ] && [ ! -L "$WORK/qual_code_sandbox.py" ] || die "no runner in the work directory"
}

is_mounted() {
    mount -p | awk -v p="$1" '$2 == p { f = 1 } END { exit !f }'
}

# Idempotent: remove the jail if it exists, then unmount what we mounted.
jail_cleanup() {
    if jls -j "$JAIL_NAME" jid >/dev/null 2>&1; then
        jail -r "$JAIL_NAME" >/dev/null 2>&1
    fi
    for m in work $RO_MOUNTS; do
        case "$m" in
            work) mp=$ROOT/work ;;
            *) mp=$ROOT$m ;;
        esac
        if is_mounted "$mp"; then
            umount -f "$mp" >/dev/null 2>&1
        fi
    done
    if is_mounted "$ROOT/dev"; then
        umount -f "$ROOT/dev" >/dev/null 2>&1
    fi
    return 0
}
EOF_FJ_lib

put "$TMP/familia-jail-create" "$LIBEXEC/familia-jail-create" 0555
put "$TMP/familia-jail-remove" "$LIBEXEC/familia-jail-remove" 0555
put "$TMP/familia-jail-lib.sh" "$LIBEXEC/familia-jail-lib.sh" 0444

cat > "$TMP/sudoers" <<EOF_FJ_SUDO
# familia qualification jail: these two scripts only, no arguments allowed.
$SWARM_USER ALL=(root) NOPASSWD: $LIBEXEC/familia-jail-create "", $LIBEXEC/familia-jail-remove ""
EOF_FJ_SUDO
"$VISUDO" -cf "$TMP/sudoers" >/dev/null || { echo "visudo rejected the candidate; nothing written to sudoers.d" >&2; exit 1; }
put "$TMP/sudoers" "$SUDOERS" 0440
if ! "$VISUDO" -c >/dev/null; then
    echo "visudo -c failed after install; restoring" >&2
    if [ -n "$CHANGED" ]; then
        if [ -n "$LAST_BAK" ]; then cp -p "$LAST_BAK" "$SUDOERS"; else rm -f "$SUDOERS"; fi
    fi
    exit 1
fi
echo "done. sudoers rule:"
cat "$SUDOERS"
