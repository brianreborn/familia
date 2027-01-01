#!/bin/sh
# Gradual G84 GPU core clock ramp with loose ~60s thermal checks.
# Install: sudo sh gpu-legacy/scripts/install-nvclock-gpu-ramp.sh
set -eu

INSTALLED_BIN=/usr/local/sbin/nvclock-gpu-ramp
CONF=/usr/local/etc/nvclock-gpu-ramp.conf
LOCK=/var/run/nvclock-gpu-ramp.lock

SUDO=${SUDO:-/usr/local/bin/sudo}
NV=${NV:-/usr/local/sbin/nvclock-x}
DISPLAY=${DISPLAY:-:0}
if [ -z "${XAUTHORITY:-}" ] && [ -r /home/green/.Xauthority ]; then
	XAUTHORITY=/home/green/.Xauthority
	export XAUTHORITY
fi
MAX_MHZ=${MAX_MHZ:-680}
SCAN_MHZ=${SCAN_MHZ:-80}
SCAN_STEP=${SCAN_STEP:-3}
INTERVAL_S=${INTERVAL_S:-60}
WARN_TEMP_C=${WARN_TEMP_C:-82}
STOP_TEMP_C=${STOP_TEMP_C:-90}
LOAD=${LOAD:-1}

DIR=${NVCLOCK_RAMP_DIR:-/home/green/.grok/long-running-background-tasks}
mkdir -p "$DIR"
LOG="$DIR/nvclock_gpu_ramp.log"
STATE="$DIR/nvclock_gpu_ramp.state"
PROBER="$DIR/nvclock_gpu_ramp_probe.err"

log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$LOG"; }

nv() {
	export DISPLAY XAUTHORITY
	if [ "$(id -u)" -eq 0 ]; then
		"$NV" "$@"
	else
		"$SUDO" -n env DISPLAY="$DISPLAY" XAUTHORITY="${XAUTHORITY:-}" "$NV" "$@"
	fi
}

parse_gpu_mhz() {
	sed -n 's/^GPU clock:[[:space:]]*\([0-9.]*\).*/\1/p' | head -1 | awk '{printf "%d\n", $1+0.5}'
}

parse_temp_c() {
	sed -n 's/.*GPU temperature:[[:space:]]*\([0-9]*\)C.*/\1/p' | head -1
}

read_gpu() {
	nv -s 2>/dev/null | parse_gpu_mhz
}

read_temp() {
	nv -T 2>/dev/null | parse_temp_c
}

coolbits_in_xorg() {
	for f in /usr/local/etc/X11/xorg.conf.d/*.conf /etc/X11/xorg.conf; do
		[ -r "$f" ] || continue
		grep -qi 'Coolbits' "$f" 2>/dev/null && return 0
	done
	return 1
}

# Quick proof that NV-CONTROL clock set works before a long scan.
probe_coolbits() {
	before=$(read_gpu) || return 1
	target=$((before + 18))
	[ "$target" -le "$MAX_MHZ" ] || target=$MAX_MHZ
	: >"$PROBER"
	if nv -n "$target" >>"$PROBER" 2>&1; then
		sleep 1
		after=$(read_gpu) || after=0
		if [ "$after" -gt "$before" ] 2>/dev/null; then
			log "probe ok ${before}->${after}MHz (requested ${target})"
			return 0
		fi
	fi
	log "ACTION_REQUIRED: coolbits clock set failed (see $PROBER)"
	tail -8 "$PROBER" 2>/dev/null | while read -r line; do log "nvclock: $line"; done
	return 1
}

apply_gpu_mhz() {
	target=$1
	before_mhz=$2
	nv -n "$target" >/dev/null 2>&1 || return 1
	sleep 1
	after=$(read_gpu) || after=0
	[ "$after" -gt "$before_mhz" ] 2>/dev/null
}

bump_one_step() {
	current=$1
	hi=$((current + SCAN_MHZ))
	[ "$hi" -gt "$MAX_MHZ" ] && hi=$MAX_MHZ
	target=$current
	while [ "$target" -lt "$hi" ]; do
		target=$((target + SCAN_STEP))
		if apply_gpu_mhz "$target" "$current"; then
			read_gpu
			return 0
		fi
		# Progress heartbeat (otherwise silent for many minutes).
		if [ $(((target - current) / SCAN_STEP % 5)) -eq 0 ]; then
			log "scan… trying ${target}MHz (still ${current}MHz)"
		fi
	done
	return 1
}

reset_gpu() {
	nv -r >/dev/null 2>&1 || true
}

familia_root() {
	if [ -r "$CONF" ]; then
		# shellcheck disable=SC1090
		. "$CONF"
		printf '%s\n' "$FAMILIA_ROOT"
		return 0
	fi
	CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd
}

start_load() {
	FAMILIA=$(familia_root)
	BENCH="$FAMILIA/gpu-legacy/scripts/lfm3-matrix-bench.sh"
	BIN="$FAMILIA/code-bootstraps-llama.cpp/build-freebsd-amd64-sm11-b12977/bin/llama-server"
	if [ "$LOAD" != 1 ] || [ ! -x "$BIN" ] || [ ! -x "$BENCH" ]; then
		return 1
	fi
	nohup sh -c '
		while true; do
			CONFIGS=sm11_hvvram1_main GEN_TOKENS=32 WARMUP_TOKENS=8 CTX=1024 \
				"$0" </dev/null >>"$1" 2>&1 || true
			sleep 15
		done
	' "$BENCH" "$DIR/nvclock_gpu_ramp_load.log" >/dev/null 2>&1 &
	echo $! >"$DIR/nvclock_gpu_ramp_load.pid"
}

stop_load() {
	pidf="$DIR/nvclock_gpu_ramp_load.pid"
	[ -f "$pidf" ] || return 0
	pid=$(cat "$pidf" 2>/dev/null) || true
	[ -n "${pid:-}" ] && kill "$pid" 2>/dev/null || true
	rm -f "$pidf"
	pkill -f "lfm3-matrix-bench.sh" 2>/dev/null || true
}

cleanup() {
	stop_load
	rm -f "$LOCK"
}
trap cleanup EXIT INT TERM

if [ "$(id -u)" -ne 0 ]; then
	case "$0" in
	"$INSTALLED_BIN") ;;
	*)
		log "ACTION_REQUIRED: run installed $INSTALLED_BIN"
		exit 2
		;;
	esac
	if ! "$SUDO" -n true 2>/dev/null; then
		log "ACTION_REQUIRED: passwordless sudo for $INSTALLED_BIN only"
		exit 2
	fi
	exec "$SUDO" -n "$INSTALLED_BIN" "$@"
fi

if ! coolbits_in_xorg; then
	log "ACTION_REQUIRED: install Coolbits xorg snippet (machine reboot not required):"
	log "  cp familia/config/xorg/20-nvidia-coolbits.conf /usr/local/etc/X11/xorg.conf.d/20-nvidia.conf"
	log "  sh familia/gpu-legacy/scripts/nvclock-coolbits-probe.sh"
	exit 3
fi

if ! mkdir "$LOCK" 2>/dev/null; then
	log "FAILED: another ramp holds $LOCK (kill stale pids first)"
	exit 4
fi

log "ramp start nv=$NV display=$DISPLAY xauth=${XAUTHORITY:-unset} scan+${SCAN_MHZ} step=${SCAN_STEP} max=${MAX_MHZ}"
start_load || log "note: no GPU load subprocess"

gpu=$(read_gpu) || gpu=0
[ -n "$gpu" ] && [ "$gpu" -gt 0 ] || { log "FAILED: cannot read GPU clock"; exit 1; }

if ! probe_coolbits; then
	log "FAILED: Coolbits not live on this X session. Probe: nvclock-coolbits-probe.sh"
	log "FAILED: restart only X/:0 if the snippet is on disk; a full reboot is not required"
	exit 5
fi

gpu=$(read_gpu) || gpu=0
echo "$gpu" >"$STATE"
log "starting from ${gpu}MHz"

while :; do
	temp=$(read_temp) || temp=0
	gpu=$(read_gpu) || gpu=0
	log "check gpu=${gpu}MHz temp=${temp}C"

	if [ "$temp" -ge "$STOP_TEMP_C" ] 2>/dev/null; then
		log "DONE: thermal stop ${temp}C — reset"
		reset_gpu
		exit 0
	fi
	if [ "$temp" -ge "$WARN_TEMP_C" ] 2>/dev/null; then
		log "WARN: temp ${temp}C >= ${WARN_TEMP_C}C"
	fi
	if [ "$gpu" -ge "$MAX_MHZ" ]; then
		log "DONE: max ${MAX_MHZ}MHz"
		exit 0
	fi

	before=$gpu
	if ! after=$(bump_one_step "$before"); then
		log "DONE: no higher clock below ${MAX_MHZ}MHz (now ${before}MHz)"
		exit 0
	fi
	log "bump ${before} -> ${after}MHz temp=$(read_temp)C"
	echo "$after" >"$STATE"
	sleep "$INTERVAL_S"
done