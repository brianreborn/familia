#!/bin/sh
# Shared zero-touch install hooks (sourced by install/*.sh; not executed directly).
# familia_auto_export_yes: non-interactive license + one-shot tier when INSTALL_ACK / --yes.
familia_auto_export_yes() {
  case "${INSTALL_ACK:-}:${FAMILIA_ACCEPT_LICENSES:-}" in
    yes:*|*:yes|yes:yes) ;;
    *) return 0 ;;
  esac
  FAMILIA_ONESHOT_YES=${FAMILIA_ONESHOT_YES:-1}
  export FAMILIA_ONESHOT_YES
}

# familia_host_named HOST [REPO]: hostname, FAMILIA_HOST, FORCE_HOST, or hostname_pin resolve.
familia_host_named() {
  _want=$1
  _repo=${2:-}
  [ -n "$_want" ] || return 1
  case "${FAMILIA_HOST:-}" in
    "$_want") return 0 ;;
  esac
  _hn=$(hostname 2>/dev/null || true)
  _hn=${_hn%%.*}
  [ "$_hn" = "$_want" ] && return 0
  if [ -n "$_repo" ] && [ -f "$_repo/scripts/hostname_pin.py" ]; then
  _pin=$(python3 "$_repo/scripts/hostname_pin.py" resolve 2>/dev/null || true)
    [ "$_pin" = "$_want" ] && return 0
  fi
  return 1
}

familia_miryam_vulkan() {
  familia_host_named miryam "${1:-}"
}

# familia_write_hostname_pin REPO NAME
familia_write_hostname_pin() {
  _repo=$1
  _name=$2
  [ -n "$_name" ] || return 0
  [ -f "$_repo/scripts/hostname_pin.py" ] || return 0
  python3 "$_repo/scripts/hostname_pin.py" set "$_name" || return 1
}

# familia_generate_host_graph REPO HOST [say_fn] [graph_file]
familia_generate_host_graph() {
  _repo=$1
  _host=$2
  _say=${3:-echo}
  _gfile=${4:-}
  [ -n "$_host" ] || return 0
  [ -f "$_repo/scripts/generate_graph.py" ] || return 0
  # The installed ETC graph is a snapshot taken at first install. Hosts declared
  # in the current checkout keep using its graph; use the snapshot only for a
  # locally measured host that the checkout does not declare.
  if [ -n "$_gfile" ] && [ -f "$_gfile" ] && [ -f "$_repo/graph.yaml" ]; then
    if python3 - "$_repo/graph.yaml" "$_host" <<'PY'
import sys, yaml
with open(sys.argv[1], encoding="utf-8") as f:
    hosts = (yaml.safe_load(f) or {}).get("hosts") or {}
sys.exit(0 if sys.argv[2] in hosts else 1)
PY
    then
      _gfile=""
    fi
  fi
  if [ -n "$_gfile" ] && [ -f "$_gfile" ]; then
    if python3 "$_repo/scripts/generate_graph.py" --graph "$_gfile" "$_host"; then
      $_say "private graph: generated/graph-$_host.yaml"
      return 0
    fi
  elif [ -f "$_repo/graph.yaml" ]; then
    if python3 "$_repo/scripts/generate_graph.py" "$_host"; then
      $_say "private graph: generated/graph-$_host.yaml"
      return 0
    fi
  else
    return 0
  fi
  $_say "warning: generate_graph $_host skipped (host not in graph.yaml or deps missing)"
  return 1
}

# Explicit host requests are contracts: fail if their private graph cannot be generated.
# Implicit device names remain advisory so generic installs still work off-graph.
familia_generate_host_graph_checked() {
  _repo=$1
  _host=$2
  _say=${3:-echo}
  _checked_gfile=${4:-}
  if familia_generate_host_graph "$_repo" "$_host" "$_say" "$_checked_gfile"; then
    return 0
  fi
  if [ -n "${FAMILIA_HOST:-}" ]; then
    $_say "error: could not generate requested graph for ${FAMILIA_HOST}"
    return 1
  fi
  $_say "warning: could not generate a private graph for detected host $_host"
  return 0
}

# familia_termux_path_profile: persist ~/.local/bin ahead of pkg bins in new shells.
familia_termux_path_profile() {
  _pfx=${PREFIX:-/data/data/com.termux/files/usr}
  _prof="$_pfx/etc/profile.d/familia.sh"
  mkdir -p "$(dirname "$_prof")" 2>/dev/null || return 0
  cat > "$_prof" <<'EOF'
# familia: native GPU llama-server wrapper (install/lib/auto-install.sh)
case ":${PATH:-}:" in
  *":$HOME/.local/bin:"*) ;;
  *) PATH="$HOME/.local/bin${PATH:+:$PATH}" ;;
esac
export PATH
EOF
}

# familia_termux_llama_wrapper BDIR GPU_BACKEND VKDIR_HOMEDIR [PREFIX]
# VKDIR_HOMEDIR is the path written into the wrapper (e.g. $HOME/familia/vulkan).
familia_termux_llama_wrapper() {
  _bdir=$1
  _gpu=$2
  _vkhome=$3
  _pfx=${4:-${PREFIX:-/data/data/com.termux/files/usr}}
  [ -x "$_bdir/bin/llama-server" ] || return 1
  [ -e "$_bdir/bin/libggml-$_gpu.so" ] || return 1
  mkdir -p "$_pfx/bin" "$HOME/.local/bin"
  if [ -e "$_pfx/bin/llama-server" ] && [ ! -L "$_pfx/bin/llama-server" ]; then
    cp -n "$_pfx/bin/llama-server" "$_pfx/bin/llama-server.pkg" 2>/dev/null || true
  fi
  cat > "$HOME/.local/bin/llama-server" <<EOF
#!/data/data/com.termux/files/usr/bin/sh
# familia: native GPU llama-server, with the Android Vulkan loader in front.
VK="$_vkhome"
export LD_LIBRARY_PATH="\$VK:$_bdir/bin\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
exec "$_bdir/bin/llama-server" "\$@"
EOF
  chmod 755 "$HOME/.local/bin/llama-server"
  cp "$HOME/.local/bin/llama-server" "$_pfx/bin/llama-server"
  PATH="$HOME/.local/bin:$_pfx/bin:$PATH"
  export PATH
}

# familia_freebsd_llama_server_path LLAMA_SRC — print bin/llama-server after build-linux.sh defaults.
familia_freebsd_llama_server_path() {
  _src=$1
  [ -f "$_src/config/llama-pin.env" ] || return 1
  # shellcheck disable=SC1091
  . "$_src/config/llama-pin.env"
  # shellcheck disable=SC1091
  . "$_src/scripts/lib/backend.sh"
  backend_detect || return 1
  _arch=$(uname -m)
  _bd=${BUILD_DIR:-build-freebsd-"$_arch"-$BACKEND-$LLAMA_TAG}
  case "$_bd" in
    /*) printf '%s\n' "$_bd/bin/llama-server" ;;
    *) printf '%s\n' "$_src/$_bd/bin/llama-server" ;;
  esac
}
