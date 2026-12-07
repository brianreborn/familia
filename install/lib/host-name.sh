#!/bin/sh
# install/lib/host-name.sh — resolve and persist the machine's familia host/worker name.
# POSIX sh. Sourced by install/termux/worker and, later, by install/termux/install.sh,
# install/linux/install.sh, and install/unix/install.sh. Do not fork a second copy or
# a second pin file: the canonical path is the same as scripts/hostname_pin.py
# ($XDG_STATE_HOME/familia/hostname, else ~/.local/state/familia/hostname).
#
# Resolve order:
#   1. explicit override (--name / FW_NAME / FAMILIA_HOST) — still persisted
#   2. existing familia or worker state (canonical pin, worker name, swarm conf,
#      ~/.familia*, git/ssh key comments, old setup files). Existing pins such
#      as galaxy1 / galaxy2 are kept as-is.
#   3. if nothing is saved: model prefix plus a short stable per-device suffix
#      (never the bare prefix alone). Two unpinned A57s must never both become a57.
# Then write the canonical pin and reuse it on every run. Never prompt.
#
# Fresh-name scheme: {prefix}-{suffix} where prefix is the device model slug
# (a57, note9, …; linux uses machine-id / install-id) and suffix is the first 6
# hex chars of sha256 of a non-secret stable id, in order:
#   - Android ID (`settings get secure android_id`, or FW_ANDROID_ID in tests)
#   - else this install's first-run token ($state/install-id), created once
#   - else /etc/machine-id (linux), only when an install-id could not be written
# The raw id is hashed in memory and never stored, printed, or used in the name.
# Never uses a serial or IMEI (in clear or hashed).
# If the swarm's GitHub-visible worker list (public refs/heads/swarm/<name>/*)
# already has that name, allocate the next free index: {cand}-2, {cand}-3, …
# (or {prefix}-1, {prefix}-2, … when no suffix could be made). Tests: FW_TAKEN_NAMES.
#
# Public API:
#   host_pin_path
#   host_name_valid NAME
#   host_name_from_model MODEL [DEVICE]   # prefix only (a57, note9, …)
#   host_name_resolve [OVERRIDE]          # prints the name; persist unless FW_NAME_NOPERSIST=1
#   host_name_persist NAME

host_pin_path() {
  if [ -n "${XDG_STATE_HOME:-}" ]; then echo "$XDG_STATE_HOME/familia/hostname"; return; fi
  echo "${HOME:-}/.local/state/familia/hostname"
}

host_name_valid() {
  printf '%s' "$1" | grep -Eq '^[a-z0-9][a-z0-9_-]{0,31}$'
}

_hn_read_line() {
  [ -f "$1" ] || return 1
  sed -n '/^[[:space:]]*#/d; /^[[:space:]]*$/d; s/[[:space:]]*$//; p; q' "$1" 2>/dev/null
}

_hn_clean() {
  printf '%s' "$1" | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9_-' | cut -c1-32
}

_hn_android_prop() {
  case "$1" in
    ro.product.model)
      if [ -n "${FW_PRODUCT_MODEL:-}" ]; then printf '%s\n' "$FW_PRODUCT_MODEL"; return; fi
      ;;
    ro.product.device)
      if [ -n "${FW_PRODUCT_DEVICE:-}" ]; then printf '%s\n' "$FW_PRODUCT_DEVICE"; return; fi
      ;;
  esac
  command -v getprop >/dev/null 2>&1 || return 0
  getprop "$1" 2>/dev/null || true
}

# Map a product model/device string to a short fleet slug (note9, a57, …).
# This is the prefix only; fresh names add a per-device suffix.
host_name_from_model() {
  raw=$(printf '%s %s' "${1:-}" "${2:-}" | tr 'A-Z' 'a-z')
  case "$raw" in
    *sm-n960*|*crownlte*|*crownqlte*|*note*9*|*note9*) echo note9; return 0 ;;
    *sm-a576*|*a57*|*a576*) echo a57; return 0 ;;
  esac
  s=$(_hn_clean "$raw")
  host_name_valid "$s" && [ ${#s} -ge 2 ] && { echo "$s"; return 0; }
  return 1
}

_hn_from_saved() {
  _pin=$(host_pin_path)
  for f in \
      "$_pin" \
      "${FW_STATE:-${HOME:-}/.config/familia-worker}/name" \
      "${HOME:-}/.config/familia-worker/name" \
      "${HOME:-}/.config/familia/hostname" \
      "${HOME:-}/.config/familia/host" \
      "${HOME:-}/.local/state/familia/hostname" \
      "${HOME:-}/familia/hostname" \
      "${HOME:-}/.familia" \
      "${HOME:-}/.familia/hostname" \
      "${HOME:-}/.familia-host"
  do
    n=$(_hn_read_line "$f") || continue
    n=$(_hn_clean "$n")
    host_name_valid "$n" && { echo "$n"; return 0; }
  done
  for c in "${SWARM_DIR:-${HOME:-}/swarm}/swarm-pull.conf" "${HOME:-}/swarm/swarm-pull.conf"; do
    [ -f "$c" ] || continue
    n=$(sed -n 's/^export SWARM_RUNNER=//p; s/^export SWARM_HOST=//p; s/^SWARM_RUNNER=//p; s/^SWARM_HOST=//p' "$c" | head -n1)
    n=$(_hn_clean "$n")
    host_name_valid "$n" && { echo "$n"; return 0; }
  done
  for pub in "${HOME:-}/.ssh/"*.pub; do
    [ -f "$pub" ] || continue
    comm=$(awk '{print $NF}' "$pub" 2>/dev/null)
    case "$comm" in *@*) comm=${comm##*@} ;; esac
    comm=$(_hn_clean "$comm")
    host_name_valid "$comm" || continue
    case "$comm" in
      galaxy[0-9]*|note9|note9-*|a57|a57-*|phone[0-9]*|pixel*) echo "$comm"; return 0 ;;
    esac
  done
  if command -v git >/dev/null 2>&1; then
    g=$(git config --global --get familia.host 2>/dev/null || true)
    g=$(_hn_clean "$g")
    host_name_valid "$g" && { echo "$g"; return 0; }
  fi
  return 1
}

_hn_sha6() {
  # first 6 hex chars of sha256 of stdin. Never prints the input.
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum | cut -c1-6
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 | cut -c1-6
  elif command -v openssl >/dev/null 2>&1; then
    openssl dgst -sha256 | awk '{print substr($NF,1,6)}'
  else
    return 1
  fi
}

_hn_install_id_path() {
  echo "$(dirname -- "$(host_pin_path)")/install-id"
}

_hn_android_id() {
  # Print the Android ID to stdout for hashing only. Caller must not log it.
  if [ -n "${FW_ANDROID_ID:-}" ]; then printf '%s' "$FW_ANDROID_ID"; return 0; fi
  _id=""
  if command -v settings >/dev/null 2>&1; then
    _id=$(settings get secure android_id 2>/dev/null || true)
  fi
  if [ -z "$_id" ] && command -v cmd >/dev/null 2>&1; then
    _id=$(cmd settings get secure android_id 2>/dev/null || true)
  fi
  case "$_id" in
    ""|null|NULL) return 1 ;;
  esac
  # hex-ish id only; reject anything that looks like a serial slogan
  printf '%s' "$_id" | grep -Eq '^[0-9a-fA-F]{8,32}$' || return 1
  printf '%s' "$_id"
}

_hn_device_suffix() {
  # 6-char hex, or empty if no stable source. Never emits the raw id.
  _src=$(_hn_android_id 2>/dev/null || true)
  if [ -z "$_src" ]; then
    _ip=$(_hn_install_id_path)
    if [ -s "$_ip" ]; then
      _src=$(_hn_read_line "$_ip") || true
    else
      if [ "${FW_NAME_NOPERSIST:-}" != 1 ]; then
        mkdir -p "$(dirname -- "$_ip")" 2>/dev/null || true
        _src=$(head -c 16 /dev/urandom 2>/dev/null | od -An -tx1 | tr -d ' \n')
        if [ -n "$_src" ] && [ -d "$(dirname -- "$_ip")" ]; then
          printf '%s\n' "$_src" > "$_ip.tmp.$$" && mv -f "$_ip.tmp.$$" "$_ip"
        fi
      fi
    fi
  fi
  if [ -z "$_src" ] && [ -n "${FW_MACHINE_ID:-}" ]; then
    _src=$FW_MACHINE_ID
  fi
  if [ -z "$_src" ] && [ ! -s "$(_hn_install_id_path)" ]; then
    # last resort on linux when the state dir could not be written
    if [ -r /etc/machine-id ]; then
      _src=$(tr -d ' \n' </etc/machine-id)
    elif [ -r /var/lib/dbus/machine-id ]; then
      _src=$(tr -d ' \n' </var/lib/dbus/machine-id)
    fi
  fi
  [ -n "$_src" ] || return 1
  printf '%s' "$_src" | _hn_sha6
}

_hn_fresh_prefix() {
  m=$(_hn_android_prop ro.product.model)
  d=$(_hn_android_prop ro.product.device)
  if p=$(host_name_from_model "$m" "$d"); then echo "$p"; return 0; fi
  h=$(hostname 2>/dev/null | cut -d. -f1)
  h=$(_hn_clean "$h")
  case "$h" in localhost|localhost6|android|"") echo linux; return 0 ;; esac
  host_name_valid "$h" && { echo "$h"; return 0; }
  echo linux
}

_hn_taken_names() {
  # One name per line. Tests set FW_TAKEN_NAMES (space or comma separated).
  if [ -n "${FW_TAKEN_NAMES:-}" ]; then
    printf '%s\n' "$FW_TAKEN_NAMES" | tr ',; ' '\n\n\n' | sed '/^$/d'
    return 0
  fi
  [ "${FW_SKIP_REMOTE_NAMES:-}" = 1 ] && return 0
  _url=${FAMILIA_REPO_URL:-https://github.com/brianreborn/familia.git}
  command -v git >/dev/null 2>&1 || return 0
  git ls-remote --heads "$_url" 'refs/heads/swarm/*' 2>/dev/null \
    | awk '{print $2}' \
    | sed -n 's|^refs/heads/swarm/\([^/]*\)/.*|\1|p' \
    | sort -u
}

_hn_is_taken() {
  printf '%s\n' "$2" | grep -Fxq "$1"
}

_hn_allocate() {
  # _hn_allocate PREFIX [SUFFIX] — never returns the bare prefix for a fresh name.
  _pref=$1
  _suf=${2:-}
  _taken=$(_hn_taken_names)
  _cand=""
  [ -n "$_suf" ] && _cand="${_pref}-${_suf}"
  if [ -n "$_cand" ] && host_name_valid "$_cand" && ! _hn_is_taken "$_cand" "$_taken"; then
    echo "$_cand"
    return 0
  fi
  if [ -n "$_cand" ]; then
    _i=2
    while [ "$_i" -lt 100 ]; do
      _n="${_cand}-$_i"
      host_name_valid "$_n" || break
      if ! _hn_is_taken "$_n" "$_taken"; then echo "$_n"; return 0; fi
      _i=$((_i+1))
    done
  fi
  _i=1
  while [ "$_i" -lt 100 ]; do
    _n="${_pref}-$_i"
    host_name_valid "$_n" || break
    if ! _hn_is_taken "$_n" "$_taken"; then echo "$_n"; return 0; fi
    _i=$((_i+1))
  done
  return 1
}

_hn_from_device() {
  # leave room for -<6 hex> and a -NN taken-suffix inside the 32-char name limit
  _pref=$(_hn_fresh_prefix | cut -c1-22)
  [ -n "$_pref" ] || return 1
  _suf=$(_hn_device_suffix) || _suf=""
  _hn_allocate "$_pref" "$_suf"
}

host_name_persist() {
  n=$1
  host_name_valid "$n" || return 1
  [ "${FW_NAME_NOPERSIST:-}" = 1 ] && return 0
  _pin=$(host_pin_path)
  _dir=$(dirname "$_pin")
  mkdir -p "$_dir" 2>/dev/null || true
  printf '%s\n' "$n" > "$_pin.tmp.$$" && mv -f "$_pin.tmp.$$" "$_pin"
  _ws=${FW_STATE:-${HOME:-}/.config/familia-worker}
  mkdir -p "$_ws" 2>/dev/null || true
  if [ -d "$_ws" ]; then
    printf '%s\n' "$n" > "$_ws/name.tmp.$$" && mv -f "$_ws/name.tmp.$$" "$_ws/name"
  fi
}

host_name_resolve() {
  # host_name_resolve [OVERRIDE]
  n=${1:-}
  [ -z "$n" ] && n=${FW_NAME:-}
  [ -z "$n" ] && n=${FAMILIA_HOST:-}
  n=$(_hn_clean "$n")
  if [ -n "$n" ] && host_name_valid "$n"; then
    host_name_persist "$n" || true
    echo "$n"
    return 0
  fi
  if n=$(_hn_from_saved); then
    host_name_persist "$n" || true
    echo "$n"
    return 0
  fi
  if n=$(_hn_from_device); then
    host_name_persist "$n" || true
    echo "$n"
    return 0
  fi
  return 1
}
