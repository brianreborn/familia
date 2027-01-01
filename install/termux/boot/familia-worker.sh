#!/data/data/com.termux/files/usr/bin/sh
# Termux:Boot starter. OFF by default: inert unless ~/.config/familia-worker/boot-enabled exists.
# Enable: sh ~/familia-worker/setup.sh --enable-boot   Disable: --disable-boot. Needs the Termux:Boot app (open it once).
[ -f "$HOME/.config/familia-worker/boot-enabled" ] || exit 0
sleep 60
command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock
mkdir -p "$HOME/swarm/logs"
exec sh "$HOME/familia-worker/start.sh" >> "$HOME/swarm/logs/boot.log" 2>&1
