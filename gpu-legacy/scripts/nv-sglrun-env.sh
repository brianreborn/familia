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

# dlopen target inside the Linux CUDA namespace (not the FreeBSD host path).
export SM11_LIBCUDA=${SM11_LIBCUDA:-/usr/lib/libcuda.so.1}

# Run a command under nv-sglrun with correct inner env (optional libc6 for tools).
nv_sglrun() {
  if [ -n "${LIBC6_SHIM:-}" ]; then
    "$NV_SGLRUN" env LD_PRELOAD="$LIBC6_SHIM" SM11_LIBCUDA="$SM11_LIBCUDA" "$@"
  else
    "$NV_SGLRUN" env SM11_LIBCUDA="$SM11_LIBCUDA" "$@"
  fi
}