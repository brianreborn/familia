#!/bin/sh
# Hybrid angel: FreeBSD kernel + Linux glibc NVIDIA userland via nv-sglrun.
# Source before CUDA probes or serve:
#   . gpu-legacy/scripts/nv-sglrun-env.sh
#   nv_sglrun /path/to/llama-server --version
#
# Do not export LD_PRELOAD on the host: libc6-shim is Linux ELF and must only
# load inside the executor (nv-sglrun applies it for libcuda / driver API).
set -eu

_hybrid=0
case "$(uname -s 2>/dev/null)" in
  FreeBSD) _hybrid=1 ;;
  Linux)
    if uname -a 2>/dev/null | grep -qi freebsd; then _hybrid=1; fi
    if [ -d /compat/linux/usr/lib ]; then _hybrid=1; fi
    ;;
esac
[ "$_hybrid" = 1 ] || { unset _hybrid; return 0 2>/dev/null || exit 0; }
unset _hybrid

export PATH="${NV_SGLRUN_PATH:-/home/green/workspace/libc6-shim/bin}:$PATH"
export NV_SGLRUN=${NV_SGLRUN:-nv-sglrun}
command -v "$NV_SGLRUN" >/dev/null 2>&1 || {
  echo "nv-sglrun-env: $NV_SGLRUN not on PATH (required for Linux libcuda on FreeBSD)" >&2
  return 1 2>/dev/null || exit 1
}

if [ -z "${LIBC6_SHIM:-}" ]; then
  for s in /usr/local/lib/libc6-shim/libc6.so /usr/local/lib/libc6-shim.so; do
    if [ -f "$s" ]; then
      export LIBC6_SHIM=$s
      break
    fi
  done
fi

# 64-bit Linux libcuda for FreeBSD binaries under nv-sglrun (32-bit is /compat/linux/usr/lib).
export SM11_LIBCUDA=${SM11_LIBCUDA:-/compat/linux/usr/lib64/libcuda.so.1}
# Legacy 340.x / G84: cuCtxCreate often needs SCHED_BLOCKING_SYNC (4), not flags=0.
export SM11_CTX_FLAGS=${SM11_CTX_FLAGS:-4}

# Familia root when this file is sourced. $0 is the caller, not this file.
_nv_familia() {
  _nv_has_sm11() {
    [ -d "$1/code-bootstraps-llama.cpp/llama.cpp/ggml/src/ggml-sm11" ]
  }
  if [ -n "${FAMILIA:-}" ] && _nv_has_sm11 "$FAMILIA"; then
    printf '%s\n' "$FAMILIA"
    return 0
  fi
  _self=$0
  if [ -n "${BASH_VERSION:-}" ]; then
    _self=${BASH_SOURCE:-$0}
  elif [ -n "${KSH_VERSION:-}" ]; then
    _ksh_file=$(eval 'echo "${.sh.file-}"' 2>/dev/null || true)
    if [ -n "$_ksh_file" ]; then
      _self=$_ksh_file
    fi
  fi
  _d=$(CDPATH= cd -- "$(dirname -- "$_self")" 2>/dev/null && pwd) || _d=
  while [ -n "$_d" ] && [ "$_d" != / ]; do
    if _nv_has_sm11 "$_d"; then
      printf '%s\n' "$_d"
      return 0
    fi
    _d=$(dirname -- "$_d")
  done
  _d=$(pwd)
  while [ -n "$_d" ] && [ "$_d" != / ]; do
    if _nv_has_sm11 "$_d"; then
      printf '%s\n' "$_d"
      return 0
    fi
    _d=$(dirname -- "$_d")
  done
  echo "nv-sglrun-env: cannot find the familia checkout (set FAMILIA)" >&2
  return 1
}

# ggml-sm11 load_ptx() expects SM11_PTX to be kernels_sm11.ptx and appends extra/fattn/kquant
# from the same directory — do not point SM11_PTX at a pre-concatenated bundle.
sm11_prepare_ptx() {
  if [ -n "${SM11_PTX:-}" ] && [ -r "${SM11_PTX}" ]; then
    return 0
  fi
  _familia=$(_nv_familia) || return 1
  _cbl=${CBL:-$_familia/code-bootstraps-llama.cpp}
  _dir="$_cbl/llama.cpp/ggml/src/ggml-sm11"
  for _f in kernels_sm11.ptx kernels_sm11_extra.ptx kernels_sm11_fattn.ptx kernels_sm11_kquant.ptx; do
    if [ ! -r "$_dir/$_f" ]; then
      echo "nv-sglrun-env: missing $_dir/$_f (run GGML_SM11 CMake copy or ship PTX)" >&2
      return 1
    fi
  done
  export SM11_PTX="$_dir/kernels_sm11.ptx"
}

sm11_llama_env() {
  sm11_prepare_ptx
  _familia=$(_nv_familia) || return 1
  _cbl=${CBL:-$_familia/code-bootstraps-llama.cpp}
  _bin="$_cbl/build-freebsd-amd64-sm11-b12977/bin"
  export LD_LIBRARY_PATH="$_bin${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  export GGML_BACKEND_PATH="$_bin/libggml-sm11.so"
  export FAMILIA_BACKEND=${FAMILIA_BACKEND:-sm11}
  # G84 ~255 MiB: small pager arena for mmap GET_ROWS; avoid default 192 MiB arena.
  export SM11_HVVVRAM=${SM11_HVVVRAM:-1}
  export SM11_HVVVRAM_MAP=${SM11_HVVVRAM_MAP:-hybrid}
  # An explicit SM11_ARENA_MIB wins. SM11_ARENA_FROM_FREE=1 leaves the size
  # unset so the pager can take the window from free VRAM.
  if [ "${SM11_ARENA_FROM_FREE:-0}" = 1 ] && [ -z "${SM11_ARENA_MIB:-}" ]; then
    :
  else
    export SM11_ARENA_MIB=${SM11_ARENA_MIB:-32}
  fi
  # LFM3 memory module: GET_ROWS/SET_ROWS/FILL and cache CPY/CONT/DUP stay
  # SM11-supported under the SSM_CONV whitelist. CPU cannot run those ops on
  # SM11-buffered state. Do not force them off via SM11_CPU_OPS.
  export SM11_CPU_OPS=${SM11_CPU_OPS:-}
  # Per-op bisect (2026-12-24): partial -ngl default ~6 tok/s; SM11_GPU_OPS=1 ~same;
  # only SSM_CONV ~12.5 tok/s on coding prompt vs ~14 CPU-only. Mandatory GET_ROWS/SET_ROWS/FILL stay on SM11.
  # FAMILIA_SM11_GPU_OPS overrides fleet default; plain SM11_GPU_OPS in the shell is ignored
  # so a stale SM11_GPU_OPS=1 in the login env does not defeat the bisect winner.
  export SM11_GPU_OPS=${FAMILIA_SM11_GPU_OPS:-SSM_CONV}
  # Keep named shortconv CONCAT/PAD/CONT/SSM_CONV on SM11 (set 0 to disable).
  export SM11_SHORTCONV_PLACE=${SM11_SHORTCONV_PLACE:-1}
  # CONCAT/PAD/CONT on the named shortconv island. Default off: COPY=1 after
  # the resident PARAM fix recovered 5/6 but dropped coding median 16.53 → 13.46.
  export SM11_SHORTCONV_COPY=${SM11_SHORTCONV_COPY:-0}
  # SSM_CONV runs on the CPU. Live LFM3 placement keeps weights and dst on
  # the SM11 device, so the host path caches the small weight copy. Set 0 to
  # bisect the GPU kernel.
  export SM11_SSM_CONV_HOST=${SM11_SSM_CONV_HOST:-1}
}

# Variable passthrough into the nv-sglrun executor.
# NV_SGLRUN_ENV_GLOBS is a comma- or whitespace-separated list of shell globs.
# Only currently set names that match a glob are re-exported with `env`.
# Override example: NV_SGLRUN_ENV_GLOBS='SM11_* GGML_SM11_* MY_APP_*'
: "${NV_SGLRUN_ENV_GLOBS:=SM11_* GGML_SM11_* GGML_BACKEND_PATH LD_LIBRARY_PATH FAMILIA_BACKEND NVSO_*}"

nv_sglrun_squote() {
  printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"
}

nv_sglrun_name_matches() {
  _nv_name=$1
  _nv_globs=$(printf '%s' "$NV_SGLRUN_ENV_GLOBS" | tr ',	' '  ')
  _nv_noglob=0
  case $- in
    *f*) ;;
    *) set -f; _nv_noglob=1 ;;
  esac
  for _nv_g in $_nv_globs; do
    [ -n "$_nv_g" ] || continue
    case $_nv_name in
      $_nv_g)
        [ "$_nv_noglob" = 1 ] && set +f
        return 0
        ;;
    esac
  done
  [ "$_nv_noglob" = 1 ] && set +f
  return 1
}

# Run a command under nv-sglrun. Do not LD_PRELOAD libc6-shim here: nv-sglrun already
# execs c6-shim-env + LD_LIBMAP for glibc; a second preload breaks cuCtxCreate (driver OOM).
nv_sglrun() {
  if [ -z "${SM11_LIBCUDA:-}" ]; then
    export SM11_LIBCUDA=/compat/linux/usr/lib64/libcuda.so.1
  fi
  _nv_exports=
  while IFS= read -r _nv_line; do
    _nv_key=${_nv_line%%=*}
    case $_nv_key in
      ''|*[!A-Za-z0-9_]*) continue ;;
    esac
    nv_sglrun_name_matches "$_nv_key" || continue
    eval "_nv_val=\${$_nv_key}"
    _nv_exports="$_nv_exports $_nv_key=$(nv_sglrun_squote "$_nv_val")"
  done <<EOF
$(env)
EOF
  _nv_args=
  for _nv_a in "$@"; do
    _nv_args="$_nv_args $(nv_sglrun_squote "$_nv_a")"
  done
  eval "\"\$NV_SGLRUN\" env$_nv_exports$_nv_args"
}