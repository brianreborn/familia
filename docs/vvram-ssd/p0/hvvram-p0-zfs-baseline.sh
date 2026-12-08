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
run(){ echo "+ $*"; if [ "$APPLY" -eq 1 ]; then "$@"; fi; }
# need_cdev: a missing device node aborts a real run; a dry run reports it and goes on
DRY_BLOCKERS=0
need_cdev(){
  [ -c "$1" ] && return 0
  [ "$APPLY" -eq 1 ] && die "$1 missing"
  echo "DRY RUN blocker: $1 missing (a real run would abort here)"; DRY_BLOCKERS=$((DRY_BLOCKERS + 1))
}

# on_dev: true if any whitespace-separated token on stdin is $DEV or one of its
# partitions/slices (adaN, adaNp3, adaNs1b, adaNp2.eli), with or without /dev/.
on_dev(){
  awk -v d="$DEV" '{ for (i = 1; i <= NF; i++) { t = $i; sub(/^\/dev\//, "", t)
      if (t == d || t ~ ("^" d "[ps][0-9]")) f = 1 } } END { exit !f }'
}

if [ "$APPLY" -eq 1 ]; then
  [ "$(id -u)" -eq 0 ] || die "must be root for --apply"
  [ "$(uname -s)" = FreeBSD ] || die "--apply runs only on FreeBSD"
fi
case "$ALLOW_SERIAL$BRIDGE_SERIAL" in *__*) die "serial placeholder present; use the private copy";; esac

# The fstab paths can be changed for a dry run only (tests); a real run always uses /etc.
if [ "$APPLY" -eq 0 ] && [ -n "${HVVRAM_P0_FSTAB:-}" ]; then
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
if [ "$APPLY" -eq 0 ] && [ -n "${HVVRAM_P0_OUTBASE:-}" ]; then OUTBASE=$HVVRAM_P0_OUTBASE; fi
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

# --- resolve the disk by serial (never by adaN); exactly one match ---
DEV=""; n=0
for d in $(sysctl -n kern.disks); do
  ident=$(geom disk list "$d" | awk '/ident:/{print $2}')
  descr=$(geom disk list "$d" | sed -n 's/^ *descr: //p')
  if [ "$ident" = "$ALLOW_SERIAL" ]; then
    [ "$descr" = "$ALLOW_MODEL" ] || die "$d serial matches but model '$descr'"
    DEV=$d; n=$((n + 1))
  fi
done
[ "$n" -eq 1 ] || die "need exactly one disk with serial $ALLOW_SERIAL, found $n"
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

if [ "$MODE" = rollback ]; then
  echo "== ROLLBACK: destroy pool, restore fstab, re-enable swap on $DEV =="
  if [ "$APPLY" -eq 1 ]; then
    printf 'Type ROLLBACK %s: ' "$ALLOW_SERIAL"; read -r r
    [ "$r" = "ROLLBACK $ALLOW_SERIAL" ] || die "not confirmed"
  fi
  if swapinfo | grep -q "zvol/$POOL/swap"; then run swapoff "/dev/zvol/$POOL/swap"; fi
  if [ "$ZFS" -eq 1 ] && zpool list "$POOL" >/dev/null 2>&1; then run zpool destroy "$POOL"; fi
  if [ "$HASTABLE" -eq 1 ]; then run gpart destroy -F "$DEV"; fi
  run cp -p "$FSTAB_ORIG" "$FSTAB"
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

# --- typed confirmation ---
if [ "$APPLY" -eq 1 ]; then
  printf 'This ERASES %s (%s). Type WIPE %s: ' "/dev/$DEV" "$ALLOW_MODEL" "$ALLOW_SERIAL"; read -r reply
  [ "$reply" = "WIPE $ALLOW_SERIAL" ] || die "not confirmed"
fi

if [ "$APPLY" -eq 1 ]; then
  if [ ! -c "/dev/$BRIDGE.eli" ]; then
    geli onetime -e AES-XTS -l 256 -d "$BRIDGE" || die "geli onetime failed; $DEV untouched"
  fi
  if ! swapinfo | grep -q "/dev/$BRIDGE.eli"; then
    swapon "/dev/$BRIDGE.eli" || die "bridge swapon failed; $DEV untouched"
  fi
  swapinfo | grep -q "/dev/$BRIDGE.eli" || die "bridge swap not active; $DEV untouched"
else
  echo "+ geli onetime -e AES-XTS -l 256 -d $BRIDGE && swapon /dev/$BRIDGE.eli"
fi

# --- swap off + fstab (original backed up once) ---
if swapinfo | awk '{ print $1 }' | grep -qx "/dev/$DEV"; then run swapoff "/dev/$DEV"; fi
if [ -e "$FSTAB_ORIG" ]; then echo "keeping existing original backup $FSTAB_ORIG"
else run cp -p "$FSTAB" "$FSTAB_ORIG"; fi
echo "+ edit $FSTAB: comment out /dev/$DEV swap, set /dev/$BRIDGE.eli swap"
if [ "$APPLY" -eq 1 ]; then
  sed -i '' -e "s|^/dev/${DEV}[[:space:]].*swap.*|#&  # disabled by hvvram-p0|" -e "/^#*\/dev\/${BRIDGE}[[:space:]].*swap/d" "$FSTAB"
  grep -q "^/dev/$BRIDGE.eli" "$FSTAB" || echo "/dev/$BRIDGE.eli none swap sw 0 0" >> "$FSTAB"
fi

# --- partition + pool (GPT label, never adaN) ---
run gpart create -s gpt "$DEV"
run gpart add -t freebsd-zfs -a 1m -l hvv0 "$DEV"
run zpool create -o ashift=12 -o autotrim=on -O atime=off -O xattr=sa -O compression=lz4 \
    -O checksum=fletcher4 -O redundant_metadata=most -O exec=off -O setuid=off -O devices=off \
    "$POOL" /dev/gpt/hvv0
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
