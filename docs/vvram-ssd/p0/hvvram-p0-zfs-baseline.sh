#!/bin/sh
# hvvram-p0-zfs-baseline.sh - HVVRAM P0: wipe the spare swap SSD (selected by serial ONLY),
# build the tuned "hvv" pool, run a bounded benchmark.
# NOT RUN on any host. Running it with --apply needs Brian's explicit approval, step by step.
#
# Default is a DRY RUN: it reads state and prints what it would do; it changes nothing.
#   Dry run:   sh hvvram-p0-zfs-baseline.sh
#   Real run:  sh hvvram-p0-zfs-baseline.sh --apply            (root, FreeBSD, typed confirmation)
#   Rollback:  sh hvvram-p0-zfs-baseline.sh --rollback --apply
#   Optional:  --zvol-swap  also create and enable swap on zvol hvv/swap (see SWAP below)
# Exit: 0 done, 1 refused/aborted, 2 bad argument, 3 dry run found a blocker a real run
# would hit (for example a device node missing on the host running the dry run).
# Test: tests/test_hvvram_p0_dryrun.py runs the dry run on Linux with stubbed tools.
#
# SWAP: the HDD swap partition ($BRIDGE) becomes GELI-onetime swap and stays on. Swap on a
# ZFS zvol is a known FreeBSD memory-pressure deadlock risk (ZFS must allocate memory to
# write out the pages that are meant to free memory), so the zvol swap is OFF unless
# --zvol-swap is given, and that flag needs a separately recorded approval of that risk.
# Persistent zvol swap (fstab/rc) is never set here.
#
# The serial values are placeholders; the real values live only in the private repo.
set -eu
umask 077

# PATH is pinned: a real run never trusts the PATH it inherits.
PATH=/sbin:/bin:/usr/sbin:/usr/bin
export PATH

# TEST-ONLY hook (documented here and in the README; there is no hidden bypass flag).
# HVVRAM_P0_TEST_SHIM_DIR names a directory of stub tools for the Linux test suite. It is
# honored only if the directory holds the marker file .hvvram-p0-test-shims, is owned by
# the invoking uid, and is not group- or world-writable. It is also refused when running as
# root (uid 0) or on FreeBSD, so it can never be used in a real run. When honored, a loud TEST-MODE
# banner goes to stderr and only that directory is prepended to the pinned PATH. The same
# gate lets tests move the fstab path (HVVRAM_P0_FSTAB) in a real-run (--apply) test.
TESTMODE=0
if [ -n "${HVVRAM_P0_TEST_SHIM_DIR:-}" ]; then
  _sd=$HVVRAM_P0_TEST_SHIM_DIR
  if [ -L "$_sd" ] || [ ! -d "$_sd" ] || [ ! -f "$_sd/.hvvram-p0-test-shims" ]; then
    echo "ABORT: HVVRAM_P0_TEST_SHIM_DIR is not a test shim directory (missing marker .hvvram-p0-test-shims)" >&2; exit 1
  fi
  _own=$(stat -c %u "$_sd" 2>/dev/null || stat -f %u "$_sd" 2>/dev/null) || _own=""
  _mode=$(stat -c %a "$_sd" 2>/dev/null || stat -f %Lp "$_sd" 2>/dev/null) || _mode=""
  if [ "$_own" != "$(id -u)" ]; then
    echo "ABORT: HVVRAM_P0_TEST_SHIM_DIR is not owned by the invoking user" >&2; exit 1
  fi
  case $_mode in
    "") echo "ABORT: cannot read the mode of HVVRAM_P0_TEST_SHIM_DIR" >&2; exit 1 ;;
    *[2367][0-7]|*[0-7][2367]) echo "ABORT: HVVRAM_P0_TEST_SHIM_DIR is group- or world-writable" >&2; exit 1 ;;
  esac
  if [ "$(id -u)" -eq 0 ]; then
    echo "ABORT: HVVRAM_P0_TEST_SHIM_DIR is a test-only hook and is refused when running as root" >&2; exit 1
  fi
  if [ "$(uname -s)" = FreeBSD ]; then
    echo "ABORT: HVVRAM_P0_TEST_SHIM_DIR is a test-only hook and is refused on FreeBSD" >&2; exit 1
  fi
  PATH="$_sd:$PATH"
  TESTMODE=1
  echo "TEST-MODE: using stub tools from $_sd; this is not a real run" >&2
fi

ALLOW_SERIAL="__VERTEX2_SERIAL__"
ALLOW_MODEL="OCZ-VERTEX2"
POOL=hvv
ARC_MAX=$((2*1024*1024*1024)); ARC_MIN=$((512*1024*1024))
SWAP_SIZE=16G; BRIDGE=ada0s1b; BRIDGE_SERIAL="__HDD_SERIAL__"
BENCH_SIZE=4g; BENCH_TIME=60; BENCH_MIB=4096   # bounded; 4 GiB is larger than ARC_MAX
FSTAB=/etc/fstab
FSTAB_ORIG=/etc/fstab.hvvram-p0.orig           # taken once, restored exactly by --rollback
APPLY=0; MODE=build; ZVOL_SWAP=0
for a in "$@"; do
  case $a in
    --apply) APPLY=1 ;;
    --rollback) MODE=rollback ;;
    --zvol-swap) ZVOL_SWAP=1 ;;
    *) echo "unknown arg $a" >&2; exit 2 ;;
  esac
done

die(){ echo "ABORT: $*" >&2; exit 1; }

# stamp: a timestamp plus pid, unique enough for backup names
stamp(){ date +%Y%m%d-%H%M%S; }

# sync_file FILE: fsync one file (FreeBSD has no fsync(1); use python3 or perl if present,
# otherwise sync(8), which flushes all filesystems)
sync_file(){
  if command -v python3 >/dev/null 2>&1; then
    python3 -c 'import os, sys
fd = os.open(sys.argv[1], os.O_RDONLY)
os.fsync(fd)
os.close(fd)' "$1"
  elif command -v perl >/dev/null 2>&1; then
    perl -e 'open(my $f, "<", $ARGV[0]) or die; $f->sync or die' "$1" 2>/dev/null || sync
  else
    sync
  fi
}

# backup_copy SRC DST: copy SRC to DST, refusing to overwrite anything that exists there
backup_copy(){
  [ ! -e "$2" ] && [ ! -L "$2" ] || die "backup $2 already exists; refusing to overwrite it"
  cp -p "$1" "$2" || die "cannot write backup $2"
}

# fstab_meta FILE: "uid gid mode" of FILE (GNU stat, then BSD stat)
fstab_meta(){
  stat -c '%u %g %a' "$1" 2>/dev/null || stat -f '%u %g %Lp' "$1"
}

# restore_fstab: put the original fstab back without writing over /etc/fstab in place.
# 1. keep a timestamped copy of the current fstab, 2. write the original to a fresh temp file
# made by mktemp in the same directory, 3. give the temp file fstab's owner, group and mode,
# 4. fsync it, 5. mv it into place (atomic rename on the same filesystem).
restore_fstab(){
  _dir=$(dirname "$FSTAB")
  _bk="$FSTAB.hvvram-p0.pre-rollback.$(stamp).$$"
  echo "+ save current $FSTAB as $_bk"
  echo "+ mktemp $_dir/fstab.XXXXXX, copy $FSTAB_ORIG into it, copy owner/group/mode of $FSTAB, fsync, mv it over $FSTAB"
  [ "$APPLY" -eq 1 ] || return 0
  backup_copy "$FSTAB" "$_bk"
  _meta=$(fstab_meta "$FSTAB") || die "cannot stat $FSTAB"
  _uid=${_meta%% *}; _rest=${_meta#* }; _gid=${_rest%% *}; _mode=${_rest#* }
  _tmp=$(mktemp "$_dir/fstab.XXXXXX") || die "cannot create temp file in $_dir"
  cp "$FSTAB_ORIG" "$_tmp" || { rm -f "$_tmp"; die "cannot copy $FSTAB_ORIG"; }
  chown "$_uid:$_gid" "$_tmp" 2>/dev/null || {
    [ "$(id -u)" = "$_uid" ] || { rm -f "$_tmp"; die "cannot set owner of $_tmp"; }
  }
  chmod "$_mode" "$_tmp" || { rm -f "$_tmp"; die "cannot set mode of $_tmp"; }
  cmp -s "$FSTAB_ORIG" "$_tmp" || { rm -f "$_tmp"; die "temp copy of $FSTAB_ORIG differs"; }
  sync_file "$_tmp" || { rm -f "$_tmp"; die "cannot fsync $_tmp"; }
  mv -f "$_tmp" "$FSTAB" || { rm -f "$_tmp"; die "cannot mv $_tmp to $FSTAB"; }
}
run(){ echo "+ $*"; if [ "$APPLY" -eq 1 ]; then "$@"; fi; }
# need_cdev: a missing device node aborts a real run; a dry run reports it and goes on
DRY_BLOCKERS=0
need_cdev(){
  [ -c "$1" ] && return 0
  [ "$APPLY" -eq 1 ] && die "$1 missing"
  echo "DRY RUN blocker: $1 missing (a real run would abort here)"; DRY_BLOCKERS=$((DRY_BLOCKERS + 1))
}

# on_dev: true if any whitespace-separated token on stdin is $DEV or one of its
# partitions/slices and whole-disk providers (adaN, adaNp3, adaNs1b, adaNp2.eli, adaN.eli),
# with or without /dev/.
on_dev(){
  awk -v d="$DEV" '{ for (i = 1; i <= NF; i++) { t = $i; sub(/^\/dev\//, "", t)
      if (t == d || t ~ ("^" d "([ps][0-9]|[.])")) f = 1 } } END { exit !f }'
}

if [ "$APPLY" -eq 1 ]; then
  [ "$(id -u)" -eq 0 ] || die "must be root for --apply"
  [ "$(uname -s)" = FreeBSD ] || die "--apply runs only on FreeBSD"
fi
case "$ALLOW_SERIAL$BRIDGE_SERIAL" in *__*) die "serial placeholder present; use the private copy";; esac

# The fstab paths can be changed for a dry run only (tests); a real run always uses /etc.
if { [ "$APPLY" -eq 0 ] || [ "$TESTMODE" -eq 1 ]; } && [ -n "${HVVRAM_P0_FSTAB:-}" ]; then
  FSTAB=$HVVRAM_P0_FSTAB; FSTAB_ORIG=$FSTAB.hvvram-p0.orig
fi
# The original-fstab backup must be a plain, non-empty file and never a symlink. Checked
# first, before any state is read or changed: a rollback that cannot restore fstab must
# not destroy the pool, the partition table or the swap setup, and must not report success.
if [ -L "$FSTAB_ORIG" ]; then
  die "$FSTAB_ORIG is a symlink; refusing to use it. Nothing was changed."
fi
if [ "$MODE" = rollback ]; then
  if [ ! -f "$FSTAB_ORIG" ] || [ ! -s "$FSTAB_ORIG" ]; then
    die "rollback needs the original backup $FSTAB_ORIG (a non-empty regular file); it is missing or empty. Nothing was changed."
  fi
fi

# Output dir: fresh and private (mktemp -d, mode 0700). A dry run removes it on exit;
# a real run keeps it for the record. The base can be changed for a dry run only.
OUTBASE=/var/tmp
if { [ "$APPLY" -eq 0 ] || [ "$TESTMODE" -eq 1 ]; } && [ -n "${HVVRAM_P0_OUTBASE:-}" ]; then OUTBASE=$HVVRAM_P0_OUTBASE; fi
OUT=$(mktemp -d "$OUTBASE/hvvram-p0.XXXXXX") || die "cannot create output dir"
BENCH_FILE=""
cleanup(){
  if [ -n "$BENCH_FILE" ] && [ -f "$BENCH_FILE" ]; then rm -f "$BENCH_FILE"; fi
  if [ "$APPLY" -eq 0 ]; then rm -f "$OUT"/*.txt; rmdir "$OUT" 2>/dev/null || true
  else echo "results in $OUT"; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM
echo "mode=$MODE apply=$APPLY zvol_swap=$ZVOL_SWAP out=$OUT"

# find_target: the one disk whose ident is ALLOW_SERIAL and whose model matches; sets FOUND.
# Used for the first lookup and for every later re-check of the device identity.
find_target(){
  FOUND=""; _n=0
  for _d in $(sysctl -n kern.disks); do
    _ident=$(geom disk list "$_d" | awk '/ident:/{print $2}')
    _descr=$(geom disk list "$_d" | sed -n 's/^ *descr: //p')
    if [ "$_ident" = "$ALLOW_SERIAL" ]; then
      [ "$_descr" = "$ALLOW_MODEL" ] || die "$_d serial matches but model '$_descr'"
      FOUND=$_d; _n=$((_n + 1))
    fi
  done
  NFOUND=$_n
}

# verify_target: re-check that the device node $DEV still is the disk with that serial and
# model, both by looking the serial up again and by reading $DEV's own ident. $1 says when.
verify_target(){
  echo "identity check ($1): serial $ALLOW_SERIAL on /dev/$DEV"
  find_target
  [ "$NFOUND" -eq 1 ] || die "identity re-check ($1): found $NFOUND disks with serial $ALLOW_SERIAL, expected exactly one; nothing further was changed"
  [ "$FOUND" = "$DEV" ] || die "identity re-check ($1): serial $ALLOW_SERIAL is now on $FOUND, not $DEV; nothing further was changed"
  _ident=$(geom disk list "$DEV" | awk '/ident:/{print $2}')
  [ "$_ident" = "$ALLOW_SERIAL" ] || die "identity re-check ($1): /dev/$DEV no longer carries serial $ALLOW_SERIAL; nothing further was changed"
}

# --- resolve the disk by serial (never by adaN); exactly one match ---
find_target
[ "$NFOUND" -eq 1 ] || die "need exactly one disk with serial $ALLOW_SERIAL, found $NFOUND"
DEV=$FOUND
case $DEV in *[!a-z0-9]*|[0-9]*) die "unexpected device name '$DEV'";; esac
echo "target: /dev/$DEV ($ALLOW_MODEL $ALLOW_SERIAL)"

# --- refusals (fail closed) ---
ZFS=0
if [ "$APPLY" -eq 1 ]; then kldload -n zfs || die "cannot load zfs"; fi
if kldstat -q -m zfs; then ZFS=1; else echo "zfs module not loaded: no pools exist"; fi

# root/boot disk: resolve "/" to real devices, for UFS (device or label) and ZFS root
ROOTSRC=$(mount -p | awk '$2 == "/" { print $1; exit }')
[ -n "$ROOTSRC" ] || die "cannot find the root filesystem"
case $ROOTSRC in
  /dev/*)
    r=${ROOTSRC#/dev/}
    case $r in
      */*) c=$(glabel status -s | awk -v n="$r" '$1 == n { print $3 }')
           [ -n "$c" ] || die "cannot resolve root label $r"; r=$c ;;
    esac
    if echo "$r" | on_dev; then die "$DEV is the root/boot disk"; fi ;;
  *)
    [ "$ZFS" -eq 1 ] || die "root is ZFS dataset $ROOTSRC but zfs is not loaded"
    rpool=${ROOTSRC%%/*}
    rst=$(zpool status -LP "$rpool") || die "cannot read vdevs of root pool $rpool"
    if echo "$rst" | on_dev; then die "$DEV is in root pool $rpool"; fi ;;
esac

# mounted anywhere (exact device or its partitions)
if mount -p | awk '{ print $1 }' | on_dev; then die "$DEV has mounted filesystems"; fi

# member of any pool (real /dev paths via -LP); in rollback only our own pool is allowed
if [ "$ZFS" -eq 1 ]; then
  pools=$(zpool list -H -o name) || die "cannot list pools"
  for p in $pools; do
    if [ "$p" = "$POOL" ]; then
      [ "$MODE" = rollback ] && continue
      die "pool $POOL already exists; run --rollback first"
    fi
    pst=$(zpool status -LP "$p") || die "cannot read vdevs of pool $p"
    if echo "$pst" | on_dev; then die "$DEV is a vdev of pool $p"; fi
  done
fi

# GEOM labels on the disk or its partitions (diskid/ is the automatic whole-disk label)
labels=$(glabel status -s | awk 'NF >= 3 { print $1, $3 }' | while read -r name comp; do
  if echo "$comp" | on_dev; then
    case $MODE:$name in
      *:diskid/*|rollback:gpt/hvv0|rollback:gptid/*) ;;
      *) echo "$name" ;;
    esac
  fi
done)
[ -z "$labels" ] || die "unexpected labels on $DEV: $labels"

# partitions: build needs a disk with no partition table; rollback allows only hvv0
HASTABLE=0
if gpart show "$DEV" >/dev/null 2>&1; then HASTABLE=1; fi
if [ "$MODE" = build ] && [ "$HASTABLE" -eq 1 ]; then
  die "$DEV has a partition table; if a previous run left it, run --rollback first; an empty table left by hand must be removed first (gpart destroy), this script never does that in build mode"
fi
if [ "$MODE" = rollback ] && [ "$HASTABLE" -eq 1 ]; then
  bad=$(gpart show -l -p "$DEV" | awk '$1 != "=>" && NF >= 4 && $3 != "-" && $4 != "hvv0" { print $3 "(" $4 ")" }')
  [ -z "$bad" ] || die "partitions not made by this script on $DEV: $bad"
fi

# check_rollback_table: re-read the partition table of the verified disk. If it has one, it
# must hold only the expected hvv0 partition. Run after the rollback prompt, before
# gpart destroy -F.
check_rollback_table(){
  if gpart show "$DEV" >/dev/null 2>&1; then
    _bad=$(gpart show -l -p "$DEV" | awk '$1 != "=>" && NF >= 4 && $3 != "-" && $4 != "hvv0" { print $3 "(" $4 ")" }')
    [ -z "$_bad" ] || die "partitions not made by this script on $DEV: $_bad; nothing was changed"
    _nhvv=$(gpart show -l -p "$DEV" | awk '$1 != "=>" && NF >= 4 && $4 == "hvv0" { n++ } END { print n + 0 }')
    [ "$_nhvv" -le 1 ] || die "more than one hvv0 partition on $DEV; nothing was changed"
  fi
}

# check_pool_owned: if a pool named $POOL exists, it must have exactly one vdev and that
# vdev must be this disk's hvv0 partition (GPT label gpt/hvv0 resolved through glabel, or the
# partition device). Run before the typed confirmation and again right before zpool destroy.
check_pool_owned(){
if [ "$ZFS" -eq 1 ] && zpool list "$POOL" >/dev/null 2>&1; then
  pst=$(zpool status -LP "$POOL") || die "cannot read vdevs of pool $POOL"
  vdevs=$(printf '%s\n' "$pst" | awk -v p="$POOL" '
    $1 == "config:" { f = 1; next }
    f && $1 == "NAME" { next }
    f && $1 ~ /^errors:/ { f = 0 }
    f && $1 ~ /^(cache|logs|spares|special|dedup)$/ { sect = 1; print "SECTION:" $1; next }
    f && $1 != p && $2 ~ /^(ONLINE|DEGRADED|FAULTED|OFFLINE|UNAVAIL|REMOVED)$/ { print $1 }')
  nv=$(printf '%s\n' "$vdevs" | awk 'NF { n++ } END { print n + 0 }')
  [ "$nv" -eq 1 ] || die "pool $POOL has $nv vdevs, expected exactly one (this disk's hvv0); nothing was changed"
  vdev=$(printf '%s\n' "$vdevs" | awk 'NF { print $1; exit }')
  # partition devices of $DEV labelled hvv0
  mine=$(gpart show -l -p "$DEV" 2>/dev/null | awk '$1 != "=>" && NF >= 4 && $4 == "hvv0" { print $3 }')
  ok=0
  if [ "$vdev" = "gpt/hvv0" ] || [ "$vdev" = "/dev/gpt/hvv0" ]; then ok=1; fi
  for m in $mine; do
    if [ "$vdev" = "$m" ] || [ "$vdev" = "/dev/$m" ]; then ok=1; fi
  done
  if [ "$ok" -eq 1 ]; then
    # if the vdev is the label, the label must resolve to a partition of $DEV
    case $vdev in
      gpt/hvv0|/dev/gpt/hvv0)
        comp=$(glabel status -s | awk '$1 == "gpt/hvv0" { print $3 }')
        ok=0
        for m in $mine; do
          if [ -n "$comp" ] && [ "$comp" = "$m" ]; then ok=1; fi
        done ;;
    esac
  fi
  [ "$ok" -eq 1 ] || die "pool $POOL is not backed by the hvv0 partition of $DEV (vdev: $vdev); nothing was changed"
fi
}

if [ "$MODE" = rollback ]; then check_pool_owned; fi

if [ "$MODE" = rollback ]; then
  echo "== ROLLBACK: destroy pool, restore fstab, re-enable swap on $DEV =="
  if [ "$APPLY" -eq 1 ]; then
    printf 'Type ROLLBACK %s: \n' "$ALLOW_SERIAL"; read -r r
    [ "$r" = "ROLLBACK $ALLOW_SERIAL" ] || die "not confirmed"
  fi
  # fresh checks after the typed prompt (a human wait), immediately before anything is destroyed
  verify_target "after rollback prompt"
  check_pool_owned
  check_rollback_table
  if swapinfo | grep -q "zvol/$POOL/swap"; then run swapoff "/dev/zvol/$POOL/swap"; fi
  if [ "$ZFS" -eq 1 ] && zpool list "$POOL" >/dev/null 2>&1; then run zpool destroy "$POOL"; fi
  if [ "$HASTABLE" -eq 1 ]; then run gpart destroy -F "$DEV"; fi
  restore_fstab
  run sysctl vfs.zfs.arc.max=0 vfs.zfs.arc.min=0     # 0 = back to auto
  if swapinfo | grep -q "/dev/$BRIDGE.eli"; then run swapoff "/dev/$BRIDGE.eli"; fi
  run swapon "/dev/$DEV"
  swapinfo -h
  exit 0
fi

# --- verify tunables exist on this FreeBSD (fail on unknown) ---
if [ "$ZFS" -eq 1 ]; then
  for t in vfs.zfs.arc.max vfs.zfs.arc.min; do sysctl -d "$t" >/dev/null 2>&1 || die "unknown tunable $t"; done
fi
if command -v fio >/dev/null; then BENCH="fio"; else BENCH="dd"; fi
echo "bench tool: $BENCH (nothing installed)"

# --- archive state before ---
{ freebsd-version -ku; geom disk list "$DEV"; camcontrol identify "$DEV"; swapinfo; cat "$FSTAB"; } > "$OUT/before.txt" 2>&1 || true
if command -v smartctl >/dev/null; then smartctl -a "/dev/$DEV" > "$OUT/smart-before.txt" 2>&1 || true
else echo "smartctl absent (not installing)"; fi
sysctl -a > "$OUT/sysctl-before.txt" 2>/dev/null || true

# --- bridge swap on HDD (GELI onetime); all checks before $DEV is touched ---
BD=${BRIDGE%%s*}
[ "$BD" != "$DEV" ] || die "bridge disk $BD is the target disk"
[ "$(geom disk list "$BD" | awk '/ident:/{print $2}')" = "$BRIDGE_SERIAL" ] || die "bridge disk $BD serial mismatch"
need_cdev "/dev/$BRIDGE"
gpart show "$BD" | grep -q "freebsd-swap" || die "no freebsd-swap partition on $BD"
if mount -p | awk '{ print $1 }' | grep -qx -e "/dev/$BRIDGE" -e "/dev/$BRIDGE.eli"; then die "$BRIDGE is mounted"; fi

# F5 (Keel): the bridge partition must already be active swap (listed by swapinfo), so a
# layout drift cannot make geli onetime overwrite a partition holding data.
bridge_is_swap(){
  swapinfo | awk '{ print $1 }' | grep -qx -e "/dev/$BRIDGE" -e "/dev/$BRIDGE.eli"
}
bridge_is_swap || die "bridge $BRIDGE is not active swap (not listed by swapinfo); refusing"

# S4 (Sentinel): swap on anything backed by $DEV other than the exact whole-disk entry is
# refused. The exact /dev/$DEV entry is the expected raw swap that is turned off on purpose.
check_other_swap(){
other_swap=$(swapinfo | awk 'NR > 1 { print $1 }' | while read -r t; do
  [ "$t" = "/dev/$DEV" ] && continue
  if echo "$t" | on_dev; then echo "$t"; fi
done)
[ -z "$other_swap" ] || die "swap on $DEV other than the whole-disk entry: $other_swap; refusing"
}

check_other_swap "before prompt"

# S5 (Sentinel): content check before the wipe. Read-only fstyp and zdb -l on the target.
# A nonzero exit from either tool can mean "nothing recognized" OR "could not read", so the
# disk counts as clean only when the tool's own output says nothing was recognized:
#   fstyp: a message containing "not recognized"
#   zdb -l: a message containing "failed to unpack" (label)
# Anything else (a filesystem name, a label, an I/O or permission error, a crash, a missing
# tool) is refused. The exact FreeBSD message text is unverified; see the report.
content_check(){
  _when=$1
  command -v fstyp >/dev/null 2>&1 || die "fstyp not found; cannot check the content of $DEV; refusing"
  command -v zdb >/dev/null 2>&1 || die "zdb not found; cannot check for ZFS labels on $DEV; refusing"
  _frc=0; _fo=$(fstyp "/dev/$DEV" 2>&1) || _frc=$?
  if [ "$_frc" -eq 0 ]; then
    die "content found on $DEV (fstyp=${_fo:-unknown}); refusing to wipe it"
  fi
  case $_fo in
    *"not recognized"*) ;;
    *) die "fstyp failed on $DEV (exit $_frc) without saying the type is not recognized; refusing" ;;
  esac
  _zrc=0; _zo=$(zdb -l "/dev/$DEV" 2>&1) || _zrc=$?
  if [ "$_zrc" -eq 0 ]; then
    die "content found on $DEV (zdb -l read a ZFS label); refusing to wipe it"
  fi
  case $_zo in
    *"failed to unpack"*) ;;
    *) die "zdb -l failed on $DEV (exit $_zrc) without saying the label could not be unpacked; refusing" ;;
  esac
  echo "content check ($_when): no filesystem or ZFS label found on /dev/$DEV"
}

content_check "before prompt"

# --- typed confirmation ---
if [ "$APPLY" -eq 1 ]; then
  printf 'Content check on %s: none found. This ERASES %s (%s). Type WIPE %s: ' "/dev/$DEV" "/dev/$DEV" "$ALLOW_MODEL" "$ALLOW_SERIAL"; read -r reply
  [ "$reply" = "WIPE $ALLOW_SERIAL" ] || die "not confirmed"
fi
# identity re-check 1 of 2: right after the typed confirmation (a human wait), before any change
verify_target "after confirmation"
bridge_is_swap || die "bridge $BRIDGE is no longer active swap after the prompt; refusing"
check_other_swap "after prompt"
content_check "after prompt"

if [ "$APPLY" -eq 1 ]; then
  if [ ! -c "/dev/$BRIDGE.eli" ]; then
    # S7 (Sentinel): the raw bridge swap must be off before geli onetime touches the partition
    if swapinfo | awk '{ print $1 }' | grep -qx "/dev/$BRIDGE"; then
      swapoff "/dev/$BRIDGE" || die "cannot swapoff raw bridge /dev/$BRIDGE; $DEV untouched"
    fi
    geli onetime -e AES-XTS -l 256 -d "$BRIDGE" || die "geli onetime failed; $DEV untouched"
  fi
  if ! swapinfo | grep -q "/dev/$BRIDGE.eli"; then
    swapon "/dev/$BRIDGE.eli" || die "bridge swapon failed; $DEV untouched"
  fi
  swapinfo | grep -q "/dev/$BRIDGE.eli" || die "bridge swap not active; $DEV untouched"
else
  echo "+ swapoff /dev/$BRIDGE (raw bridge swap off before geli)"
  echo "+ geli onetime -e AES-XTS -l 256 -d $BRIDGE && swapon /dev/$BRIDGE.eli"
fi

# identity re-check right before the first write to the disk
# identity re-check: before the target swap is turned off and fstab is edited
verify_target "before swap and fstab changes"
# --- swap off + fstab (original backed up once) ---
if swapinfo | awk '{ print $1 }' | grep -qx "/dev/$DEV"; then run swapoff "/dev/$DEV"; fi
if [ -e "$FSTAB_ORIG" ] || [ -L "$FSTAB_ORIG" ]; then
  # an existing .orig is never renamed, overwritten or touched: the backup of the current
  # fstab goes to a new timestamped name
  FSTAB_BK="$FSTAB_ORIG.$(stamp).$$"
  echo "+ existing $FSTAB_ORIG left untouched; save $FSTAB as $FSTAB_BK"
else
  FSTAB_BK=$FSTAB_ORIG
  echo "+ save $FSTAB as $FSTAB_BK"
fi
if [ "$APPLY" -eq 1 ]; then backup_copy "$FSTAB" "$FSTAB_BK"; fi
echo "+ edit $FSTAB: comment out /dev/$DEV swap, set /dev/$BRIDGE.eli swap"
if [ "$APPLY" -eq 1 ]; then
  # staged like restore_fstab: mktemp in the same dir, edit the temp file, copy
  # owner/group/mode of fstab, fsync, then mv over fstab (never an in-place edit)
  _dir=$(dirname "$FSTAB")
  _meta=$(fstab_meta "$FSTAB") || die "cannot stat $FSTAB"
  _uid=${_meta%% *}; _rest=${_meta#* }; _gid=${_rest%% *}; _mode=${_rest#* }
  _tmp=$(mktemp "$_dir/fstab.XXXXXX") || die "cannot create temp file in $_dir"
  sed -e "s|^/dev/${DEV}[[:space:]].*swap.*|#&  # disabled by hvvram-p0|" -e "/^#*\/dev\/${BRIDGE}[[:space:]].*swap/d" "$FSTAB" > "$_tmp" \
    || { rm -f "$_tmp"; die "cannot edit fstab copy"; }
  grep -q "^/dev/$BRIDGE.eli" "$_tmp" || echo "/dev/$BRIDGE.eli none swap sw 0 0" >> "$_tmp"
  chown "$_uid:$_gid" "$_tmp" 2>/dev/null || {
    [ "$(id -u)" = "$_uid" ] || { rm -f "$_tmp"; die "cannot set owner of $_tmp"; }
  }
  chmod "$_mode" "$_tmp" || { rm -f "$_tmp"; die "cannot set mode of $_tmp"; }
  sync_file "$_tmp" || { rm -f "$_tmp"; die "cannot fsync $_tmp"; }
  mv -f "$_tmp" "$FSTAB" || { rm -f "$_tmp"; die "cannot mv $_tmp to $FSTAB"; }
fi

verify_target "before gpart create"
run gpart create -s gpt "$DEV"
run gpart add -t freebsd-zfs -a 1m -l hvv0 "$DEV"
# F2 (Keel): never hand zpool create the label path /dev/gpt/hvv0, which GEOM can resolve to
# another disk. Use the partition device on the identity-verified disk, and require that
# glabel maps gpt/hvv0 to exactly that partition.
PART="${DEV}p1"
nlab=$(glabel status -s | awk '$1 == "gpt/hvv0" { n++ } END { print n + 0 }')
comp=$(glabel status -s | awk '$1 == "gpt/hvv0" { print $3 }')
if [ "$nlab" -eq 1 ] && [ "$comp" = "$PART" ]; then
  echo "gpt/hvv0 maps to /dev/$PART"
elif [ "$APPLY" -eq 0 ] && [ "$nlab" -eq 0 ]; then
  echo "DRY RUN: gpt/hvv0 does not exist yet (the partition is only planned); a real run checks it after gpart add"
else
  die "gpt/hvv0 does not map to exactly /dev/$PART (glabel: ${comp:-none}); refusing zpool create"
fi
run zpool create -o ashift=12 -o autotrim=on -O atime=off -O xattr=sa -O compression=lz4 \
    -O checksum=fletcher4 -O redundant_metadata=most -O exec=off -O setuid=off -O devices=off \
    "$POOL" "/dev/$PART"
run zfs create -o recordsize=1M -o compression=off -o primarycache=metadata -o secondarycache=none "$POOL/weights"
for ds in kv:64K spill:1M; do
  n=${ds%%:*}; rs=${ds#*:}
  echo "+ ephemeral key -> zfs create (aes-256-gcm, raw key) $POOL/$n (key never written to disk)"
  if [ "$APPLY" -eq 1 ]; then
    dd if=/dev/random bs=32 count=1 2>/dev/null | zfs create -o encryption=aes-256-gcm -o keyformat=raw \
      -o keylocation=prompt -o recordsize="$rs" -o primarycache=metadata -o secondarycache=none \
      -o logbias=throughput "$POOL/$n"
  fi
done
if [ "$ZVOL_SWAP" -eq 1 ]; then
  echo "+ ephemeral key -> zfs create -V $SWAP_SIZE $POOL/swap (deadlock risk accepted by --zvol-swap)"
  if [ "$APPLY" -eq 1 ]; then
    dd if=/dev/random bs=32 count=1 2>/dev/null | zfs create -V "$SWAP_SIZE" -o encryption=aes-256-gcm \
      -o keyformat=raw -o keylocation=prompt -o volblocksize=4K -o compression=off -o sync=always \
      -o primarycache=metadata -o secondarycache=none -o logbias=throughput "$POOL/swap"
  fi
  run swapon "/dev/zvol/$POOL/swap"
  if [ "$APPLY" -eq 1 ]; then
    swapinfo | grep -q "zvol/$POOL/swap" || die "zvol swap not active; bridge swap left on"
  fi
else
  echo "zvol swap skipped (default); swap stays on /dev/$BRIDGE.eli"
fi
# scratch: data not cached in ARC, so the read pass measures the device without any pool export
run zfs create -o sync=disabled -o recordsize=1M -o primarycache=metadata -o secondarycache=none "$POOL/scratch"
# ARC: runtime only, not persisted (loader.conf change needs separate approval)
run sysctl vfs.zfs.arc.max="$ARC_MAX" vfs.zfs.arc.min="$ARC_MIN"

# --- bounded benchmark (never exports or imports the pool) ---
if [ "$APPLY" -eq 0 ]; then
  if [ "$DRY_BLOCKERS" -gt 0 ]; then echo "DRY RUN done with $DRY_BLOCKERS blocker(s); nothing changed."; exit 3; fi
  echo "DRY RUN complete; nothing changed."; exit 0
fi
cd /
BENCH_FILE="/$POOL/scratch/bench.dat"
if [ "$BENCH" = fio ]; then
  for j in "seqread read 1m 1" "seqwrite write 1m 1" "rr4k-qd1 randread 4k 1" "rr4k-qd32 randread 4k 32"; do
    # shellcheck disable=SC2086
    set -- $j
    fio --name="$1" --rw="$2" --bs="$3" --iodepth="$4" --ioengine=posixaio --size="$BENCH_SIZE" \
        --runtime="$BENCH_TIME" --time_based=0 --refill_buffers --output-format=json \
        --output="$OUT/fio-$1.json" --filename="$BENCH_FILE"
  done
else
  dd if=/dev/random of="$BENCH_FILE" bs=1m count="$BENCH_MIB" 2> "$OUT/dd-write.txt"
  dd if="$BENCH_FILE" of=/dev/null bs=1m 2> "$OUT/dd-read.txt"
fi
rm -f "$BENCH_FILE"
{ zpool status "$POOL"; zfs get -r recordsize,compression,primarycache,sync,encryption "$POOL"; sysctl vfs.zfs.arc.max vfs.zfs.arc.min; } > "$OUT/after.txt"
if command -v smartctl >/dev/null; then smartctl -a "/dev/$DEV" > "$OUT/smart-after.txt" 2>&1 || true; fi
