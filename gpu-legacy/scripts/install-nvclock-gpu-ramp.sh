#!/bin/sh
# Install nvclock-gpu-ramp into root-owned paths (not writable by green).
# Run as root once on angel:
#   sh gpu-legacy/scripts/install-nvclock-gpu-ramp.sh [FAMILIA_ROOT]
set -eu

if [ "$(id -u)" -ne 0 ]; then
	echo "install-nvclock-gpu-ramp: run as root" >&2
	exit 1
fi

HERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SRC="$HERE/nvclock-gpu-ramp.sh"
DEST_BIN=/usr/local/sbin/nvclock-gpu-ramp
DEST_CONF=/usr/local/etc/nvclock-gpu-ramp.conf
DEST_SUDOERS=/usr/local/etc/sudoers.d/nvclock-gpu-ramp
REPO_ROOT=$(CDPATH= cd -- "$HERE/../.." && pwd)
FAMILIA_ROOT=${1:-$REPO_ROOT}

[ -r "$SRC" ] || { echo "missing $SRC" >&2; exit 1; }

DEST_NVWRAP=/usr/local/sbin/nvclock-x
cat >"$DEST_NVWRAP" <<'EOF'
#!/bin/sh
# nvclock with DISPLAY/XAUTHORITY for NV-CONTROL (sudo strips these by default).
export DISPLAY=${DISPLAY:-:0}
if [ -z "${XAUTHORITY:-}" ] && [ -r /home/green/.Xauthority ]; then
	export XAUTHORITY=/home/green/.Xauthority
fi
exec /usr/local/bin/nvclock -b coolbits "$@"
EOF
chmod 0555 "$DEST_NVWRAP"
chown root:wheel "$DEST_NVWRAP"

install -m 0555 -o root -g wheel "$SRC" "$DEST_BIN"
printf 'FAMILIA_ROOT=%s\n' "$FAMILIA_ROOT" >"$DEST_CONF"
chmod 0444 "$DEST_CONF"
chown root:wheel "$DEST_CONF"

cat >"$DEST_SUDOERS" <<EOF
# Gradual G84 GPU clock ramp (installed by familia install-nvclock-gpu-ramp.sh)
green ALL=(root) NOPASSWD: $DEST_BIN
# Read-only nvclock probes (native binary; no -n/-r clock writes).
green ALL=(root) NOPASSWD: /usr/local/bin/nvclock -s
green ALL=(root) NOPASSWD: /usr/local/bin/nvclock -T
green ALL=(root) NOPASSWD: /usr/local/bin/nvclock -i
# NV-CONTROL clock changes need X + Coolbits ($DEST_NVWRAP); path-only matches all args.
green ALL=(root) NOPASSWD: $DEST_NVWRAP
EOF
chmod 0440 "$DEST_SUDOERS"
chown root:wheel "$DEST_SUDOERS"

if ! /usr/local/sbin/visudo -cf "$DEST_SUDOERS"; then
	echo "visudo check failed; removed bad sudoers fragment" >&2
	rm -f "$DEST_SUDOERS"
	exit 1
fi

XORG_SNIP="$REPO_ROOT/config/xorg/20-nvidia-coolbits.conf"
DEST_XORG=/usr/local/etc/X11/xorg.conf.d/20-nvidia.conf
if [ -r "$XORG_SNIP" ]; then
	install -m 0644 -o root -g wheel "$XORG_SNIP" "$DEST_XORG"
	echo "xorg    $DEST_XORG (Coolbits — restart X before ramp)"
else
	echo "warn: missing $XORG_SNIP; install Coolbits xorg snippet manually"
fi

echo "installed $DEST_BIN"
echo "config $DEST_CONF"
echo "sudoers $DEST_SUDOERS"
echo "start: restart X, then /usr/local/bin/sudo -n $DEST_BIN"