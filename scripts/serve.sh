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
# A process-group stop (start_graph.py killpg) has already signalled the server
# too: llama-server treats a second SIGTERM/SIGINT as "terminate immediately"
# and aborts. So give it FAMILIA_STOP_GRACE seconds (default 3) to exit on its
# own and forward only when it is still running (a stop sent to this shell alone).
_srv_pid=
_forward_stop() {
  _sig=$1
  _rc=$2
  if [ -n "${_srv_pid:-}" ]; then
    _grace=${FAMILIA_STOP_GRACE:-3}
    case "$_grace" in ''|*[!0-9]*) _grace=3 ;; esac
    while [ "$_grace" -gt 0 ] && kill -0 "$_srv_pid" 2>/dev/null; do
      sleep 1
      _grace=$((_grace - 1))
    done
    if kill -0 "$_srv_pid" 2>/dev/null; then
      kill -s "$_sig" "$_srv_pid" 2>/dev/null || true
    fi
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
if [ "$node" = coder ] && [ -z "${FAMILIA_GRAPH:-}" ] && [ "${FAMILIA_HOST:-angel}" = angel ] && [ "$(uname -s 2>/dev/null)" = FreeBSD ]; then
  node=freebsd-coder
fi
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
# Keep the graph's shell-quoted representation as data; serve_argv.py parses it
# without invoking a shell and preserves caller-provided extra arguments.
extra="$(python3 -c 'import json,sys; print(json.dumps(sys.argv[1:]))' "$@")"
bin=""
_no_repack=0
argv_tool() {
  python3 "$here/scripts/serve_argv.py" "$args" "$extra" "$bin" "$_no_repack" "$@"
}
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
model="$(argv_tool model)"
if [ -n "$model" ] && [ ! -f "$model" ]; then
  say "model file $model of node $node not found; not starting"
  exit 1
fi
# The runtime binary must exist too: a pinned runtime that was never fetched used to end
# in a bare "not found" and rc 127 (#84). When the missing path is a linux x64 CPU
# llama-server pack, try a same-version native CPU build, then the b12977 CPU prebuilt.
bin="$(argv_tool binary)"
case "$bin" in */*)
  if [ ! -x "$bin" ]; then
    _fb=""
    _mh=${FAMILIA_HOST:-$(hostname 2>/dev/null || true)}
    _mh=${_mh%%.*}
    if [ "$_mh" = miryam ] && [ "${FAMILIA_MIRYAM_GPU:-1}" != 0 ]; then
      for _cand in \
        "$here/../code-bootstraps-llama.cpp"/build-linux-x86_64-vulkan-*/bin/llama-server \
        "$HOME/code-bootstraps-llama.cpp"/build-linux-x86_64-vulkan-*/bin/llama-server
      do
        if [ -x "$_cand" ]; then _fb="$_cand"; fi
      done
      unset _cand
    fi
    unset _mh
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
      bin="$_fb"
      unset _fb
    else
      unset _fb
      say "runtime $bin of node $node is missing or not executable; fetch the pinned runtime (sh scripts/configure.sh, or scripts/sync_pins.py) and check runtimes.*.bin in graph.yaml; not starting"
      exit 1
    fi
  fi ;;
esac
# miryam uses its Intel iGPU through Vulkan. A stale CPU runtime or -ngl 0 is
# rewritten to the native Vulkan build and GPU layers unless FAMILIA_MIRYAM_GPU=0.
_miryam_host=${FAMILIA_HOST:-}
if [ -z "$_miryam_host" ]; then
  _miryam_host=$(hostname 2>/dev/null || true)
  _miryam_host=${_miryam_host%%.*}
fi
if [ "$_miryam_host" = miryam ] && [ "${FAMILIA_MIRYAM_GPU:-1}" != 0 ]; then
  case "$bin" in
    *vulkan*) ;;
    *)
      _vk_bin=""
      for _cand in \
        "$here/../code-bootstraps-llama.cpp"/build-linux-x86_64-vulkan-*/bin/llama-server \
        "$HOME/code-bootstraps-llama.cpp"/build-linux-x86_64-vulkan-*/bin/llama-server
      do
        if [ -x "$_cand" ]; then _vk_bin=$_cand; fi
      done
      if [ -n "$_vk_bin" ]; then
        say "miryam: using native Vulkan runtime $_vk_bin"
        bin=$_vk_bin
      else
        say "miryam: no native Vulkan llama-server; build one with GPU=vulkan sh code-bootstraps-llama.cpp/scripts/build-linux.sh"
      fi
      unset _vk_bin _cand
      ;;
  esac
  _ngl_m="$(argv_tool ngl)"
  case "${_ngl_m:-0}" in
    ''|0)
      args="$(python3 -c 'import shlex,sys
a=shlex.split(sys.argv[1])
flags=("-ngl","--n-gpu-layers","--gpu-layers")
hit=False
for i,v in enumerate(a[:-1]):
    if v in flags:
        a[i+1]="99"; hit=True
if not hit:
    a[1:1]=["-ngl","99"]
print(shlex.join(a))' "$args")"
      say "miryam: offloading GPU layers with -ngl 99 (Vulkan)"
      ;;
  esac
  unset _ngl_m
  if [ "${GGML_VK_VISIBLE_DEVICES+set}" = set ] && [ -z "${GGML_VK_VISIBLE_DEVICES}" ]; then
    unset GGML_VK_VISIBLE_DEVICES
  fi
fi
unset _miryam_host
# Angel hybrid + FreeBSD: libcuda via nv-sglrun (libc6-shim only inside the executor).
_nvso_hybrid=0
case "$(uname -s 2>/dev/null)" in
  FreeBSD) _nvso_hybrid=1 ;;
  Linux)
    if uname -a 2>/dev/null | grep -qi freebsd; then _nvso_hybrid=1; fi
    if [ -d /compat/linux/usr/lib ]; then _nvso_hybrid=1; fi
    ;;
esac
if [ "$_nvso_hybrid" = 1 ]; then
  # The installer nests the Familia checkout under <prefix>/src/familia;
  # nv-sglrun-env.sh needs the sibling runtime path from this checkout root.
  CBL=${CBL:-"$here/../code-bootstraps-llama.cpp"}
  export CBL
  _ngl_sm11="$(argv_tool ngl)"
  case "${_ngl_sm11:-0}" in ''|*[!0-9]*) _ngl_sm11=0 ;; esac
  _wrap_sm11=0
  if [ "$_ngl_sm11" -gt 0 ]; then _wrap_sm11=1; fi
  if [ "$_wrap_sm11" = 0 ] && [ -n "${SM11_LIBCUDA:-}${FAMILIA_BACKEND:-}" ]; then
    case "${FAMILIA_BACKEND:-}" in sm11|cuda-sm11*|auto) _wrap_sm11=1 ;; esac
  fi
  if [ "$_wrap_sm11" = 1 ]; then
    _sm11_env="$here/gpu-legacy/scripts/nv-sglrun-env.sh"
    if [ -f "$_sm11_env" ]; then
      # shellcheck source=/dev/null
      . "$_sm11_env"
      sm11_llama_env
    fi
    if [ -z "${NV_SGLRUN:-}${FAMILIA_LLAMA_WRAPPER:-}" ] && command -v nv-sglrun >/dev/null 2>&1; then
      export FAMILIA_LLAMA_WRAPPER=nv-sglrun
      say "hybrid SM11/CUDA: wrapping llama-server with nv-sglrun (SM11_GPU_OPS=${SM11_GPU_OPS:-unset})"
    elif [ -n "${NV_SGLRUN:-}" ]; then
      export FAMILIA_LLAMA_WRAPPER="${NV_SGLRUN}"
    fi
  fi
  unset _ngl_sm11 _wrap_sm11
fi
unset _nvso_hybrid
# Race TOCTOU: capture Platform fingerprint after bin check; re-assert immediately before
# exec/spawn (swap window between PolicyGate/first refuse and screen attach). Soft skip
# when scripts/refuse_soname_skew.py is not present yet.
_race_fp_capture=""
_race_fp_assert() {
  [ -n "${_race_fp_capture}" ] || return 0
  [ -f "$here/scripts/miryam_perf_seatbelts.py" ] || return 0
  case "$bin" in */*) ;; *) return 0 ;; esac
  _race_out="$(printf '%s\n' "$_race_fp_capture" | python3 "$here/scripts/miryam_perf_seatbelts.py" assert-stable --bin "$bin" --capture-json -)" || {
    say "soname_fingerprint_drift: runtime $bin changed between check and exec (Race TOCTOU); not starting $node"
    printf '%s\n' "${_race_out:-}" >&2
    exit 1
  }
  # CLI prints JSON and exits 1 on refuse; also refuse if ok:false slipped through.
  case "$_race_out" in *"\"ok\": false"*|*"\"ok\":false"*)
    say "soname_fingerprint_drift: runtime $bin refused late fingerprint check; not starting $node"
    printf '%s\n' "$_race_out" >&2
    exit 1
    ;;
  esac
  unset _race_out
}
if [ -f "$here/scripts/miryam_perf_seatbelts.py" ]; then
  case "$bin" in */*)
    _race_fp_capture="$(python3 "$here/scripts/miryam_perf_seatbelts.py" capture --bin "$bin" 2>/dev/null || true)"
    if ! python3 "$here/scripts/miryam_perf_seatbelts.py" check-skew --bin "$bin" >/dev/null; then
      say "check_soname_skew refused runtime $bin; not starting $node"
      exit 1
    fi
    ;;
  esac
fi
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
  if argv_tool bench "$here/scripts/bench_guard.py"; then
    :
  else
    gr=$?
    say "launch guard refused node $node (see familia-guard lines above); fix the params in graph.yaml; not starting"
    exit "$gr"
  fi
fi
# Embedders need --embeddings and --pooling (REQUIRED, #51). grep -e: the pattern starts with "-".
if [ "$(argv_tool embedding)" = 1 ]; then
  if [ "$(argv_tool pooling)" != 1 ]; then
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
# --ensure writes instances/<port>/api-keys, copying a legacy api.key or .secrets file
# the first time that port's file is missing (#419).
apply_repack_policy() {
  # Disable weight repacking on RAM-constrained hosts (<32 GiB) unless REPACK=on.
  _rp="${REPACK:-auto}"
  if [ "$_rp" = "auto" ]; then
    _mem_mb=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo 2>/dev/null || sysctl -n hw.physmem 2>/dev/null | awk '{print int($1/1048576)}' || echo 0)
    [ "${_mem_mb:-0}" -gt 0 ] && [ "$_mem_mb" -lt 32768 ] && _rp="off" || _rp="on"
  fi
  if [ "$_rp" = "off" ]; then
    _no_repack=1
  fi
}

auth_guard() {
  if [ ! -f "$here/scripts/bind_auth_guard.py" ]; then
    say "scripts/bind_auth_guard.py not found; API key guard is required; not starting $node"
    exit 1
  fi
  if ! argv_tool auth "$here/scripts/bind_auth_guard.py" "$1" "$2"; then
    say "auth guard refused node $node (API key required on every bind, loopback included); not starting"
    exit 2
  fi
}
# Termux's generic Vulkan loader sees llvmpipe, not the Android GPU. Use the
# system loader for GPU launches without replacing the installed package.
if [ -n "${TERMUX_VERSION:-}" ] && [ "${FAMILIA_ANDROID_VULKAN:-1}" != 0 ]; then
  _ngl="$(argv_tool ngl)"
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
  unset _ngl _vk_lib _vk_dir _vk_name
fi
# Termux b13574 runtimes discover backends from their own directory and need that
# directory plus the Android Vulkan shim on LD_LIBRARY_PATH. Note9's API 29
# runtime also needs the unwind shim, and only that runtime.
if [ -n "${TERMUX_VERSION:-}" ]; then
  _rt_bin=$bin
  case "$_rt_bin" in
    /*) ;;
    *) _rt_bin=$(command -v "$_rt_bin" 2>/dev/null || true) ;;
  esac
  _rt_dir=
  case "$_rt_bin" in
    */*) _rt_dir=${_rt_bin%/*} ;;
  esac
  if [ -n "$_rt_dir" ] && [ -d "$_rt_dir" ]; then
    LD_LIBRARY_PATH="$_rt_dir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export LD_LIBRARY_PATH
  fi
  if [ -d "$HOME/familia/vulkan" ]; then
    LD_LIBRARY_PATH="$HOME/familia/vulkan${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    export LD_LIBRARY_PATH
  fi
  case "$_rt_bin" in
    *llama-b13574*)
      if [ -n "$_rt_dir" ] && [ -d "$_rt_dir" ]; then
        cd "$_rt_dir" || { say "cannot enter runtime directory $_rt_dir; not starting $node"; exit 1; }
      fi
      ;;
  esac
  case "$_rt_bin" in
    *llama-b13574-api29*)
      _unwind="$HOME/familia/lib-compat/libfamilia_unwind.so"
      if [ -f "$_unwind" ]; then
        LD_PRELOAD="$_unwind${LD_PRELOAD:+:$LD_PRELOAD}"
        export LD_PRELOAD
      else
        say "Note9 unwind shim $_unwind is missing; not starting $node"
        exit 1
      fi
      ;;
  esac
  unset _rt_bin _rt_dir _unwind
fi
# Vulkan builds allocate ~1.83 GB of host buffers in shmem even with -ngl 0, counted
# against the memcap scope (LESSONS-LEARNED L-vkshm). With no GPU layers, hide Vulkan unless set.
ngl="$(argv_tool ngl)"
if [ "$ngl" -eq 0 ]; then
  [ -n "${GGML_VK_VISIBLE_DEVICES+set}" ] || export GGML_VK_VISIBLE_DEVICES=
fi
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
  _race_fp_assert
  apply_repack_policy
  auth_guard "" 0
  exec python3 "$here/scripts/serve_argv.py" "$args" "$extra" "$bin" "$_no_repack" \
    memcap "$FAMILIA_MEMMAX" "${FAMILIA_MEMHIGH:-}" "$node" "$$"
fi
apply_repack_policy
logdir="${FAMILIA_LOG_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/familia/logs}"
mkdir -p "$logdir"
log="$logdir/serve-$node.log"
: > "$log"
case "$log" in /*) say "logs: $log" ;; *) say "logs: $PWD/$log" ;; esac
rc=0
_race_fp_assert
auth_guard "$log" 0
python3 "$here/scripts/serve_argv.py" "$args" "$extra" "$bin" "$_no_repack" \
  run "$here/scripts/bind_auth_guard.py" "$log" 0 &
_srv_pid=$!
python3 "$here/scripts/start_augmentations.py" "$node" "$here" &
_aug_pid=$!
wait "$_srv_pid" || rc=$?
kill "$_aug_pid" 2>/dev/null || true
wait "$_aug_pid" 2>/dev/null || true
_srv_pid=
_aug_pid=
[ "$rc" -eq 0 ] && exit 0
# Retry on the CPU only for a Vulkan failure of a GPU launch that was not stopped by a signal.
# miryam throughput trials: FAMILIA_MIRYAM_GPU_STRICT=1 refuses the silent CPU fallback.
_miryam_strict=0
case "${FAMILIA_MIRYAM_GPU_STRICT:-0}" in 1|yes|true|True) _miryam_strict=1 ;; esac
if [ "${ngl:-0}" -gt 0 ] && [ "$rc" -lt 128 ] && \
   grep -q -i -E -e 'ggml_vulkan: *(error|fail)|vk::[A-Za-z]*error|VK_ERROR_|failed to (initiali[sz]e|create).*vulkan|vulkan.*unsupported device' "$log"; then
  if [ "$_miryam_strict" = 1 ]; then
    say "Vulkan launch failed (exit $rc, $log); FAMILIA_MIRYAM_GPU_STRICT=1 — not falling back to CPU"
    exit "$rc"
  fi
  say "Vulkan launch failed (exit $rc, $log); retrying on the CPU with -ngl 0 and Vulkan hidden"
  export GGML_VK_VISIBLE_DEVICES=
  case "$log" in /*) say "logs: $log.cpu" ;; *) say "logs: $PWD/$log.cpu" ;; esac
  auth_guard "$log.cpu" 1
  rc=0
  python3 "$here/scripts/serve_argv.py" "$args" "$extra" "$bin" "$_no_repack" \
    run "$here/scripts/bind_auth_guard.py" "$log.cpu" 1 &
  _srv_pid=$!
  python3 "$here/scripts/start_augmentations.py" "$node" "$here" &
  _aug_pid=$!
  wait "$_srv_pid" || rc=$?
  kill "$_aug_pid" 2>/dev/null || true
  wait "$_aug_pid" 2>/dev/null || true
  _srv_pid=
  _aug_pid=
  exit "$rc"
fi
exit "$rc"
