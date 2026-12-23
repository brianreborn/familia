#!/bin/sh
# Resolve nvsoctl: boot install (/usr/local/sbin) or in-tree build.
# shellcheck source=/dev/null
NVSO=${NVSO:-$(CDPATH= cd -- "$(dirname -- "$0")/../nvso" && pwd)}

nvsoctl_bin() {
  if [ -n "${NVSOCTL:-}" ] && [ -x "$NVSOCTL" ]; then
    printf '%s\n' "$NVSOCTL"
    return 0
  fi
  if [ -x /usr/local/sbin/nvsoctl ]; then
    printf '%s\n' /usr/local/sbin/nvsoctl
    return 0
  fi
  if [ -x "$NVSO/tools/nvsoctl" ]; then
    printf '%s\n' "$NVSO/tools/nvsoctl"
    return 0
  fi
  return 1
}

ensure_nvsoctl() {
  _b=$(nvsoctl_bin 2>/dev/null) && { printf '%s\n' "$_b"; return 0; }
  (cd "$NVSO" && ${MAKE:-make} tools) || return 1
  [ -x "$NVSO/tools/nvsoctl" ] || return 1
  printf '%s\n' "$NVSO/tools/nvsoctl"
}