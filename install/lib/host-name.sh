#!/bin/sh
# install/lib/host-name.sh — resolve and persist the machine's familia host/worker name.
# POSIX sh. Sourced by install/termux/worker and, later, install/termux/install.sh
# and install/linux/install.sh. Do not fork a second pin file: the canonical path is
# the same as scripts/hostname_pin.py ($XDG_STATE_HOME/familia/hostname, else
# ~/.local/state/familia/hostname).
#
# Resolve order:
#   1. explicit override (--name / FW_NAME / FAMILIA_HOST) — still persisted
#   2. existing familia or worker state (canonical pin, worker name, swarm conf,
#      ~/.familia*, git/ssh key comments, old setup files)
#   3. if nothing is saved: derive from the device model (note9, a57, …), else the
#      system hostname; never prompt, never invent galaxyN for a fresh device
#   4. (opt-in, HOST_NAME_GENERATE=1, used by the graph installers) if nothing at all
#      is usable, generate a role-style name: <HOST_NAME_ROLE|node>-<6 hex id>
# The name is only a label for THIS machine; it never has to match a graph node id.
# Then write the canonical pin and reuse it on every run.
#
# Public API:
#   host_pin_path
#   host_name_valid NAME
#   host_name_resolve [OVERRIDE]   # prints the name; persist unless FW_NAME_NOPERSIST=1
#   host_name_persist NAME

host_pin_path() {
  if [ -n "${XDG_STATE_HOME:-}" ]; then echo "$XDG_STATE_HOME/familia/hostname"; return; fi
  echo "${HOME:-}/.local/state/familia/hostname"
}

host_name_valid() {
  printf '%s' "$1" | grep -Eq '^[a-z0-9][a-z0-9_-]{0,31}$'
}

_hn_read_line() {
  # first non-empty, non-comment line from a file
  [ -f "$1" ] || return 1
  sed -n '/^[[:space:]]*#/d; /^[[:space:]]*$/d; s/[[:space:]]*$//; p; q' "$1" 2>/dev/null
}

_hn_clean() {
  printf '%s' "$1" | tr 'A-Z' 'a-z' | tr -cd 'a-z0-9_-' | cut -c1-32
}

_hn_android_prop() {
  # _hn_android_prop KEY — tests may set FW_PRODUCT_MODEL / FW_PRODUCT_DEVICE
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
host_name_from_model() {
  raw=$(printf '%s %s' "${1:-}" "${2:-}" | tr 'A-Z' 'a-z')
  case "$raw" in
    *sm-n960*|*crownlte*|*crownqlte*|*note*9*|*note9*) echo note9; return 0 ;;
    *sm-a576*|*a57*|*a576*) echo a57; return 0 ;;
  esac
  # generic: keep alnum slug if it looks usable
  s=$(_hn_clean "$raw")
  host_name_valid "$s" && [ ${#s} -ge 2 ] && { echo "$s"; return 0; }
  return 1
}

_hn_from_saved() {
  # Walk known setup locations. Print the first valid name.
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
  # swarm-pull.conf SWARM_RUNNER / SWARM_HOST
  for c in "${SWARM_DIR:-${HOME:-}/swarm}/swarm-pull.conf" "${HOME:-}/swarm/swarm-pull.conf"; do
    [ -f "$c" ] || continue
    n=$(sed -n 's/^export SWARM_RUNNER=//p; s/^export SWARM_HOST=//p; s/^SWARM_RUNNER=//p; s/^SWARM_HOST=//p' "$c" | head -n1)
    n=$(_hn_clean "$n")
    host_name_valid "$n" && { echo "$n"; return 0; }
  done
  # ssh key comments (last field of *.pub); accept only fleet-like slugs
  for pub in "${HOME:-}/.ssh/"*.pub; do
    [ -f "$pub" ] || continue
    comm=$(awk '{print $NF}' "$pub" 2>/dev/null)
    # user@host -> host
    case "$comm" in *@*) comm=${comm##*@} ;; esac
    comm=$(_hn_clean "$comm")
    host_name_valid "$comm" || continue
    case "$comm" in
      galaxy[0-9]*|note9|a57|a57-*|phone[0-9]*|pixel*) echo "$comm"; return 0 ;;
    esac
  done
  # git config (only if it looks like a host slug, not a person's name)
  if command -v git >/dev/null 2>&1; then
    g=$(git config --global --get familia.host 2>/dev/null || true)
    g=$(_hn_clean "$g")
    host_name_valid "$g" && { echo "$g"; return 0; }
  fi
  return 1
}

_hn_from_device() {
  m=$(_hn_android_prop ro.product.model)
  d=$(_hn_android_prop ro.product.device)
  host_name_from_model "$m" "$d" && return 0
  h=$(hostname 2>/dev/null | cut -d. -f1)
  h=$(_hn_clean "$h")
  case "$h" in localhost|localhost6|android|"") ;; *) host_name_valid "$h" && { echo "$h"; return 0; } ;; esac
  return 1
}

# Role-style generated name (opt-in): phone-3fa91c, laptop-..., desktop-..., else node-...
_hn_generated() {
  _r=$(_hn_clean "${HOST_NAME_ROLE:-node}" | cut -c1-16)
  [ -n "$_r" ] || _r=node
  _id=
  for _f in /etc/machine-id /var/lib/dbus/machine-id /proc/sys/kernel/random/boot_id; do
    _id=$(tr -cd 'a-f0-9' < "$_f" 2>/dev/null | cut -c1-6 || true)
    [ -n "$_id" ] && break
  done
  [ -n "$_id" ] || _id=$(head -c 8 /dev/urandom 2>/dev/null | od -An -tx1 | tr -d ' \n' | cut -c1-6)
  [ -n "$_id" ] || _id=$$
  echo "$_r-$_id"
}

host_name_persist() {
  n=$1
  host_name_valid "$n" || return 1
  [ "${FW_NAME_NOPERSIST:-}" = 1 ] && return 0
  _pin=$(host_pin_path)
  _dir=$(dirname "$_pin")
  mkdir -p "$_dir" 2>/dev/null || true
  printf '%s\n' "$n" > "$_pin.tmp.$$" && mv -f "$_pin.tmp.$$" "$_pin"
  # also keep the worker state copy in sync when that dir exists or can be created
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
  if [ "${HOST_NAME_GENERATE:-}" = 1 ]; then
    n=$(_hn_generated)
    if host_name_valid "$n"; then
      host_name_persist "$n" || true
      echo "$n"
      return 0
    fi
  fi
  return 1
}
