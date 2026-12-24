#!/bin/sh
# install/lib/preflight.sh: checks before install.sh changes anything.
# POSIX sh. Sourced by install.sh (call preflight PREFIX) or run directly:
#   sh install/lib/preflight.sh [PREFIX]
# Checks, all reported together, each with a plain fix:
#   - bootstrap (install.sh before clone): git only, plus disk/memory
#   - tools: git, curl (or wget), python3 >= 3.8, tar, a sha256 tool
#   - locale: a C/POSIX/empty locale is switched to UTF-8 for this run
#   - disk: FAMILIA_MIN_DISK_MB free where PREFIX will live (default 3072)
#   - memory: FAMILIA_MIN_RAM_MB total (default 1024)
# Returns 0 when everything holds, 1 otherwise. Prints nothing secret.

_pf_say() { printf 'install.sh: preflight: %s\n' "$*" >&2; }

_pf_pkg_hint() {
  # $* = missing tool names. Prints the command for this OS.
  if [ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux/files/usr ]; then
    printf 'pkg install %s' "$*"
  else
    case "$(uname -s 2>/dev/null)" in
      FreeBSD) printf 'pkg install %s' "$*" ;;
      Darwin) printf 'brew install %s' "$*" ;;
      Linux)
        if command -v apt-get >/dev/null 2>&1; then printf 'sudo apt-get install %s' "$*"
        elif command -v dnf >/dev/null 2>&1; then printf 'sudo dnf install %s' "$*"
        elif command -v pacman >/dev/null 2>&1; then printf 'sudo pacman -S %s' "$*"
        elif command -v apk >/dev/null 2>&1; then printf 'sudo apk add %s' "$*"
        else printf 'install with your package manager: %s' "$*"; fi ;;
      *) printf 'install with your package manager: %s' "$*" ;;
    esac
  fi
}

preflight_locale() {
  _pf_loc=${LC_ALL:-${LC_CTYPE:-${LANG:-}}}
  case "$_pf_loc" in
    ""|C|POSIX)
      _pf_utf=
      if command -v locale >/dev/null 2>&1; then
        for _c in C.UTF-8 C.utf8 en_US.UTF-8 en_US.utf8; do
          if locale -a 2>/dev/null | grep -qx "$_c"; then _pf_utf=$_c; break; fi
        done
      fi
      [ -n "$_pf_utf" ] || _pf_utf=C.UTF-8
      [ -z "${LC_ALL:-}" ] || unset LC_ALL
      LANG=$_pf_utf; LC_CTYPE=$_pf_utf; PYTHONUTF8=1
      export LANG LC_CTYPE PYTHONUTF8
      _pf_say "locale was '${_pf_loc:-unset}'; using $_pf_utf for this run"
      ;;
  esac
  return 0
}

preflight_tools() {
  _pf_missing=
  for _t in git tar python3; do
    command -v "$_t" >/dev/null 2>&1 || _pf_missing="$_pf_missing $_t"
  done
  if ! command -v curl >/dev/null 2>&1 && ! command -v wget >/dev/null 2>&1; then
    _pf_missing="$_pf_missing curl"
  fi
  if ! command -v sha256sum >/dev/null 2>&1 && ! command -v shasum >/dev/null 2>&1 \
     && ! command -v sha256 >/dev/null 2>&1; then
    _pf_missing="$_pf_missing coreutils"
  fi
  if command -v python3 >/dev/null 2>&1; then
    if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' >/dev/null 2>&1; then
      _pf_say "python3 is older than 3.8 ($(python3 -V 2>&1)); install a newer python3"
      _pf_missing="$_pf_missing python3>=3.8"
    fi
  fi
  if [ -n "$_pf_missing" ]; then
    _pf_names=$(printf '%s\n' "$_pf_missing" | sed 's/python3>=3.8/python3/; s/^ //')
    case " $_pf_names " in *" python3 "*)
      if [ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux/files/usr ]; then
        _pf_names=$(printf '%s' "$_pf_names" | sed 's/python3/python/')
      fi ;;
    esac
    _pf_say "missing tools:$_pf_missing"
    _pf_say "fix: $(_pf_pkg_hint $_pf_names)   (or re-run with --auto-deps after a checkout exists)"
    return 1
  fi
  return 0
}

# _pf_free_mb DIR: free MiB on the filesystem holding DIR (or its nearest existing parent).
_pf_free_mb() {
  _d=$1
  while [ -n "$_d" ] && [ ! -d "$_d" ]; do
    _n=$(dirname -- "$_d"); [ "$_n" = "$_d" ] && break; _d=$_n
  done
  [ -d "$_d" ] || _d=.
  df -Pk -- "$_d" 2>/dev/null | awk 'NR==2 { print int($4/1024) }'
}

_pf_ram_mb() {
  if [ -r /proc/meminfo ]; then
    awk '/^MemTotal:/ { print int($2/1024); exit }' /proc/meminfo
  elif command -v sysctl >/dev/null 2>&1; then
    _b=$(sysctl -n hw.physmem 2>/dev/null || sysctl -n hw.memsize 2>/dev/null)
    case "$_b" in ''|*[!0-9]*) ;; *) echo $((_b / 1048576)) ;; esac
  fi
}

preflight_space() {
  _pf_prefix=$1
  _pf_rc=0
  _need=${FAMILIA_MIN_DISK_MB:-3072}
  _free=$(_pf_free_mb "$_pf_prefix")
  if [ -n "$_free" ]; then
    if [ "$_free" -lt "$_need" ]; then
      _pf_say "only ${_free} MB free for $_pf_prefix; need ${_need} MB (code, runtime and the default model)"
      _pf_say "fix: free space, or install elsewhere: INSTALL_PREFIX=/path/with/space sh install.sh"
      _pf_rc=1
    fi
  else
    _pf_say "could not read free disk space for $_pf_prefix; continuing"
  fi
  _rneed=${FAMILIA_MIN_RAM_MB:-1024}
  _ram=$(_pf_ram_mb)
  if [ -n "$_ram" ]; then
    if [ "$_ram" -lt "$_rneed" ]; then
      _pf_say "this machine has ${_ram} MB of memory; the smallest model needs ${_rneed} MB"
      _pf_rc=1
    fi
  else
    _pf_say "could not read total memory; continuing"
  fi
  return $_pf_rc
}

preflight_bootstrap() {
  # Before a checkout exists: only git is required on PATH (curl is optional — git clone is enough).
  _pf_all=0
  preflight_locale
  if ! command -v git >/dev/null 2>&1; then
    _pf_say "missing tools: git"
    _pf_say "fix: $(_pf_pkg_hint git)"
    _pf_all=1
  fi
  preflight_space "${1:-$HOME/familia}" || _pf_all=1
  return $_pf_all
}

preflight() {
  _pf_all=0
  preflight_locale
  preflight_tools || _pf_all=1
  preflight_space "${1:-$HOME/familia}" || _pf_all=1
  return $_pf_all
}

# Run directly: sh install/lib/preflight.sh [PREFIX]
case "${0##*/}" in
  preflight.sh)
    if preflight "${1:-${INSTALL_PREFIX:-$HOME/familia}}"; then
      _pf_say "ok"; exit 0
    fi
    exit 1 ;;
esac
