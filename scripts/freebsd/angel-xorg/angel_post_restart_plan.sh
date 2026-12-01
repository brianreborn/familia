#!/bin/sh
# Post-restart verification & X11 GL / HVVRAM bring-up checklist for angel (FreeBSD 15.1).
# DO NOT RUN until llama.cpp / NTFS restoration is finished and an Xorg restart is safe.
set -eu

TS=$(date +%Y%m%d%H%M%S)
echo "=== 1. Backup existing Xorg config ==="
sudo cp -p /etc/X11/xorg.conf "/etc/X11/xorg.conf.bak.$TS"
if [ -f /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf ]; then
  sudo cp -p /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf "/usr/local/etc/X11/xorg.conf.d/20-nvidia.conf.bak.$TS"
fi

echo "=== 2. Fix GLX on angel (Intel modeset(0) drives VGA-1 + HDMI-1) ==="
echo "To use Intel Mesa GLX on VGA-1/HDMI-1, move 20-nvidia.conf aside and check libglx.so:"
echo "  sudo mv /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf.disabled"
echo "  # Verify /usr/local/lib/xorg/modules/extensions/libglx.so is Xorg/Mesa, not .nvidia"
echo "  # Then restart Xorg/display manager and test:"
echo "  DISPLAY=:0 glxinfo -B"

echo "=== 3. HVVRAM Stage 1 kmod + Stage 2 sim on angel ==="
echo "  cd ~/repositories/familia/gpu-legacy/nvso"
echo "  make clean && make && make -f Makefile.kmod"
echo "  ./tools/nvso_stage2_sim"
echo "  sudo kldload ./nvso.ko && ./tools/nvsoctl -n"
