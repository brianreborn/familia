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

# Prefer a checkout that contains install/lib. A stale nested git directory
# without that tree is not used. Logs the choice on stderr. Returns 1, and
# prints the reason, when every existing checkout lacks install/lib.
repo_dir() {
  _pick=""; _fallback=""
  _here_repo=""
  if [ -n "${HERE:-}" ] && [ -f "$HERE/../../lib/model-tier.sh" ]; then
    _here_repo=$(CDPATH= cd -- "$HERE/../../.." 2>/dev/null && pwd || true)
  fi
  for _c in "$_here_repo" "$FAMILIA_ROOT" "$FAMILIA_ROOT/repo" "$OVERLAY_CACHE"; do
    [ -n "$_c" ] || continue
    if [ -f "$_c/install/lib/model-tier.sh" ]; then
      # A checkout whose model-tier.sh predates device_tier and launch_flags is stale: setup.sh
      # would die on it, or bake serve scripts with no --jinja and no --tools grant (LFM3 gets no
      # tools). Remember it as a fallback and keep looking at the refreshed overlay.
      if grep -q '^device_tier()' "$_c/install/lib/model-tier.sh" 2>/dev/null \
         && grep -q '^launch_flags()' "$_c/install/lib/model-tier.sh" 2>/dev/null; then
        _pick="$_c"
        break
      fi
      [ -n "$_fallback" ] || _fallback="$_c"
    fi
  done
  [ -n "$_pick" ] || _pick="$_fallback"
  if [ -n "$_pick" ]; then
    say "repo: $_pick"
    printf '%s\n' "$_pick"
    return 0
  fi
  _stale=0
  for _c in "$FAMILIA_ROOT/repo" "$FAMILIA_ROOT" "$OVERLAY_CACHE"; do
    if [ -n "$_c" ] && [ -d "$_c/.git" ]; then
      _stale=1
      break
    fi
  done
  if [ "$_stale" = 1 ]; then
    printf 'fw: ERROR no familia checkout has install/lib (checked %s/repo, %s, %s)\n' \
      "$FAMILIA_ROOT" "$FAMILIA_ROOT" "$OVERLAY_CACHE" >&2
    return 1
  fi
  say "repo: $FAMILIA_ROOT/repo (not cloned yet)"
  printf '%s\n' "$FAMILIA_ROOT/repo"
  return 0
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
  _rd=$(repo_dir) || _rd=""
  _from_repo=""
  [ -n "$_rd" ] && _from_repo="$_rd/install/lib/model-tier.sh"
  _sh=""
  for _c in \
      "${FW_TIER_LIB:-}" \
      "$HERE/../../lib/model-tier.sh" \
      "$HERE/../../../lib/model-tier.sh" \
      "$_from_repo" \
      "$HERE/lib/model-tier.sh" \
      "$FW_DIR/lib/model-tier.sh" \
      "$OVERLAY_CACHE/install/lib/model-tier.sh"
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
  _rd=$(repo_dir) || _rd=""
  _from_repo=""
  [ -n "$_rd" ] && _from_repo="$_rd/install/lib/host-name.sh"
  _sh=""
  for _c in \
      "${FW_HOST_LIB:-}" \
      "${MODEL_TIER_DIR:-}/host-name.sh" \
      "$OVERLAY_CACHE/install/lib/host-name.sh" \
      "$_from_repo" \
      "$HERE/../../lib/host-name.sh" \
      "$HERE/../../../lib/host-name.sh" \
      "$HERE/lib/host-name.sh" \
      "$FW_DIR/lib/host-name.sh"
  do
    [ -n "$_c" ] && [ -f "$_c" ] && _sh=$_c && break
  done
  [ -n "$_sh" ] || die "install/lib/host-name.sh not found (checkout install/lib or $FW_DIR/lib)"
  # shellcheck disable=SC1090
  . "$_sh"
}

source_libs() {
  source_tier; source_host
  # Device tier chosen by setup.sh (install/lib/model-profiles.tsv). An env value wins.
  if [ -z "${FW_DEVICE_TIER:-}" ] && [ -s "$FW_STATE/device-tier" ]; then
    FW_DEVICE_TIER=$(cat "$FW_STATE/device-tier"); export FW_DEVICE_TIER
  fi
}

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
