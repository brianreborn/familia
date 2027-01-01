#!/bin/sh
# install/lib/llama-runtime.sh: refuse a llama-server runtime known to be broken.
# POSIX sh. Source it and call llama_runtime_check [EXE], or run:
#   sh install/lib/llama-runtime.sh [EXE]     (default: llama-server on PATH)
# --version shapes understood:
#   "version: 1.1.1 (build 0, commit unknown)"   Termux/distro package (semver)
#   "version: 6550 (abcdef0)"                    upstream build number
# Package versions below FAMILIA_LLAMA_MIN_PKG (default 1.1.1) are refused:
# 1.0.0 hangs on the first request. Upstream builds below FAMILIA_LLAMA_MIN_BUILD
# (default 1) are refused. On Termux with AUTO_DEPS=1 the package is upgraded
# (pkg upgrade llama-cpp), then checked again. Exit/return: 0 ok or no runtime
# on PATH (a prebuilt is fetched later), 2 refused, 3 does not run.

_lr_say() { printf 'llama-runtime: %s\n' "$*" >&2; }

# _lr_ver_ge A B: semver A >= B (numeric fields, missing = 0)
_lr_ver_ge() {
  awk -v a="$1" -v b="$2" 'BEGIN {
    na = split(a, x, "."); nb = split(b, y, ".")
    n = na > nb ? na : nb
    for (i = 1; i <= n; i++) { p = x[i] + 0; q = y[i] + 0
      if (p > q) exit 0; if (p < q) exit 1 }
    exit 0 }'
}

# llama_runtime_version_ok "VERSION OUTPUT": 0 ok, 2 refused (message printed)
llama_runtime_version_ok() {
  _lr_line=$(printf '%s\n' "$1" | awk 'tolower($0) ~ /^version:/ { print; exit }')
  _lr_v=$(printf '%s\n' "$_lr_line" | awk '{ print $2 }')
  _min_pkg=${FAMILIA_LLAMA_MIN_PKG:-1.1.1}
  _min_build=${FAMILIA_LLAMA_MIN_BUILD:-1}
  case "$_lr_v" in
    *.*)
      case "$_lr_v" in *[!0-9.]*) _lr_say "unrecognized version '$_lr_v'; not refusing"; return 0 ;; esac
      if _lr_ver_ge "$_lr_v" "$_min_pkg"; then return 0; fi
      _lr_say "llama-server package $_lr_v is too old (need $_min_pkg or newer; 1.0.0 hangs on the first request)"
      return 2 ;;
    ''|*[!0-9]*)
      _lr_say "could not read a version from: ${_lr_line:-$(printf '%s\n' "$1" | head -n 1)}; not refusing"
      return 0 ;;
    *)
      if [ "$_lr_v" -ge "$_min_build" ]; then return 0; fi
      _lr_say "llama-server build $_lr_v is older than b$_min_build"
      return 2 ;;
  esac
}

_lr_is_termux() { [ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux/files/usr ]; }

llama_runtime_check() {
  _lr_exe=${1:-}
  if [ -z "$_lr_exe" ]; then
    _lr_exe=$(command -v llama-server 2>/dev/null) || _lr_exe=
    [ -n "$_lr_exe" ] || return 0
  fi
  if ! _lr_out=$("$_lr_exe" --version 2>&1); then
    _lr_say "$_lr_exe does not run: $(printf '%s\n' "$_lr_out" | head -n 1)"
    return 3
  fi
  _lr_rc=0; llama_runtime_version_ok "$_lr_out" || _lr_rc=$?
  [ "$_lr_rc" = 0 ] && return 0
  if _lr_is_termux; then
    if [ "${AUTO_DEPS:-0}" = 1 ]; then
      _lr_say "upgrading: pkg upgrade -y llama-cpp (AUTO_DEPS=1)"
      _lr_pkgs=llama-cpp
      pkg list-installed 2>/dev/null | grep -q '^llama-cpp-backend-vulkan/' && _lr_pkgs="$_lr_pkgs llama-cpp-backend-vulkan"
      # shellcheck disable=SC2086
      pkg upgrade -y $_lr_pkgs >&2 || { _lr_say "upgrade failed"; return 2; }
      _lr_out=$("$_lr_exe" --version 2>&1) || return 3
      llama_runtime_version_ok "$_lr_out" && { _lr_say "upgraded; runtime ok"; return 0; }
      return 2
    fi
    _lr_say "fix: pkg upgrade llama-cpp   (or re-run with --auto-deps / AUTO_DEPS=1)"
  else
    _lr_say "fix: upgrade or remove $_lr_exe so the pinned prebuilt is used"
  fi
  return 2
}

case "${0##*/}" in
  llama-runtime.sh)
    llama_runtime_check "${1:-}"; _rc=$?
    [ "$_rc" = 0 ] && _lr_say "ok"
    exit "$_rc" ;;
esac
