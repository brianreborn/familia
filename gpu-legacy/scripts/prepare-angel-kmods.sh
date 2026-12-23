#!/bin/sh
# Unprivileged prepare of angel kernel modules: NVIDIA 340.108 sources and nvso.ko.
# Does not kldload, kldunload, or reboot. Those steps need privilege at the end.
#
# Usage:
#   sh gpu-legacy/scripts/prepare-angel-kmods.sh
# Env:
#   NVIDIA_SRC   NVIDIA 340 build tree (default: /usr/home/green/nvidia-340-build)
#   NVIDIA_PATCH optional patch file applied with patch -N -p1 inside NVIDIA_SRC
#   NVSO_DIR     nvso tree (default: gpu-legacy/nvso beside this script)
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
NVSO_DIR=${NVSO_DIR:-$ROOT/nvso}
NVIDIA_SRC=${NVIDIA_SRC:-/usr/home/green/nvidia-340-build}
NVIDIA_PATCH=${NVIDIA_PATCH:-}

echo "prepare-angel-kmods: unprivileged build only; load/reboot later with sudo"

if [ -n "$NVIDIA_PATCH" ]; then
  if [ ! -f "$NVIDIA_PATCH" ]; then
    echo "prepare-angel-kmods: NVIDIA_PATCH not found: $NVIDIA_PATCH" >&2
    exit 1
  fi
  if [ ! -d "$NVIDIA_SRC" ]; then
    echo "prepare-angel-kmods: NVIDIA_SRC not found: $NVIDIA_SRC" >&2
    exit 1
  fi
  echo "prepare-angel-kmods: applying $NVIDIA_PATCH in $NVIDIA_SRC"
  (cd "$NVIDIA_SRC" && patch -N -p1 < "$NVIDIA_PATCH") || {
    echo "prepare-angel-kmods: patch reported leftovers or failure; inspect $NVIDIA_SRC" >&2
    exit 1
  }
fi

if [ -d "$NVIDIA_SRC" ] && [ -f "$NVIDIA_SRC/Makefile" ]; then
  echo "prepare-angel-kmods: building nvidia.ko in $NVIDIA_SRC"
  (cd "$NVIDIA_SRC" && make)
  if [ -f "$NVIDIA_SRC/nvidia.ko" ]; then
    echo "prepare-angel-kmods: built $NVIDIA_SRC/nvidia.ko"
  else
    echo "prepare-angel-kmods: nvidia.ko not produced; check the NVIDIA Makefile" >&2
  fi
else
  echo "prepare-angel-kmods: skip NVIDIA build (no $NVIDIA_SRC/Makefile)"
fi

if [ ! -f /usr/share/mk/bsd.kmod.mk ]; then
  echo "prepare-angel-kmods: bsd.kmod.mk missing; cannot build nvso.ko here" >&2
  exit 1
fi
if [ ! -d /usr/src/sys ]; then
  echo "prepare-angel-kmods: /usr/src/sys missing; nvso.ko needs kernel sources" >&2
  exit 1
fi

echo "prepare-angel-kmods: building nvso.ko in $NVSO_DIR"
(cd "$NVSO_DIR" && make -f Makefile.kmod)
if [ ! -f "$NVSO_DIR/nvso.ko" ]; then
  echo "prepare-angel-kmods: nvso.ko was not produced" >&2
  exit 1
fi
echo "prepare-angel-kmods: built $NVSO_DIR/nvso.ko"

cat <<EOF

CUDA on FreeBSD is Linux/glibc under nv-sglrun (not native cuInit). Before reboot:
  sh gpu-legacy/scripts/pre-reboot-validate.sh
Boot install (recommended):
  sudo sh gpu-legacy/scripts/install-angel-kmods.sh
  sudo REBOOT=1 sh gpu-legacy/scripts/install-angel-kmods.sh
One-shot load without install:
  sudo kldload $NVSO_DIR/nvso.ko
  sh gpu-legacy/scripts/post-kldload.sh
  # or: (cd $NVSO_DIR && make tools) && $NVSO_DIR/tools/nvsoctl -d /dev/nvso0
If nvidia.ko was rebuilt and the live module must be replaced:
  sudo kldunload nvidia
  sudo kldload $NVIDIA_SRC/nvidia.ko
  or reboot if unload is unsafe (Xorg / nvidia currently attached).
Then:
  sh gpu-legacy/scripts/post-reboot-validate.sh
EOF
