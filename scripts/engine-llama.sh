#!/bin/sh
# The one place familia gets llama-server: from the pinned code-bootstraps-llama.cpp
# (pins.txt), never on its own. Used by install/linux/install.sh.
#   sh scripts/engine-llama.sh --dest DIR [--backend cpu|auto|vulkan|cuda-12|cuda-13]
#                              [--expect TAG] [--dry-run] [--print-tags]
# Inputs: --dest  a path made into a symlink to the directory holding llama-server
#         --backend  passed to cbl as fetch-llama.sh --variant / build-linux.sh FAMILIA_BACKEND (default cpu)
#         --expect   llama.cpp tag the caller is verified on; any other tag stops (exit 4),
#                    so a pin bump never changes the version silently
#         FAMILIA_ENGINE_DIR  the cbl checkout (default: <familia>/code-bootstraps-llama.cpp)
# Order: cbl scripts/fetch-llama.sh (release binary, sha256 from cbl config/llama-release.json);
#        only when it has no asset for this platform (exit 3): cbl scripts/build-linux.sh
#        (source tarball sha256 from cbl config/llama-pin.env).
# Output: one line on stdout, "<tag> <dir>". Exit 0 ok, 2 usage, 3 no engine, 4 tag mismatch.
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
ENGINE=${FAMILIA_ENGINE_DIR:-$ROOT/code-bootstraps-llama.cpp}
DEST=""; BACKEND=cpu; EXPECT=""; DRY=0; TAGS=0
say() { echo "engine-llama: $*" >&2; }
die() { say "error: $2"; exit "$1"; }
while [ $# -gt 0 ]; do
  case "$1" in
    --dest) DEST=${2:?}; shift ;;
    --backend) BACKEND=${2:?}; shift ;;
    --expect) EXPECT=${2:?}; shift ;;
    --dry-run|-n) DRY=1 ;;
    --print-tags) TAGS=1 ;;
    -h|--help) sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die 2 "unknown argument: $1 (see --help)" ;;
  esac
  shift
done
[ -f "$ENGINE/scripts/fetch-llama.sh" ] || die 3 "no pinned engine at $ENGINE (run: python3 $ROOT/scripts/sync_pins.py)"
REL_TAG=$(sed -n 's/^[[:space:]]*"tag":[[:space:]]*"\([^"]*\)".*/\1/p' "$ENGINE/config/llama-release.json" | head -n 1)
SRC_TAG=$(sed -n 's/^LLAMA_TAG=//p' "$ENGINE/config/llama-pin.env" | head -n 1)
if [ "$TAGS" = 1 ]; then echo "release $REL_TAG source $SRC_TAG"; exit 0; fi
[ -n "$DEST" ] || die 2 "--dest DIR is required"
mismatch() {
  die 4 "the pinned engine ships llama.cpp $1 ($2) but this install is verified on $EXPECT. Not changing versions silently. Accept it with --build $1, or skip the runtime with --no-runtime."
}
link() { mkdir -p "$(dirname "$DEST")"; ln -sfn "$2" "$DEST"; say "llama.cpp $1: $DEST -> $2"; echo "$1 $2"; }
if [ -n "$EXPECT" ] && [ "$EXPECT" != "$REL_TAG" ] && [ "$EXPECT" != "$SRC_TAG" ]; then
  mismatch "$REL_TAG" "release binary; source build $SRC_TAG"
fi
if [ "$DRY" = 1 ]; then
  say "[dry-run] would run: sh $ENGINE/scripts/fetch-llama.sh --variant $BACKEND (llama.cpp $REL_TAG, sha256 from cbl config/llama-release.json)"
  say "[dry-run] if no asset fits: FAMILIA_BACKEND=$BACKEND BUILD_DIR=build-familia sh $ENGINE/scripts/build-linux.sh (llama.cpp $SRC_TAG)"
  say "[dry-run] then link $DEST to the directory holding llama-server"
  exit 0
fi
rc=0
if [ -z "$EXPECT" ] || [ "$EXPECT" = "$REL_TAG" ]; then
  EXE=$(VARIANT=$BACKEND sh "$ENGINE/scripts/fetch-llama.sh" --variant "$BACKEND") || rc=$?
  if [ "$rc" = 0 ]; then link "$REL_TAG" "$(dirname "$EXE")"; exit 0; fi
  [ "$rc" = 3 ] || die 3 "cbl fetch-llama.sh failed (exit $rc, see above)"
fi
if [ -n "$EXPECT" ] && [ "$EXPECT" != "$SRC_TAG" ]; then mismatch "$SRC_TAG" "source build"; fi
say "no release binary fits; building llama.cpp $SRC_TAG from the pinned source"
(cd "$ENGINE" && FAMILIA_BACKEND=$BACKEND BUILD_DIR=build-familia sh scripts/build-linux.sh) >&2 || die 3 "cbl build-linux.sh failed (see above)"
[ -x "$ENGINE/build-familia/bin/llama-server" ] || die 3 "build finished without build-familia/bin/llama-server"
link "$SRC_TAG" "$ENGINE/build-familia/bin"
