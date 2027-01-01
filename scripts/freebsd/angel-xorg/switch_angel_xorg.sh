#!/bin/sh
# Safe switcher for angel X11 GL configurations (run on angel after NTFS restoration).
# Usage:
#   sh switch_angel_xorg.sh intel-only     # Config 1: Intel GL on :0, NVIDIA free for compute
#   sh switch_angel_xorg.sh dual-xorg      # Config 2: Config 1 on :0 + headless NVIDIA GL on :1
#   sh switch_angel_xorg.sh dual-gpu       # Config 3: Single Xorg with Intel :0.0 + NVIDIA :0.1
#   sh switch_angel_xorg.sh restore        # Restore latest timestamped backup
set -eu

MODE=${1:-}
TS=$(date +%Y%m%d%H%M%S)
DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

backup_current() {
  sudo cp -p /etc/X11/xorg.conf "/etc/X11/xorg.conf.bak.$TS"
  if [ -f /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf ]; then
    sudo cp -p /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf "/usr/local/etc/X11/xorg.conf.d/20-nvidia.conf.bak.$TS"
  fi
}

case "$MODE" in
  intel-only)
    backup_current
    sudo cp "$DIR/xorg.conf.intel-gl-nvidia-free" /etc/X11/xorg.conf
    if [ -f /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf ]; then
      sudo mv /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf.disabled
    fi
    echo "Installed intel-only config. Restart Xorg/DM, then test: DISPLAY=:0 glxinfo -B"
    ;;
  dual-xorg)
    backup_current
    sudo cp "$DIR/xorg.conf.intel-gl-nvidia-free" /etc/X11/xorg.conf
    sudo cp "$DIR/xorg-nvidia-headless.conf" /etc/X11/xorg-nvidia-headless.conf
    if [ -f /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf ]; then
      sudo mv /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf.disabled
    fi
    echo "Installed dual-xorg configs. Restart Xorg on :0, and start headless NVIDIA Xorg on :1:"
    echo "  sudo Xorg :1 -config /etc/X11/xorg-nvidia-headless.conf &"
    echo "  DISPLAY=:0 glxinfo -B && DISPLAY=:1 glxinfo -B"
    ;;
  dual-gpu)
    backup_current
    sudo cp "$DIR/xorg.conf.dual-gpu-nvidia-accel" /etc/X11/xorg.conf
    if [ -f /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf ]; then
      sudo mv /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf.disabled
    fi
    echo "Installed dual-gpu single-Xorg config. Restart Xorg, then test: DISPLAY=:0.1 glxinfo -B"
    ;;
  restore)
    LATEST=$(ls -t /etc/X11/xorg.conf.bak.* 2>/dev/null | head -n1 || true)
    [ -n "$LATEST" ] || { echo "No /etc/X11/xorg.conf.bak.* found" >&2; exit 1; }
    sudo cp -p "$LATEST" /etc/X11/xorg.conf
    if [ -f /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf.disabled ]; then
      sudo mv /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf.disabled /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf
    fi
    echo "Restored $LATEST"
    ;;
  *)
    echo "Usage: $0 {intel-only|dual-xorg|restore}" >&2
    exit 2
    ;;
esac
