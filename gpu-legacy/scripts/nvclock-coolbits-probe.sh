#!/bin/sh
# Read-only Coolbits / NV-CONTROL probe. Does not restart X.
# Usage: sh gpu-legacy/scripts/nvclock-coolbits-probe.sh
set -eu

echo "== Coolbits on disk =="
found=0
for f in /usr/local/etc/X11/xorg.conf.d/*.conf /etc/X11/xorg.conf /usr/local/etc/X11/xorg.conf; do
	[ -r "$f" ] || continue
	if grep -qi Coolbits "$f" 2>/dev/null; then
		echo "file $f"
		grep -i Coolbits "$f" || true
		found=1
	fi
done
[ "$found" = 1 ] || echo "no Coolbits snippet on disk"

echo "== Coolbits in this X session (needs driver reload if missing) =="
live=0
for log in /var/log/Xorg.0.log /var/log/Xorg.1.log "$HOME/.local/share/xorg/Xorg.0.log"; do
	[ -r "$log" ] || continue
	echo "log $log"
	grep -i -e Coolbits -e 'NVIDIA GPU' -e 'Option "Coolbits"' "$log" | tail -20 || true
	grep -qi Coolbits "$log" && live=1
done
[ "$live" = 1 ] || echo "Xorg log has no Coolbits line (file may be installed but X not restarted)"

echo "== tools =="
command -v nvidia-settings >/dev/null && nvidia-settings -v || echo "nvidia-settings: absent"
command -v /usr/local/bin/nvclock >/dev/null && echo "nvclock: /usr/local/bin/nvclock"
[ -x /usr/local/sbin/nvclock-x ] && echo "nvclock-x: installed" || echo "nvclock-x: not installed"

echo "== clock read (native, no X) =="
/usr/local/bin/sudo -n /usr/local/bin/nvclock -s 2>/dev/null || /usr/local/bin/nvclock -s 2>/dev/null || echo "nvclock -s failed (need sudo -n or root)"

echo "== NV-CONTROL write attempt on current :0 (no restart) =="
export DISPLAY=${DISPLAY:-:0}
if [ -z "${XAUTHORITY:-}" ] && [ -r "$HOME/.Xauthority" ]; then
	XAUTHORITY=$HOME/.Xauthority
	export XAUTHORITY
fi
if [ -x /usr/local/sbin/nvclock-x ]; then
	/usr/local/bin/sudo -n env DISPLAY="$DISPLAY" XAUTHORITY="${XAUTHORITY:-}" /usr/local/sbin/nvclock-x -s 2>&1 | head -8 \
		|| /usr/local/sbin/nvclock-x -s 2>&1 | head -8 || true
else
	/usr/local/bin/nvclock -b coolbits -s 2>&1 | head -8 || true
fi

echo "== alternatives that still avoid a full reboot =="
echo "1. Probe whether Coolbits is already live (this script)."
echo "2. Restart only X / KWin on :0 (session restart), not the machine."
echo "3. nvidia-settings clock UI if Coolbits already latched."
echo "4. A second X server on the same G84 usually fails while :0 owns the GPU."
echo "5. Reloading nvidia.ko blanks the console and needs root; same class as X restart."
echo "6. Lowlevel nvclock -n is a no-op on G84 (nv50_set_gpu_speed empty)."
