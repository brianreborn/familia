#!/bin/sh
# familia-worker common helpers (POSIX sh). Sourced by the other scripts.
# The model catalog, swap/budget picker and hostname pin live in install/lib/
# (model-tier.sh, host-name.sh). Source them via source_libs (do not copy that policy here).
FW_HOME=${FW_HOME:-$HOME}
FW_PREFIX=${FW_PREFIX:-${PREFIX:-/data/data/com.termux/files/usr}}
FW_DIR=${FW_DIR:-$FW_HOME/familia-worker}
FW_STATE=${FW_STATE:-$FW_HOME/.config/familia-worker}
SWARM_DIR=${SWARM_DIR:-$FW_HOME/swarm}
FAMILIA_ROOT=${FAMILIA_ROOT:-$FW_HOME/familia}
MODEL_DIR=${MODEL_DIR:-$FW_HOME/.local/share/gguf/models/general}
FW_KEY_FILE=${FW_KEY_FILE:-$FW_HOME/.config/familia/instances/${FW_PORT:-18114}/api-keys}
GH_CONFIG_DIR=${GH_CONFIG_DIR:-$SWARM_DIR/gh-config}
export GH_CONFIG_DIR
PATH="$FW_PREFIX/bin:$PATH"; export PATH

# Read by the scripts that source this file (setup.sh, update.sh).
# shellcheck disable=SC2034
REPO_URL=${FAMILIA_REPO_URL:-https://github.com/brianreborn/familia.git}
# shellcheck disable=SC2034
REPO_SLUG=${FAMILIA_REPO_SLUG:-brianreborn/familia}
# shellcheck disable=SC2034
OVERLAY_BRANCH=${FW_OVERLAY_BRANCH:-main}
# shellcheck disable=SC2034
OVERLAY_CACHE=${FW_OVERLAY_CACHE:-$FW_HOME/.cache/familia-worker-overlay}
# Sparse familia checkout: swarm-pull, installers, graph.
# shellcheck disable=SC2034
SPARSE_PATHS=${FW_SPARSE_PATHS:-scripts/swarm install graph.yaml}

say()  { printf 'fw: %s\n' "$*" >&2; }
warn() { printf 'fw: WARN %s\n' "$*" >&2; }
die()  { printf 'fw: ERROR %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
is_termux() { [ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux ] || [ "${FW_ALLOW_NON_TERMUX:-0}" = 1 ]; }
valid_name() {
  if type host_name_valid >/dev/null 2>&1; then host_name_valid "$1"; return; fi
  printf '%s' "$1" | grep -Eq '^[a-z0-9][a-z0-9_-]{0,31}$'
}

repo_dir() {
  if [ -d "$FAMILIA_ROOT/repo/.git" ]; then echo "$FAMILIA_ROOT/repo"
  elif [ -d "$FAMILIA_ROOT/.git" ]; then echo "$FAMILIA_ROOT"
  else echo "$FAMILIA_ROOT/repo"; fi
}
worker_name() {
  # Saved pin / --name override / device-model default. Never prompts.
  if type host_name_resolve >/dev/null 2>&1; then
    if [ -n "${FW_NAME:-}" ]; then host_name_resolve "$FW_NAME"; return; fi
    host_name_resolve
    return
  fi
  if [ -n "${FW_NAME:-}" ]; then echo "$FW_NAME"; return; fi
  if [ -s "$FW_STATE/name" ]; then cat "$FW_STATE/name"; return; fi
  return 1
}
cfg_get() { [ -f "$FW_STATE/$1" ] && cat "$FW_STATE/$1" || echo "${2:-}"; }
pid_alive() { [ -s "$1" ] && kill -0 "$(cat "$1")" 2>/dev/null; }
llama_healthy() {
  # llama_healthy [PORT]
  _p=${1:-${FW_PORT:-18114}}
  have curl && curl -fsS -m 3 "http://127.0.0.1:$_p/health" >/dev/null 2>&1
}
pid_rss_mib() {
  # pid_rss_mib PID — VmRSS in MiB, or empty
  [ -n "${1:-}" ] && [ -r "/proc/$1/status" ] || return 0
  awk '/^VmRSS:/{printf "%d", $2/1024}' "/proc/$1/status" 2>/dev/null
}

# Source install/lib/model-tier.sh from the checkout, this tree, or a deployed copy.
source_tier() {
  _sh=""
  for _c in \
      "${FW_TIER_LIB:-}" \
      "$(repo_dir 2>/dev/null)/install/lib/model-tier.sh" \
      "$HERE/../../lib/model-tier.sh" \
      "$HERE/../../../lib/model-tier.sh" \
      "$HERE/lib/model-tier.sh" \
      "$FW_DIR/lib/model-tier.sh"
  do
    [ -n "$_c" ] && [ -f "$_c" ] && _sh=$_c && break
  done
  [ -n "$_sh" ] || die "install/lib/model-tier.sh not found (checkout install/lib or $FW_DIR/lib)"
  # shellcheck disable=SC2034
  MODEL_TIER_SH=$_sh
  MODEL_TIER_DIR=$(CDPATH='' cd -- "$(dirname -- "$_sh")" && pwd)
  # shellcheck disable=SC2034
  MODEL_CATALOG=$MODEL_TIER_DIR/models.tsv
  # shellcheck disable=SC1090
  . "$_sh"
}

# Source install/lib/host-name.sh from the same directory as the picker.
source_host() {
  _sh=""
  for _c in       "${FW_HOST_LIB:-}"       "${MODEL_TIER_DIR:-}/host-name.sh"       "$(repo_dir 2>/dev/null)/install/lib/host-name.sh"       "$HERE/../../lib/host-name.sh"       "$HERE/../../../lib/host-name.sh"       "$HERE/lib/host-name.sh"       "$FW_DIR/lib/host-name.sh"
  do
    [ -n "$_c" ] && [ -f "$_c" ] && _sh=$_c && break
  done
  [ -n "$_sh" ] || die "install/lib/host-name.sh not found (checkout install/lib or $FW_DIR/lib)"
  # shellcheck disable=SC1090
  . "$_sh"
}

source_libs() { source_tier; source_host; }

# Do not start (or kill) a port already reserved or already bound.
fw_port_busy() {
  fw_port_reserved "$1" && return 0
  if have ss; then
    ss -lnt 2>/dev/null | grep -Eq ":$1[ )]" && return 0
  fi
  # IPv4 listen ports from /proc/net/tcp (hex).
  if [ -r /proc/net/tcp ]; then
    awk -v p="$1" 'NR>1 {
      split($2, a, ":");
      if (strtonum("0x" a[2])==p+0) exit 0
    }
    END { exit 1 }' /proc/net/tcp 2>/dev/null && return 0
  fi
  return 1
}

model_path() { echo "$MODEL_DIR/$(model_field "$1" file)"; }
mmproj_path() {
  _f=$(model_field "$1" mmproj_file)
  [ -n "$_f" ] && echo "$MODEL_DIR/$_f"
}

battery_read() {
  t=""; p=""; s=""
  if have termux-battery-status; then
    j=$(timeout 6 termux-battery-status 2>/dev/null || true)
    if [ -n "$j" ]; then
      t=$(printf '%s' "$j" | sed -n 's/.*"temperature"[^0-9-]*\(-\{0,1\}[0-9.]*\).*/\1/p' | head -n1)
      p=$(printf '%s' "$j" | sed -n 's/.*"percentage"[^0-9]*\([0-9]*\).*/\1/p' | head -n1)
      s=$(printf '%s' "$j" | sed -n 's/.*"status"[^"]*"\([A-Z_]*\)".*/\1/p' | head -n1)
    fi
  fi
  B=${FW_BATT_SYSFS:-/sys/class/power_supply/battery}
  if [ -z "$t" ] && [ -r "$B/temp" ]; then
    r=$(cat "$B/temp" 2>/dev/null || true); [ -n "$r" ] && t=$(awk -v x="$r" 'BEGIN{printf "%.1f", x/10}')
  fi
  [ -z "$p" ] && [ -r "$B/capacity" ] && p=$(cat "$B/capacity" 2>/dev/null || true)
  [ -z "$s" ] && [ -r "$B/status" ] && s=$(tr 'a-z' 'A-Z' < "$B/status" 2>/dev/null | tr ' ' '_' || true)
  echo "${t:--} ${p:--} ${s:--}"
}

key_file_for() {
  # key_file_for PORT
  echo "$FW_HOME/.config/familia/instances/$1/api-keys"
}
