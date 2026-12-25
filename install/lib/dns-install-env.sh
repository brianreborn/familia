# dns-install-env.sh — overlay, python, and hub lookup for root DNS installers.
# Sourced by dns-client-unbound.sh and dns-hub-root.sh. POSIX sh.

familia_dns_user_home() {
  _u=${1:-}
  [ -n "$_u" ] || return 1
  if command -v pw >/dev/null 2>&1; then
    _h=$(pw usershow -n "$_u" 2>/dev/null | cut -d: -f9)
    if [ -n "$_h" ] && [ -d "$_h" ]; then
      echo "$_h"
      return 0
    fi
  fi
  if command -v getent >/dev/null 2>&1; then
    _h=$(getent passwd "$_u" 2>/dev/null | cut -d: -f6)
    if [ -n "$_h" ] && [ -d "$_h" ]; then
      echo "$_h"
      return 0
    fi
  fi
  _h=$(eval "echo ~$_u" 2>/dev/null || true)
  case "$_h" in
    ""|"~$_u") ;;
    *)
      if [ -d "$_h" ]; then
        echo "$_h"
        return 0
      fi
      ;;
  esac
  for _h in "/home/$_u" "/usr/home/$_u"; do
    if [ -d "$_h" ]; then
      echo "$_h"
      return 0
    fi
  done
  return 1
}

familia_dns_overlay_path() {
  if [ -n "${FAMILIA_HOSTS_OVERLAY:-}" ] && [ -r "$FAMILIA_HOSTS_OVERLAY" ]; then
    echo "$FAMILIA_HOSTS_OVERLAY"
    return 0
  fi
  if [ -n "${SUDO_USER:-}" ]; then
    _home=$(familia_dns_user_home "$SUDO_USER" || true)
    if [ -n "$_home" ] && [ -r "$_home/.config/familia/hosts.local.yaml" ]; then
      echo "$_home/.config/familia/hosts.local.yaml"
      return 0
    fi
  fi
  if [ -n "${HOME:-}" ] && [ -r "${HOME}/.config/familia/hosts.local.yaml" ]; then
    echo "${HOME}/.config/familia/hosts.local.yaml"
    return 0
  fi
  return 1
}

familia_dns_export_overlay() {
  _ov=$(familia_dns_overlay_path || true)
  if [ -n "$_ov" ]; then
    FAMILIA_HOSTS_OVERLAY=$_ov
    export FAMILIA_HOSTS_OVERLAY
    OVERLAY=$_ov
  else
    unset FAMILIA_HOSTS_OVERLAY || true
    OVERLAY=
  fi
}

familia_dns_python_ok() {
  _py=$1
  [ -n "$_py" ] || return 1
  if [ -x "$_py" ] || command -v "$_py" >/dev/null 2>&1; then
    "$_py" -c 'import sys' >/dev/null 2>&1
  else
    return 1
  fi
}

familia_dns_pick_python() {
  if [ -n "${PYTHON:-}" ] && familia_dns_python_ok "$PYTHON"; then
    return 0
  fi
  PYTHON=
  _fallback=
  for _c in /usr/local/bin/python3 python3.12 python3.11 python3; do
    familia_dns_python_ok "$_c" || continue
    if "$_c" -c 'import yaml' >/dev/null 2>&1; then
      PYTHON=$_c
      return 0
    fi
    [ -n "$_fallback" ] || _fallback=$_c
  done
  PYTHON=$_fallback
  [ -n "$PYTHON" ]
}

familia_dns_hub_from_advisory() {
  _f=$1
  [ -f "$_f" ] || return 1
  _line=$(grep 'authoritative_addr:' "$_f" | grep -v '^[[:space:]]*#' | sed -n '1p')
  [ -n "$_line" ] || return 1
  printf '%s\n' "$_line" | sed -e 's/.*authoritative_addr:[[:space:]]*//' -e 's/[[:space:]#].*//' -e 's/"//g'
}

familia_dns_json_field() {
  _json=$1
  _field=$2
  printf '%s\n' "$_json" | "$PYTHON" -c 'import json,sys; d=json.load(sys.stdin); v=d.get(sys.argv[1]); print("" if v is None else v)' "$_field"
}

familia_dns_lookup_hub() {
  _checkout=$1
  _graph=$2
  if [ -n "${HUB_IP:-}" ]; then
    return 0
  fi
  _err=$(mktemp "${TMPDIR:-/tmp}/familia-dns-hub.XXXXXX")
  _json=$("$PYTHON" "$_checkout/scripts/emit_dns_zone.py" --graph "$_graph" status --json 2>"$_err" || true)
  if [ -n "$_json" ]; then
    HUB_IP=$(familia_dns_json_field "$_json" hub_addr 2>/dev/null || true)
    ZONE=$(familia_dns_json_field "$_json" zone 2>/dev/null || true)
  fi
  if [ -z "${HUB_IP:-}" ]; then
    if [ -s "$_err" ]; then
      echo "emit_dns_zone.py status failed:" >&2
      sed 's/^/  /' "$_err" >&2
    fi
    HUB_IP=$(familia_dns_hub_from_advisory "$_checkout/config/dns/advisory-hosts.yaml" || true)
  fi
  rm -f "$_err"
  [ -n "${ZONE:-}" ] || ZONE=familia
}
