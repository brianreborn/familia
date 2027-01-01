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
