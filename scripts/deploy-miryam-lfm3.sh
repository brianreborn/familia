#!/bin/sh
# deploy-miryam-lfm3.sh — bring the Linux host miryam onto the LFM3 + DFlash2 topology.
#
# Run ON miryam. This script builds llama.cpp natively on that Linux host with Vulkan
# so the Intel HD 620 iGPU is used; it does not accept a cross-built binary.
#
#   sh scripts/deploy-miryam-lfm3.sh            sync, Vulkan build, fetch models, regenerate graph
#   sh scripts/deploy-miryam-lfm3.sh --start    also start the resident coder
#   sh scripts/deploy-miryam-lfm3.sh --smoke    also run the LFM3 + DFlash2 serve smoke
#   sh scripts/deploy-miryam-lfm3.sh --dry-run  print the plan only
#
# GPU defaults to vulkan. Set GPU to another backend only to override that choice.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CBL="$ROOT/code-bootstraps-llama.cpp"
PY=${PYTHON:-python3}
DRY=0
START=0
SMOKE=0

for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY=1 ;;
    --start) START=1 ;;
    --smoke) SMOKE=1 ;;
    -h|--help)
      sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) echo "deploy-miryam-lfm3: unknown argument $arg" >&2; exit 2 ;;
  esac
done

say() { printf 'deploy-miryam-lfm3: %s\n' "$*"; }
fail() { printf 'deploy-miryam-lfm3: %s\n' "$*" >&2; exit 1; }

run() {
  if [ "$DRY" = 1 ]; then
    printf 'deploy-miryam-lfm3: would run:'; printf ' %s' "$@"; printf '\n'
  else
    "$@"
  fi
}

[ "$(uname -s)" = Linux ] || fail "run this on the Linux host miryam (got $(uname -s))"
case "$(uname -m)" in
  x86_64|amd64) ;;
  *) fail "expected x86_64 Linux, got $(uname -m)" ;;
esac

host=$(hostname 2>/dev/null || true)
host=${host%%.*}
if [ "$host" != miryam ] && [ "${FAMILIA_HOST:-}" != miryam ]; then
  fail "this host is ${host:-unknown}; run on miryam or set FAMILIA_HOST=miryam"
fi

command -v "$PY" >/dev/null 2>&1 || fail "python3 not found"
[ -d "$CBL" ] || fail "missing $CBL"

cd "$ROOT"
say "syncing familia pinned projects"
run "$PY" "$ROOT/scripts/sync_pins.py"

. "$CBL/config/llama-pin.env"
GPU=${GPU:-vulkan}
case "$GPU" in
  cpu|off) _gpu_dir=off ;;
  *) _gpu_dir=$GPU ;;
esac
BIN="$CBL/build-linux-x86_64-${_gpu_dir}-$LLAMA_TAG/bin/llama-server"
say "building llama.cpp $LLAMA_COMMIT (b$LLAMA_BUILD_NUMBER) natively on this Linux host with GPU=$GPU"
if [ "$GPU" = vulkan ] && [ "$DRY" = 0 ]; then
  command -v glslc >/dev/null 2>&1 || fail "glslc not found; install the Vulkan shader compiler so miryam can build GPU=vulkan"
  if ! { pkg-config --exists vulkan 2>/dev/null || [ -n "${VULKAN_SDK:-}" ] || [ -e /usr/lib/x86_64-linux-gnu/libvulkan.so ] || [ -e /usr/lib64/libvulkan.so ]; }; then
    fail "Vulkan development files not found; install libvulkan so miryam can build GPU=vulkan"
  fi
fi
if [ "$DRY" = 1 ]; then
  say "would run: GPU=$GPU BUILD=1 sh $CBL/scripts/build-linux.sh"
else
  (
    cd "$CBL" || exit 1
    env GPU="$GPU" FAMILIA_BACKEND="$GPU" BUILD=1 sh scripts/build-linux.sh
  )
  [ -x "$BIN" ] || fail "native Linux build did not produce $BIN"
  ver=$("$BIN" --version 2>&1 || true)
  printf '%s\n' "$ver" | grep -q "build $LLAMA_BUILD_NUMBER" || fail "$BIN is not build $LLAMA_BUILD_NUMBER: $ver"
  "$BIN" --help 2>&1 | grep -q 'draft-dflash2' || fail "$BIN does not advertise draft-dflash2"
  if [ "$GPU" = vulkan ]; then
    _bindir=$(dirname "$BIN")
    if ! ls "$_bindir"/libggml-vulkan.so* >/dev/null 2>&1; then
      _devs=$(LD_LIBRARY_PATH="$_bindir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" "$BIN" --list-devices 2>&1 || true)
      printf '%s\n' "$_devs" | grep -qi vulkan || fail "$BIN was built without a Vulkan backend: $_devs"
    fi
    say "vulkan backend present in $_bindir"
  fi
  say "runtime ok: $ver"
fi

say "fetching LFM3 target and DFlash2 draft"
(
  cd "$CBL"
  if [ "$DRY" = 1 ]; then
    say "would run: sh scripts/fetch-models.sh --pick default"
    say "would run: sh scripts/fetch-models.sh --pick lfm3-dflash2"
  else
    sh scripts/fetch-models.sh --pick default
    sh scripts/fetch-models.sh --pick lfm3-dflash2
  fi
)
PYTHON="$PY" run sh "$ROOT/gpu-legacy/scripts/ensure-lfm3-gguf.sh"

say "regenerating generated/graph-miryam.yaml"
run "$PY" "$ROOT/scripts/generate_graph.py" miryam

say "validating miryam coder node"
if [ "$DRY" = 1 ]; then
  say "would run: $PY $ROOT/scripts/validate_graph.py --graph $ROOT/generated/graph-miryam.yaml --host miryam --no-files --args coder"
else
  _args=$("$PY" "$ROOT/scripts/validate_graph.py" --graph "$ROOT/generated/graph-miryam.yaml" --host miryam --no-files --args coder) \
    || fail "miryam coder graph did not validate"
  printf '%s\n' "$_args"
  case " $_args " in
    *" -ngl 0 "*|*" --n-gpu-layers 0 "*)
      [ "$GPU" = vulkan ] && fail "miryam coder launch does not offload GPU layers: $_args"
      ;;
  esac
  case " $_args " in
    *vulkan*) ;;
    *) [ "$GPU" = vulkan ] && fail "miryam coder launch does not use the Vulkan runtime: $_args" ;;
  esac
fi

if [ "$START" = 1 ]; then
  say "starting miryam resident coder"
  if [ "$DRY" = 1 ]; then
    say "would run: FAMILIA_GRAPH=$ROOT/generated/graph-miryam.yaml FAMILIA_HOST=miryam sh $ROOT/scripts/serve.sh coder"
  else
    FAMILIA_GRAPH="$ROOT/generated/graph-miryam.yaml" FAMILIA_HOST=miryam \
      sh "$ROOT/scripts/serve.sh" coder
  fi
fi

if [ "$SMOKE" = 1 ]; then
  say "smoking miryam LFM3 + DFlash2"
  if [ "$DRY" = 1 ]; then
    say "would run: NODE=laptop-chat PORT=9942 FAMILIA_SKIP_NV_SGLRUN=1 sh $ROOT/gpu-legacy/scripts/lfm3-serve-smoke.sh"
  else
    NODE=laptop-chat PORT=9942 FAMILIA_SKIP_NV_SGLRUN=1 PYTHON="$PY" \
      sh "$ROOT/gpu-legacy/scripts/lfm3-serve-smoke.sh"
  fi
fi

say "done. miryam LFM3 nodes use the native Vulkan runtime."
