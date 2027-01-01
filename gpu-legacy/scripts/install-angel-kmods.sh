#!/bin/sh
# Build and install nvso (and optional custom nvidia.ko) for boot-time load on angel.
# Requires root. Reboot after install so loader pulls modules before CUDA / Xorg.
#
# Usage:
#   sudo sh gpu-legacy/scripts/install-angel-kmods.sh
#   sudo INSTALL_NVIDIA=1 sh gpu-legacy/scripts/install-angel-kmods.sh
# Env:
#   NVSO_DIR, NVIDIA_SRC (same as prepare-angel-kmods.sh)
#   SKIP_BUILD=1   skip prepare (use existing .ko)
#   REBOOT=1       reboot when install finishes
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
NVSO_DIR=${NVSO_DIR:-$ROOT/nvso}
NVIDIA_SRC=${NVIDIA_SRC:-/usr/home/green/nvidia-340-build}
LOADER_LOCAL=${LOADER_LOCAL:-/boot/loader.conf.local}
MODDIR=${MODDIR:-/boot/modules}
BINDIR=${BINDIR:-/usr/local/sbin}
MANDIR=${MANDIR:-/usr/local/share/man/man}

die() { printf 'install-angel-kmods: %s\n' "$1" >&2; exit 1; }

case "$(uname -s 2>/dev/null)" in
  FreeBSD) ;;
  *)
    if ! uname -a 2>/dev/null | grep -qi freebsd; then
      die "FreeBSD host required (hybrid angel kernel)"
    fi
    ;;
esac

if [ "$(id -u)" -ne 0 ]; then
  die "run as root: sudo sh gpu-legacy/scripts/install-angel-kmods.sh"
fi

if [ "${SKIP_BUILD:-0}" != 1 ]; then
  sh "$(dirname -- "$0")/prepare-angel-kmods.sh"
fi

[ -f "$NVSO_DIR/nvso.ko" ] || die "missing $NVSO_DIR/nvso.ko (run prepare first)"

mkdir -p "$MODDIR" "$BINDIR" "$MANDIR/man1" "$MANDIR/man4" "$MANDIR/man9"
install -o root -g wheel -m 555 "$NVSO_DIR/nvso.ko" "$MODDIR/nvso.ko"

(cd "$NVSO_DIR" && ${MAKE:-make} tools)
install -o root -g wheel -m 555 "$NVSO_DIR/tools/nvsoctl" "$BINDIR/nvsoctl"
if [ -f "$NVSO_DIR/man/man1/nvsoctl.1" ]; then
  install -o root -g wheel -m 444 "$NVSO_DIR/man/man1/nvsoctl.1" "$MANDIR/man1/"
fi
if [ -f "$NVSO_DIR/man/man4/nvso.4" ]; then
  install -o root -g wheel -m 444 "$NVSO_DIR/man/man4/nvso.4" "$MANDIR/man4/"
fi
if [ -f "$NVSO_DIR/man/man9/nvso.9" ]; then
  install -o root -g wheel -m 444 "$NVSO_DIR/man/man9/nvso.9" "$MANDIR/man9/"
fi

loader_set() {
  _key=$1
  _val=$2
  if [ ! -f "$LOADER_LOCAL" ]; then
    printf '# familia gpu-legacy nvso install\n' >"$LOADER_LOCAL"
  fi
  if grep -q "^${_key}=" "$LOADER_LOCAL" 2>/dev/null; then
    sed -i '' "s|^${_key}=.*|${_key}=\"${_val}\"|" "$LOADER_LOCAL"
  else
    printf '%s="%s"\n' "$_key" "$_val" >>"$LOADER_LOCAL"
  fi
}

loader_set nvso_load YES
echo "install-angel-kmods: $MODDIR/nvso.ko (nvso_load=YES in $LOADER_LOCAL)"

if [ "${INSTALL_NVIDIA:-0}" = 1 ] && [ -f "$NVIDIA_SRC/nvidia.ko" ]; then
  install -o root -g wheel -m 555 "$NVIDIA_SRC/nvidia.ko" "$MODDIR/nvidia.ko"
  loader_set nvidia_load YES
  echo "install-angel-kmods: $MODDIR/nvidia.ko (nvidia_load=YES)"
  echo "install-angel-kmods: if ports nvidia already loads, resolve duplicate nvidia.ko before reboot"
fi

# Drop a stale manually loaded module so reboot picks boot/modules copy.
if kldstat -n nvso >/dev/null 2>&1; then
  kldunload nvso 2>/dev/null || echo "install-angel-kmods: could not kldunload nvso (reboot will replace)" >&2
fi

cat <<EOF

Installed for boot:
  $MODDIR/nvso.ko
  $BINDIR/nvsoctl
After reboot:
  ls -l /dev/nvso0
  nvsoctl -d /dev/nvso0
  sh gpu-legacy/scripts/post-kldload.sh --full
EOF

if [ "${REBOOT:-0}" = 1 ]; then
  echo "install-angel-kmods: rebooting..."
  shutdown -r now "nvso boot install"
fi