#!/bin/sh
# Launch a graph node's llama-server: sh scripts/serve.sh <node> [extra llama-server args]
# The arguments come from `validate_graph.py --args <node>`, which includes every REQUIRED and
# RECOMMENDED model parameter (#51, docs/model-params.md) and exits 1 when one cannot be met;
# serve.sh then refuses to start. An embedding node must carry --embeddings and --pooling.
# The licenses of the graph selection must be accepted first (scripts/licenses.py gate).
# Auth: --api-key-file (0600 or 0400, not group/world readable) is required on every bind, loopback included
# (DESIGN.md Security; scripts/bind_auth_guard.py refuses a launch without it).
# Memory cap (docs/ram-safety.md): FAMILIA_MEMCAP=1 wraps the server in a
# `systemd-run --user --scope` with a headroom MemoryMax (swap allowed) and sets oom_score_adj 800,
# so on memory pressure the model dies, not the desktop. Default: on only when the tag protect-desktop is set (FAMILIA_TAGS or untracked local.tags), off otherwise.
# Override the limits with FAMILIA_MEMHIGH / FAMILIA_MEMMAX (systemd sizes, e.g. 2200M).
# Without the memory cap, a launch with GPU layers (-ngl > 0) that fails with a Vulkan error
# (in its --log-file) is retried once on the CPU (-ngl 0) with Vulkan hidden
# (GGML_VK_VISIBLE_DEVICES=, LESSONS-LEARNED L-vkshm). Any other failure is returned as is.
set -eu
# Forward stop to the server child from the start, including during model load.
# Without this, SIGTERM kills this shell and leaves llama-server holding the port.
_srv_pid=
_forward_stop() {
  _sig=$1
  _rc=$2
  if [ -n "${_srv_pid:-}" ]; then
    kill -s "$_sig" "$_srv_pid" 2>/dev/null || true
    wait "$_srv_pid" 2>/dev/null || true
  fi
  exit "$_rc"
}
trap '_forward_stop TERM 143' TERM
trap '_forward_stop INT 130' INT
trap '_forward_stop HUP 129' HUP
case "${1:-}" in
  ""|-h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; [ -n "${1:-}" ] && exit 0; exit 2 ;;
esac
node="$1"; shift
here="$(cd "$(dirname "$0")/.." && pwd)"
MK_TAG=familia-serve; . "$here/lib/msg.mk"   # say
graph="${FAMILIA_GRAPH:-$here/graph.yaml}"   # start_graph.py --graph passes its file here
if [ -n "${FAMILIA_HOST:-}" ]; then
  # The host name comes from graph selection, not arbitrary shell text.
  case "$FAMILIA_HOST" in *[!A-Za-z0-9._-]*)
    say "invalid FAMILIA_HOST=$FAMILIA_HOST"
    exit 2
    ;;
  esac
  if ! args="$(python3 "$here/scripts/validate_graph.py" --graph "$graph" --host "$FAMILIA_HOST" --args "$node")"; then
    say "validate_graph.py --args $node failed for host $FAMILIA_HOST (see above); not starting"
    exit 1
  fi
else
  if ! args="$(python3 "$here/scripts/validate_graph.py" --graph "$graph" --args "$node")"; then
    say "validate_graph.py --args $node failed (see above); not starting"
    exit 1
  fi
fi
# `validate_graph.py --args` prints a POSIX-shell-quoted argv (shlex.join), so paths with
# spaces, tabs, globs or non-ASCII survive; it refuses newline/NUL. Never expand $args
# unquoted: always `eval "set -- $args ..."` and use "$@" (routing-paths).
q() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }
extra=""
for _a in "$@"; do extra="$extra $(q "$_a")"; done
# Licenses first (docs/licenses.md): the graph selection's licenses must be accepted before any
# model starts. scripts/licenses.py gate asks on a terminal; FAMILIA_ACCEPT_LICENSES=yes accepts.
if [ ! -f "$here/scripts/licenses.py" ]; then
  say "scripts/licenses.py not found; licenses must be accepted before a model starts; not starting"
  exit 1
fi
if ! python3 "$here/scripts/licenses.py" gate --graph "$graph"; then
  say "licenses not accepted (scripts/licenses.py review, or FAMILIA_ACCEPT_LICENSES=yes); not starting $node"
  exit 1
fi
# Pinned parts first, all together (REQUIREMENTS.md R-sync; scripts/sync_pins.py).
if [ -f "$here/scripts/sync_pins.py" ]; then
  python3 "$here/scripts/sync_pins.py" --auto || { rc=$?; echo "familia-serve: the pinned parts could not be synced (see above); stopped" >&2; exit $rc; }
  FAMILIA_SYNC_DONE="$here"; export FAMILIA_SYNC_DONE
fi
if [ -z "${FAMILIA_MEMCAP:-}" ]; then
  # Memory cap by capability tag, never by host name: tag protect-desktop in FAMILIA_TAGS
  # (comma or space separated) or in the untracked $FAMILIA_TAGS_FILE (default $here/local.tags).
  FAMILIA_MEMCAP=0
  _tf="${FAMILIA_TAGS_FILE:-$here/local.tags}"
  _tags="${FAMILIA_TAGS:-}"
  [ -f "$_tf" ] && _tags="$_tags $(cat "$_tf" 2>/dev/null || true)"
  case " $(printf %s "$_tags" | tr ',\n' '  ') " in *" protect-desktop "*) FAMILIA_MEMCAP=1 ;; esac
fi
# The model file must exist: never start a node without its model.
model=""
eval "set -- $args"
while [ $# -gt 0 ]; do
  if [ "$1" = -m ] && [ $# -ge 2 ]; then model="$2"; break; fi
  shift
done
if [ -n "$model" ] && [ ! -f "$model" ]; then
  say "model file $model of node $node not found; not starting"
  exit 1
fi
# The runtime binary must exist too: a pinned runtime that was never fetched used to end
# in a bare "not found" and rc 127 (#84). When the missing path is a linux x64 CPU
# llama-server pack, try a same-version native CPU build, then the b12977 CPU prebuilt.
eval "set -- $args"; bin="$1"
case "$bin" in */*)
  if [ ! -x "$bin" ]; then
    _fb=""
    case "$bin" in
      */llama-b[0-9]*-linux-x64-cpu/llama-server|*/llama-b[0-9]*-linux-x64-cpu/llama-server.exe)
        _pack="${bin%/*}"
        _dir="${_pack##*/}"
        _tag="${_dir#llama-}"
        _tag="${_tag%-linux-x64-cpu}"
        for _cand in \
          "$HOME/code-bootstraps-llama.cpp/build-linux-x86_64-cpu-${_tag}/bin/llama-server" \
          "$here/code-bootstraps-llama.cpp/build-linux-x86_64-cpu-${_tag}/bin/llama-server" \
          "$here/code-bootstraps-llama.cpp/bin/llama-b12977-linux-x64-cpu/llama-server"
        do
          if [ -x "$_cand" ]; then _fb="$_cand"; break; fi
        done
        unset _pack _dir _tag _cand
        ;;
    esac
    if [ -n "$_fb" ]; then
      say "runtime $bin of node $node is missing or not executable; using $_fb"
      eval "set -- $args"
      shift
      args="$(q "$_fb")"
      for _a in "$@"; do args="$args $(q "$_a")"; done
      bin="$_fb"
      unset _fb _a
    else
      unset _fb
      say "runtime $bin of node $node is missing or not executable; fetch the pinned runtime (sh scripts/configure.sh, or scripts/sync_pins.py) and check runtimes.*.bin in graph.yaml; not starting"
      exit 1
    fi
  fi ;;
esac
# Pack atomicity: refuse bin/lib soname skew (docs/platform/gpu-path-layout.md).
# FAMILIA_REFUSE_SONAME_SKEW default on (unset/1/true/yes); 0/false/off disables.
if [ -f "$here/scripts/refuse_soname_skew.py" ]; then
  case "$bin" in */*)
    _skew_json="$(python3 "$here/scripts/refuse_soname_skew.py" --bin "$bin" 2>/dev/null)" || _skew_rc=$?
    _skew_rc="${_skew_rc:-0}"
    if [ "$_skew_rc" -ne 0 ]; then
      say "refuse_soname_skew: runtime $bin bin/lib pack mismatch (FAMILIA_REFUSE_SONAME_SKEW); not starting $node"
      printf '%s
' "$_skew_json" >&2
      exit 1
    fi
    unset _skew_json _skew_rc ;;
  esac
fi
# Launch guard: refuse params bench_guard flags (removed flags, ctx > train, encoder ubatch,
# quantized V without FA, GPU layers on a legacy GPU). FAMILIA_GUARD=0 skips it.
if [ "${FAMILIA_GUARD:-1}" != 0 ] && [ ! -f "$here/scripts/bench_guard.py" ]; then
  say "warning: scripts/bench_guard.py missing; launch guard skipped"
elif [ "${FAMILIA_GUARD:-1}" != 0 ]; then
  # shellcheck disable=SC2086
  eval "set -- $args $extra"; shift
  if ! python3 "$here/scripts/bench_guard.py" check -- "$@"; then
    gr=$?
    say "launch guard refused node $node (see familia-guard lines above); fix the params in graph.yaml; not starting"
    exit "$gr"
  fi
fi
# Embedders need --embeddings and --pooling (REQUIRED, #51). grep -e: the pattern starts with "-".
if printf '%s\n' "$args" | grep -q -E -e '(^|[[:space:]])--embeddings?([[:space:]]|$)'; then
  if ! printf '%s\n' "$args" | grep -q -E -e '(^|[[:space:]])--pooling[[:space:]]'; then
    say "node $node serves embeddings without --pooling (REQUIRED by the model card); not starting"
    exit 1
  fi
fi
# llama-server also reads LLAMA_API_KEY and LLAMA_ARG_* even when the flags are
# not on argv; drop them so a leaked env cannot add a key or override bind/port.
unset LLAMA_API_KEY LLAMA_ARG_API_KEY_FILE LLAMA_ARG_HOST LLAMA_ARG_PORT || true
for _v in $(env | sed -n 's/^\(LLAMA_ARG_[A-Za-z0-9_]*\)=.*/\1/p'); do
  unset "$_v"
done
unset _v
# Auth guard (DESIGN.md Security, CFG-CRED-009): llama-server is not a localhost-without-key
# exception. The final argv must include a --api-key-file (0600 or 0400, not group/world readable).
# $1 is a shell-quoted argv without extras. $extra is appended after --extra-start
# for the check only, so --extra-start never reaches the server. The caller then
# evals "set -- <argv> $extra" itself: "set --" inside a function does not change
# the script's positional parameters.
apply_repack_policy() {
  # Disable weight repacking on RAM-constrained hosts (<32 GiB) unless REPACK=on.
  _rp="${REPACK:-auto}"
  if [ "$_rp" = "auto" ]; then
    _mem_mb=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo 2>/dev/null || sysctl -n hw.physmem 2>/dev/null | awk '{print int($1/1048576)}' || echo 0)
    [ "${_mem_mb:-0}" -gt 0 ] && [ "$_mem_mb" -lt 32768 ] && _rp="off" || _rp="on"
  fi
  if [ "$_rp" = "off" ]; then
    case " $args " in *" --no-repack "*|*" -nr "*) ;; *) args="$args --no-repack" ;; esac
  fi
}

auth_guard() {
  if [ ! -f "$here/scripts/bind_auth_guard.py" ]; then
    say "scripts/bind_auth_guard.py not found; API key guard is required; not starting $node"
    exit 1
  fi
  if ! eval "python3 \"$here/scripts/bind_auth_guard.py\" --ensure -- $1 --extra-start $extra"; then
    say "auth guard refused node $node (API key required on every bind, loopback included); not starting"
    exit 2
  fi
}
# Termux's generic Vulkan loader sees llvmpipe, not the Android GPU. Use the
# system loader for GPU launches without replacing the installed package.
if [ -n "${TERMUX_VERSION:-}" ] && [ "${FAMILIA_ANDROID_VULKAN:-1}" != 0 ]; then
  _ngl=0; _prev_arg=""
  eval "set -- $args $extra"
  for _arg in "$@"; do
    if [ "$_prev_arg" = -ngl ] || [ "$_prev_arg" = --n-gpu-layers ]; then _ngl="$_arg"; fi
    _prev_arg="$_arg"
  done
  case "$_ngl" in ''|*[!0-9]*) _ngl=0 ;; esac
  _vk_lib=/system/lib64/libvulkan.so
  if [ "$_ngl" -gt 0 ] && [ -f "$_vk_lib" ]; then
    _vk_dir="${XDG_CACHE_HOME:-$HOME/.cache}/familia/vulkan"
    if mkdir -p "$_vk_dir"; then
      for _vk_name in libvulkan.so libvulkan.so.1; do
        if [ ! -e "$_vk_dir/$_vk_name" ] && [ ! -L "$_vk_dir/$_vk_name" ]; then
          ln -s "$_vk_lib" "$_vk_dir/$_vk_name" || true
        fi
      done
      if [ "$(readlink "$_vk_dir/libvulkan.so")" = "$_vk_lib" ] &&
         [ "$(readlink "$_vk_dir/libvulkan.so.1")" = "$_vk_lib" ]; then
        LD_LIBRARY_PATH="$_vk_dir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
        export LD_LIBRARY_PATH
      else
        say "warning: Vulkan loader paths are not the Android system loader; preserving them"
      fi
    fi
  fi
  unset _ngl _prev_arg _arg _vk_lib _vk_dir _vk_name
fi
# Vulkan builds allocate ~1.83 GB of host buffers in shmem even with -ngl 0, counted
# against the memcap scope (LESSONS-LEARNED L-vkshm). With no GPU layers, hide Vulkan unless set.
case " $args " in *" -ngl 0 "*)
  [ -n "${GGML_VK_VISIBLE_DEVICES+set}" ] || export GGML_VK_VISIBLE_DEVICES= ;;
esac
# shellcheck disable=SC2086
if [ "$FAMILIA_MEMCAP" = 1 ] && command -v systemd-run >/dev/null 2>&1; then
  # Hard cap = admission reservation, swap allowed;
  # no fixed 2600M / MemorySwapMax=0 any more (premature kills, P0 #95).
  # Cap = this launch's own admission reservation (estimated peak), never global headroom:
  # independent headroom caps overcommit (27 GiB of caps on a 23 GiB box, #95).
  # mmap+swap_budget: admit KV+cache+working-set, not full GGUF (docs/vvram-ssd/LAYER.md).
  if [ -z "${FAMILIA_MEMMAX:-}" ]; then
    FAMILIA_MEMMAX="$(python3 -c 'import sys; sys.path.insert(0, sys.argv[1]+"/scripts"); import validate_graph as vg; g=vg.load(sys.argv[3]); print("%dM" % vg.admit_peak_mib(g, sys.argv[2]))' "$here" "$node" "$graph" 2>/dev/null || python3 -c 'import os, sys; print("%dM" % (os.path.getsize(sys.argv[1]) / 2**20 * 1.15 + 768))' "$model" 2>/dev/null || echo 4096M)"
  fi
  # Fleet-wide admission: reserve the cap before launch so concurrent launches compose (#95).
  # The reservation is keyed to this shell's pid, which exec keeps for the server.
  if ! python3 "$here/scripts/launch_status.py" admit --mib "${FAMILIA_MEMMAX%M}" --pid $$ --tag "$node"; then
    python3 "$here/scripts/launch_status.py" emit LF_OOM_CAP --engine serve --model "$model" --evidence "admission refused for node $node"
    exit 69
  fi
  apply_repack_policy
  auth_guard "$args"
  eval "set -- $args $extra"
  exec systemd-run --user --scope --quiet --unit="familia-$node-$$" \
    ${FAMILIA_MEMHIGH:+-p MemoryHigh="$FAMILIA_MEMHIGH"} -p MemoryMax="$FAMILIA_MEMMAX" \
    -- sh -c 'echo ${FAMILIA_OOM_ADJ:-800} > /proc/self/oom_score_adj; exec "$@"' sh "$@"
fi
apply_repack_policy
ngl=""; safe_args=""; _prev=""
eval "set -- $args"
for _a in "$@"; do   # -ngl value, and a quoted copy with -ngl 0 for the CPU retry
  if [ "$_prev" = -ngl ]; then ngl="$_a"; _a=0; fi
  safe_args="$safe_args $(q "$_a")"; _prev="$_a"
done
logdir="${FAMILIA_LOG_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/familia/logs}"
mkdir -p "$logdir"
log="$logdir/serve-$node.log"
: > "$log"
case "$log" in /*) say "logs: $log" ;; *) say "logs: $PWD/$log" ;; esac
rc=0
# shellcheck disable=SC2086
auth_guard "$args --log-file $(q "$log")"
eval "set -- $args --log-file $(q "$log") $extra"
"$@" &
_srv_pid=$!
wait "$_srv_pid" || rc=$?
_srv_pid=
[ "$rc" -eq 0 ] && exit 0
# Retry on the CPU only for a Vulkan failure of a GPU launch that was not stopped by a signal.
if [ "${ngl:-0}" -gt 0 ] && [ "$rc" -lt 128 ] && \
   grep -q -i -E -e 'ggml_vulkan: *(error|fail)|vk::[A-Za-z]*error|VK_ERROR_|failed to (initiali[sz]e|create).*vulkan|vulkan.*unsupported device' "$log"; then
  say "Vulkan launch failed (exit $rc, $log); retrying on the CPU with -ngl 0 and Vulkan hidden"
  export GGML_VK_VISIBLE_DEVICES=
  case "$log" in /*) say "logs: $log.cpu" ;; *) say "logs: $PWD/$log.cpu" ;; esac
  # shellcheck disable=SC2086
  auth_guard "$safe_args --log-file $(q "$log.cpu")"
  eval "set -- $safe_args --log-file $(q "$log.cpu") $extra"
  rc=0
  "$@" &
  _srv_pid=$!
  wait "$_srv_pid" || rc=$?
  _srv_pid=
  exit "$rc"
fi
exit "$rc"
