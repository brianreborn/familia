#!/bin/sh
# install/lib/cpu-accel.sh: x86 CPU acceleration for the llama.cpp runtime.
# POSIX sh. Sourced by install/unix/install.sh, or run:
#   sh install/lib/cpu-accel.sh detect     print the CPU features found (or "none")
#   sh install/lib/cpu-accel.sh flags      print the cmake flags for a native CPU build
#   sh install/lib/cpu-accel.sh threads    print the CPU thread default for this host
#   sh install/lib/cpu-accel.sh build DIR  build the pinned llama.cpp into DIR and print DIR/llama-server
#
# Why: the official x86_64 prebuilt ships one CPU backend per microarchitecture level and
# picks the best one at load time, but it is built with GGML_NATIVE=OFF. On hosts whose
# CPU has AMX (amx_tile/amx_int8/amx_bf16) or AVX-512 a build tuned for the host
# (-march=native plus the AMX/AVX-512 options) is a CPU runtime built for this host.
# Hosts without those features keep the prebuilt.
#
# Environment:
#   FAMILIA_CPU_ACCEL=0        never build; keep the prebuilt
#   FAMILIA_CPUINFO=PATH       cpuinfo file (default /proc/cpuinfo; tests)
#   FAMILIA_LLAMA_SRC=DIR      llama.cpp source tree to build (default: pinned checkout or download)
#   FAMILIA_CPU_ACCEL_JOBS=N   parallel build jobs (default: detected CPUs)

# brianreborn/llama.cpp d715e10a4e92cf3c7fbec4902691272ae64372c1 (b13574)
FAMILIA_LLAMA_SRC_FALLBACK_URL=${FAMILIA_LLAMA_SRC_FALLBACK_URL:-https://github.com/brianreborn/llama.cpp/archive/d715e10a4e92cf3c7fbec4902691272ae64372c1.tar.gz}
FAMILIA_LLAMA_SRC_FALLBACK_SHA256=${FAMILIA_LLAMA_SRC_FALLBACK_SHA256:-7bd033249c0c7efc478deab019947ae255398648fd8ae46d38b604134cb1364f}

_ca_cpuinfo() { printf '%s\n' "${FAMILIA_CPUINFO:-/proc/cpuinfo}"; }

# cpu_accel_has FLAG: 0 when the CPU flags contain FLAG
cpu_accel_has() {
  _f=$(_ca_cpuinfo)
  [ -r "$_f" ] || return 1
  awk -v want="$1" '/^(flags|Features)[[:space:]]*:/ {
      for (i = 2; i <= NF; i++) if ($i == want) { found = 1; exit }
    } END { exit found ? 0 : 1 }' "$_f"
}

cpu_accel_is_x86() {
  case "$(uname -m 2>/dev/null)" in x86_64|amd64|i?86) return 0 ;; esac
  return 1
}

# cpu_accel_detect: prints space-separated features
cpu_accel_detect() {
  cpu_accel_is_x86 || { echo none; return 1; }
  _out=""
  if cpu_accel_has amx_tile && { cpu_accel_has amx_int8 || cpu_accel_has amx_bf16; }; then _out="$_out amx"; fi
  cpu_accel_has avx512f && _out="$_out avx512"
  cpu_accel_has avx512_vnni && _out="$_out avx512_vnni"
  cpu_accel_has avx512_bf16 && _out="$_out avx512_bf16"
  if cpu_accel_has avx512_vbmi || cpu_accel_has avx512vbmi; then _out="$_out avx512_vbmi"; fi
  cpu_accel_has avx_vnni && _out="$_out avx_vnni"
  _out=$(printf '%s' "$_out" | sed 's/^ //')
  [ -n "$_out" ] || { echo none; return 1; }
  echo "$_out"
}

# cpu_accel_wanted: 0 when this host should get the tuned CPU build
cpu_accel_wanted() {
  [ "${FAMILIA_CPU_ACCEL:-1}" = 0 ] && return 1
  _d=$(cpu_accel_detect) || return 1
  case " $_d " in *" amx "*|*" avx512 "*) return 0 ;; esac
  return 1
}

# cpu_accel_flags: cmake flags for the detected features. GGML_NATIVE=ON adds -march=native;
# the explicit options make the choice visible in the cmake cache.
cpu_accel_flags() {
  _d=$(cpu_accel_detect) || return 1
  _flags="-DGGML_NATIVE=ON -DGGML_CPU_REPACK=ON -DGGML_OPENMP=ON"
  case " $_d " in *" avx512 "*) _flags="$_flags -DGGML_AVX512=ON" ;; esac
  case " $_d " in *" avx512_vnni "*) _flags="$_flags -DGGML_AVX512_VNNI=ON" ;; esac
  case " $_d " in *" avx512_bf16 "*) _flags="$_flags -DGGML_AVX512_BF16=ON" ;; esac
  case " $_d " in *" avx512_vbmi "*) _flags="$_flags -DGGML_AVX512_VBMI=ON" ;; esac
  case " $_d " in *" avx_vnni "*) _flags="$_flags -DGGML_AVX_VNNI=ON" ;; esac
  case " $_d " in *" amx "*)
    _flags="$_flags -DGGML_AMX_TILE=ON"
    cpu_accel_has amx_int8 && _flags="$_flags -DGGML_AMX_INT8=ON"
    cpu_accel_has amx_bf16 && _flags="$_flags -DGGML_AMX_BF16=ON" ;;
  esac
  echo "$_flags"
}

cpu_accel_ncpu() {
  if command -v nproc >/dev/null 2>&1; then nproc
  elif command -v sysctl >/dev/null 2>&1; then sysctl -n hw.ncpu 2>/dev/null || echo 1
  else getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1
  fi
}

# cpu_accel_threads: thread default. Box benchmark (8-core Xeon, AMX + AVX-512, LFM3-1.7B
# Q4_K_M, llama-bench pp512/tg128): 2 threads tg 9.1 t/s, 4 threads 17.4, 6 threads 25.2,
# 8 threads 29.3. Use every CPU the host has.
cpu_accel_threads() { cpu_accel_ncpu; }

_ca_say() { printf 'cpu-accel: %s\n' "$*" >&2; }

# cpu_accel_source WORKDIR: print a llama.cpp source dir for the pin.
cpu_accel_source() {
  _w=$1
  if [ -n "${FAMILIA_LLAMA_SRC:-}" ] && [ -f "${FAMILIA_LLAMA_SRC:-}/CMakeLists.txt" ]; then
    echo "${FAMILIA_LLAMA_SRC:-}"; return 0
  fi
  for _c in "$_CA_REPO/code-bootstraps-llama.cpp/llama.cpp" "$HOME/code-bootstraps-llama.cpp/llama.cpp"; do
    if [ -f "$_c/CMakeLists.txt" ]; then echo "$_c"; return 0; fi
  done
  _pin="$_CA_REPO/code-bootstraps-llama.cpp/config/llama-pin.env"
  _url=""; _sha=""
  if [ -f "$_pin" ]; then
    _url=$(sed -n 's/^LLAMA_SRC_URL=//p' "$_pin" | head -n 1)
    _sha=$(sed -n 's/^LLAMA_SRC_SHA256=//p' "$_pin" | head -n 1)
  fi
  if [ -z "$_url" ]; then
    # code-bootstraps-llama.cpp not checked out: use the fork commit recorded for the
    # Linux x86_64 CPU runtime in graph.yaml (llama-b13450-linux, b13574).
    _url=$FAMILIA_LLAMA_SRC_FALLBACK_URL
    _sha=$FAMILIA_LLAMA_SRC_FALLBACK_SHA256
    _ca_say "using pinned fork source $_url"
  fi
  command -v curl >/dev/null 2>&1 || { _ca_say "curl is needed to fetch $_url"; return 1; }
  mkdir -p "$_w" || return 1
  curl -fsSL --retry 3 -o "$_w/llama-src.tar.gz" "$_url" || { _ca_say "download failed: $_url"; return 1; }
  if [ -n "$_sha" ] && command -v sha256sum >/dev/null 2>&1; then
    _got=$(sha256sum "$_w/llama-src.tar.gz" | awk '{print $1}')
    [ "$_got" = "$_sha" ] || { _ca_say "sha256 mismatch for $_url"; return 1; }
  fi
  tar -xzf "$_w/llama-src.tar.gz" -C "$_w" || return 1
  for _d in "$_w"/llama.cpp-*; do
    [ -f "$_d/CMakeLists.txt" ] && { echo "$_d"; return 0; }
  done
  return 1
}

# cpu_accel_build OUTDIR: build llama-server + libs into OUTDIR. Prints OUTDIR/llama-server.
cpu_accel_build() {
  _out=$1
  command -v cmake >/dev/null 2>&1 || { _ca_say "cmake not found; keeping the prebuilt runtime"; return 1; }
  if ! command -v c++ >/dev/null 2>&1 && ! command -v g++ >/dev/null 2>&1 && ! command -v clang++ >/dev/null 2>&1; then
    _ca_say "no C++ compiler; keeping the prebuilt runtime"; return 1
  fi
  _flags=$(cpu_accel_flags) || { _ca_say "no AMX/AVX-512 on this CPU"; return 1; }
  _work=$(mktemp -d "${TMPDIR:-/tmp}/familia-cpu-accel.XXXXXX") || return 1
  _src=$(cpu_accel_source "$_work/src") || { rm -rf "$_work"; return 1; }
  _bn=""
  _pin="$_CA_REPO/code-bootstraps-llama.cpp/config/llama-pin.env"
  [ -f "$_pin" ] && _bn=$(sed -n 's/^LLAMA_BUILD_NUMBER=//p' "$_pin" | head -n 1)
  [ -n "$_bn" ] || _bn=13574   # b13574 fork master; keeps --version above runtime min_build
  _jobs=${FAMILIA_CPU_ACCEL_JOBS:-$(cpu_accel_ncpu)}
  _ca_say "building $_src with $_flags"
  set -f
  # shellcheck disable=SC2086
  cmake -S "$_src" -B "$_work/build" -DCMAKE_BUILD_TYPE=Release -DLLAMA_BUILD_TESTS=OFF \
    -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_SERVER=ON ${_bn:+-DLLAMA_BUILD_NUMBER=$_bn} \
    -DLLAMA_BUILD_IS_DEV=OFF $_flags >"$_work/cmake.log" 2>&1 || {
      set +f; _ca_say "cmake configure failed (see $_work/cmake.log)"; return 1; }
  set +f
  cmake --build "$_work/build" -j "$_jobs" --target llama-server llama-bench >"$_work/build.log" 2>&1 || {
    _ca_say "build failed (see $_work/build.log)"; return 1; }
  mkdir -p "$_out" || return 1
  cp -R "$_work/build/bin/." "$_out/" || return 1
  # The build dir is temporary; make the copied binaries find their libs beside themselves.
  if command -v patchelf >/dev/null 2>&1; then
    for _f in "$_out"/*; do
      [ -L "$_f" ] || [ -f "$_f" ] || continue
      [ -L "$_f" ] && continue
      patchelf --set-rpath '$ORIGIN' "$_f" 2>/dev/null || true
    done
  fi
  [ -x "$_out/llama-server" ] || { _ca_say "build produced no llama-server"; return 1; }
  rm -rf "$_work"
  echo "$_out/llama-server"
}

_CA_REPO=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." 2>/dev/null && pwd || pwd)

case "${0##*/}" in
  cpu-accel.sh)
    case "${1:-detect}" in
      detect) cpu_accel_detect ;;
      flags) cpu_accel_flags ;;
      threads) cpu_accel_threads ;;
      wanted) cpu_accel_wanted ;;
      build) cpu_accel_build "${2:?build DIR}" ;;
      *) echo "usage: cpu-accel.sh detect|flags|threads|wanted|build DIR" >&2; exit 2 ;;
    esac ;;
esac
