#!/bin/sh
# install/lib/preliminary-stock.sh — run install/deps.sh from installers (POSIX sh).
# Sourced after a checkout exists. Call: familia_preliminary_stock REPO_ROOT TAG
# TAG is the log prefix (e.g. install.sh or familia-unix).

familia_is_termux() {
  [ -n "${TERMUX_VERSION:-}" ] && return 0
  [ -d /data/data/com.termux/files/usr ] && return 0
  case "${PREFIX:-}" in *com.termux*) return 0 ;; esac
  return 1
}

familia_preliminary_stock() {
  _root=$1
  _tag=${2:-familia}
  _say() { printf '%s: %s\n' "$_tag" "$*" >&2; }
  _deps="$_root/install/deps.sh"
  [ -f "$_deps" ] || return 0

  if sh "$_deps" >/dev/null 2>&1; then
    _say "preliminary OS packages look present"
    return 0
  fi

  _say "preliminary OS packages missing"
  # Termux pkg installs never use sudo; --yes is enough for unattended phones.
  if familia_is_termux && { [ "${INSTALL_ACK:-}" = yes ] || [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ]; }; then
    _say "Termux: installing missing packages via pkg (no root)"
  elif [ "${AUTO_DEPS:-0}" != 1 ]; then
    sh "$_deps" || true
    if command -v python3 >/dev/null 2>&1 && ! python3 -c 'import yaml' >/dev/null 2>&1; then
      _say "trying PyYAML without root: python3 -m pip install --user pyyaml"
      python3 -m pip install --user --quiet pyyaml >/dev/null 2>&1 \
        || python3 -m pip install --user --break-system-packages --quiet pyyaml >/dev/null 2>&1 || true
    fi
    if sh "$_deps" >/dev/null 2>&1; then
      _say "preliminary packages satisfied without root"
      return 0
    fi
    _say "install the packages with the command above, or re-run with --auto-deps (or AUTO_DEPS=1) to install them (needs root on desktop Linux/macOS)"
    return 1
  else
    _say "WARNING: the next step installs OS packages AS ROOT (sudo / package manager)."
  fi

  if familia_is_termux && { [ "${INSTALL_ACK:-}" = yes ] || [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ]; }; then
    sh "$_deps" --install --yes || return 1
  elif [ "${INSTALL_ACK:-}" = yes ] || [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ]; then
    sh "$_deps" --install --yes || return 1
  else
    sh "$_deps" --install || return 1
  fi
  return 0
}