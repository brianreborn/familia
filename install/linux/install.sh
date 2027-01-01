#!/bin/sh
# Legacy platform installer. Prefer install/unix/install.sh for new installs.
# familia one-click installer: desktop Linux (Ubuntu/Debian and similar) and macOS.
# Usage: sh install/linux/install.sh [flags]   (flags below)
#   curl -fsSLo install-familia-node.sh https://raw.githubusercontent.com/brianreborn/familia/main/install/linux/install.sh && \
#     sh ./install-familia-node.sh
# No sudo. Everything goes under ~/.local (override with FAMILIA_PREFIX).
# Flags: --dry-run  print every action, change nothing
#        --uninstall remove what this script installed (models dir kept unless --purge)
#        --name NAME optional host-name override (default: the saved name, else a fresh <model-or-hostname>-<6hex>; never required)
#                     interactive installs prompt with this hostname as the default
#        --build bNNNN llama.cpp release tag (default b11539, familia's verified build;
#                     'latest' = newest bNNNN release that has this platform's asset)
#        --no-runtime  skip the llama.cpp download     --systemd  install a systemd --user unit
#        --branch BRANCH  select the familia branch (default: checkout branch, else main)
#        --force-host  replace an existing hosts.NAME block
#        --yes         accept the license review without a prompt (summary still printed); also attests root
#        --accept-unknown  also accept components whose license could not be found
#        --allow-root  attest running as root (or FAMILIA_ALLOW_ROOT=yes; interactive: type yes)
#        --no-path     do not put `familia` on PATH (default: 2-line shim ~/.local/bin/familia, scripts/install-cli.sh)
#        --channel bleeding|stable  release channel (default bleeding = unchanged behavior; FAMILIA_CHANNEL)
#        --stable-days N  stable: most stable release of the last N days, 1..365 (default 30; FAMILIA_STABLE_DAYS)
#                     stable resolves the llama.cpp build with scripts/channel.py unless --build is given
# Safety: llama.cpp assets are verified against the sha256 digest published by
# the GitHub release API at install time. No hash is hardcoded. Idempotent.
# Example: sh install/linux/install.sh --dry-run
set -eu

PREFIX=${FAMILIA_PREFIX:-$HOME/.local/share/familia}
BIN_DIR=${FAMILIA_BIN_DIR:-${XDG_BIN_HOME:-$HOME/.local/bin}}
REPO_URL=${FAMILIA_REPO_URL:-https://github.com/brianreborn/familia.git}
SOURCE_BRANCH=""
if [ -f "$0" ]; then
  SOURCE_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." 2>/dev/null && pwd || true)
  if [ -n "$SOURCE_ROOT" ] && git -C "$SOURCE_ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    SOURCE_BRANCH=$(git -C "$SOURCE_ROOT" branch --show-current 2>/dev/null || true)
  fi
fi
BRANCH=${FAMILIA_BRANCH:-${SOURCE_BRANCH:-main}}
SELECT_BRANCH=0
{ [ -n "${FAMILIA_BRANCH:-}" ] || [ -n "$SOURCE_BRANCH" ]; } && SELECT_BRANCH=1
API=${FAMILIA_LLAMA_API:-https://api.github.com/repos/ggml-org/llama.cpp/releases}
DRY=0; UNINSTALL=0; PURGE=0; NAME=""; BUILD=${FAMILIA_LLAMA_BUILD:-b11539}; RUNTIME=1; SYSTEMD=0; FORCE_HOST=""; NOPATH=0
BUILD_SET=0; [ -n "${FAMILIA_LLAMA_BUILD:-}" ] && BUILD_SET=1
CHANNEL=${FAMILIA_CHANNEL:-bleeding}; STABLE_DAYS=${FAMILIA_STABLE_DAYS:-30}

say() { echo "familia-install: $*" >&2; }
die() { say "error: $*"; exit 1; }
run() { if [ "$DRY" = 1 ]; then say "[dry-run] $*"; else "$@"; fi; }

ORIG_ARGS="$*"
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) DRY=1 ;;
    --branch) shift; [ -n "${1:-}" ] || die "--branch needs a branch name"; BRANCH=$1; SELECT_BRANCH=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --purge) PURGE=1 ;;
    --name) shift; NAME=${1:-} ;;
    --build) shift; BUILD=${1:-}; BUILD_SET=1 ;;
    --channel) shift; CHANNEL=${1:-} ;;
    --stable-days) shift; STABLE_DAYS=${1:-} ;;
    --no-runtime) RUNTIME=0 ;;
    --systemd) SYSTEMD=1 ;;
    --no-path) NOPATH=1 ;;
    --force-host) FORCE_HOST=--force ;;
    --allow-root) FAMILIA_ALLOW_ROOT=yes ;;
    --yes|-y)
      FAMILIA_ACCEPT_LICENSES=yes
      FAMILIA_ONESHOT_YES=1
      export FAMILIA_ACCEPT_LICENSES FAMILIA_ONESHOT_YES
      FAMILIA_ALLOW_ROOT=${FAMILIA_ALLOW_ROOT:-yes}
      ;;
    --accept-unknown) FAMILIA_ACCEPT_UNKNOWN_LICENSES=yes; export FAMILIA_ACCEPT_UNKNOWN_LICENSES ;;
    -h|--help) sed -n '2,22p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//' || true; exit 0 ;;
    *) die "unknown flag: $1 (see --help)" ;;
  esac
  shift
done

git check-ref-format --branch "$BRANCH" >/dev/null 2>&1 || die "invalid branch name: $BRANCH"
# Release channel: strict allowlist and a plain 1..365 integer (scripts/channel.py re-validates).
case "$CHANNEL" in bleeding|stable) ;; *) die "invalid --channel (use bleeding or stable)" ;; esac
case "$STABLE_DAYS" in ''|*[!0-9]*|0*|????*) die "invalid --stable-days (an integer 1..365)" ;; esac
[ "$STABLE_DAYS" -le 365 ] || die "invalid --stable-days (an integer 1..365)"
FAMILIA_CHANNEL=$CHANNEL; FAMILIA_STABLE_DAYS=$STABLE_DAYS; export FAMILIA_CHANNEL FAMILIA_STABLE_DAYS

if [ "$(id -u)" = 0 ]; then
  say "warning: do not run as root; this installer is user-space only"
  case "${FAMILIA_ALLOW_ROOT:-}" in
    [Yy][Ee][Ss]) say "continuing as root (FAMILIA_ALLOW_ROOT=yes)" ;;
    *)
      if [ -t 0 ]; then
        printf 'Type yes to continue as root: ' >&2
        ans=""; read -r ans || ans=""
        case "$ans" in [Yy][Ee][Ss]) say "continuing as root" ;; *) die "not confirmed; aborting (nothing was changed)" ;; esac
      else
        die "running as root needs an attestation; to attest, run: FAMILIA_ALLOW_ROOT=yes sh $0${ORIG_ARGS:+ $ORIG_ARGS}  (or pass --allow-root or --yes)"
      fi ;;
  esac
fi
UNIT="$HOME/.config/systemd/user/familia-node.service"

if [ "$UNINSTALL" = 1 ]; then
  if [ -f "$UNIT" ]; then
    run systemctl --user disable --now familia-node.service 2>/dev/null || true
    run rm -f "$UNIT"
  fi
  run rm -f "$BIN_DIR/familia-start"
  if [ -f "$PREFIX/repo/scripts/install-cli.sh" ]; then  # the PATH shim etc., exactly what it recorded
    if [ "$DRY" = 1 ]; then XDG_BIN_HOME=$BIN_DIR sh "$PREFIX/repo/scripts/install-cli.sh" uninstall --dry-run
    else XDG_BIN_HOME=$BIN_DIR sh "$PREFIX/repo/scripts/install-cli.sh" uninstall --yes; fi
  fi
  if [ "$PURGE" = 1 ]; then run rm -rf -- "$PREFIX"
  else
    run rm -rf -- "$PREFIX/repo" "$PREFIX/runtime"
    say "kept $PREFIX/models (use --purge to remove it)"
  fi
  say "uninstalled"; exit 0
fi

# Prefer the unified dispatcher when this checkout has it (safe-mode bootstrap).
DEPS_SH=""
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
[ -f "$SCRIPT_DIR/../deps.sh" ] && DEPS_SH="$SCRIPT_DIR/../deps.sh"
[ -z "$DEPS_SH" ] && [ -f "$SCRIPT_DIR/deps.sh" ] && DEPS_SH="$SCRIPT_DIR/deps.sh"
# Preliminary stock owned by installer: any missing base package → deps --install; gum → ~/.local/bin.
need_tools=0
if [ -n "$DEPS_SH" ]; then
  if [ "$DRY" = 1 ]; then
    say "[dry-run] would check preliminary stock: sh $DEPS_SH (install if missing)"
  elif ! sh "$DEPS_SH" >/dev/null 2>&1; then
    need_tools=1
  fi
else
  for c in git curl python3; do command -v "$c" >/dev/null 2>&1 || need_tools=1; done
  command -v tar >/dev/null 2>&1 || [ "$RUNTIME" = 0 ] || need_tools=1
fi
if [ "$need_tools" = 1 ]; then
  if [ -n "$DEPS_SH" ]; then
    say "preliminary stock missing; running sh install/deps.sh --install (see docs/safe-mode-bootstrap.md)"
    if [ "$DRY" = 1 ]; then
      say "[dry-run] would run: sh $DEPS_SH --install${FAMILIA_ACCEPT_LICENSES:+ --yes}"
    else
      if [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ]; then
        sh "$DEPS_SH" --install --yes || die "deps install failed; fix packages then re-run"
      else
        sh "$DEPS_SH" --install || die "deps install failed or declined; see: sh install/deps.sh --help"
      fi
    fi
  else
    for c in git curl python3; do command -v "$c" >/dev/null 2>&1 || die "$c is required (see: sh install/linux/deps.sh --install)"; done
  fi
fi
for c in git curl python3; do command -v "$c" >/dev/null 2>&1 || die "$c is required (see: sh install/deps.sh --install)"; done
command -v tar >/dev/null 2>&1 || [ "$RUNTIME" = 0 ] || die "tar is required (or pass --no-runtime / sh install/deps.sh --install)"
python3 -c 'import yaml' 2>/dev/null || say "warning: python3-yaml missing; graph validation will be skipped (sh install/deps.sh --install)"

OS=$(uname -s); ARCH=$(uname -m)
case "$OS/$ARCH" in
  Linux/x86_64) ASSET_RE='bin-ubuntu-x64\.(tar\.gz|zip)$' ;;
  Linux/aarch64) ASSET_RE='bin-ubuntu-arm64\.(tar\.gz|zip)$' ;;
  Darwin/arm64) ASSET_RE='bin-macos-arm64\.(tar\.gz|zip)$' ;;
  Darwin/x86_64) ASSET_RE='bin-macos-x64\.(tar\.gz|zip)$' ;;
  FreeBSD/amd64) die "FreeBSD is source-build-only; install no packages. Run ./familia sync --branch $BRANCH, then build from code-bootstraps-llama.cpp with BUILD_DIR=build-freebsd GPU=off scripts/build-linux.sh" ;;
  *) die "unsupported platform $OS/$ARCH (Termux: use install/termux/install.sh)" ;;
esac
# Host name: shared resolver install/lib/host-name.sh. Order: --name (optional override), saved name
# (the untracked local binding written on the last run), system hostname or device model, else a
# fresh <model-or-hostname>-<6hex> name. The name only labels THIS machine under hosts: in graph.yaml; it never
# has to match a graph node id. Called where the name is first needed, once the checkout exists.
resolve_host_name() {  # $1 = installed repo dir
  _hnl=""
  for _c in "${1:-}/install/lib/host-name.sh" "${SOURCE_ROOT:-}/install/lib/host-name.sh"; do
    if [ -f "$_c" ]; then _hnl=$_c; break; fi
  done
  if [ -z "$_hnl" ]; then
    [ "$DRY" = 1 ] || die "install/lib/host-name.sh not found in the checkout"
    [ -n "$NAME" ] || NAME=dryrun-host
    return 0
  fi
  # shellcheck source=SCRIPTDIR/../lib/host-name.sh
  . "$_hnl"
  if [ -n "$NAME" ] && ! host_name_valid "$(_hn_clean "$NAME")"; then
    die "--name '$NAME' has no usable characters (use a-z 0-9 _ -)"
  fi
  [ "$DRY" != 1 ] || FW_NAME_NOPERSIST=1
  GIT_TERMINAL_PROMPT=0; export GIT_TERMINAL_PROMPT  # the lib reads the public worker-name list; never prompt
  NAME=$(host_name_resolve "$NAME") || die "could not resolve a host name; pass --name once to set it"
  say "host $NAME"
}

say "prefix $PREFIX, platform $OS/$ARCH"
run mkdir -p "$PREFIX/models" "$PREFIX/runtime" "$BIN_DIR"

# 1. repo (idempotent: clone once, then fast-forward only)
if [ -d "$PREFIX/repo/.git" ]; then
  if [ "$SELECT_BRANCH" = 1 ]; then
    if [ "$DRY" = 1 ]; then
      say "[dry-run] would switch $PREFIX/repo to track origin/$BRANCH and fast-forward only"
    else
      git -C "$PREFIX/repo" fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" ||
        die "could not fetch origin/$BRANCH"
      if git -C "$PREFIX/repo" show-ref --verify --quiet "refs/heads/$BRANCH"; then
        run git -C "$PREFIX/repo" switch "$BRANCH"
      else
        run git -C "$PREFIX/repo" switch --track -c "$BRANCH" "origin/$BRANCH"
      fi
      run git -C "$PREFIX/repo" branch --set-upstream-to="origin/$BRANCH" "$BRANCH"
      run git -C "$PREFIX/repo" merge --ff-only "origin/$BRANCH" ||
        die "repo branch $BRANCH could not be fast-forwarded; local changes were preserved"
    fi
  else
    run git -C "$PREFIX/repo" pull --ff-only -q || say "warning: repo not fast-forwardable; left as is"
  fi
else
  run git clone -q --branch "$BRANCH" "$REPO_URL" "$PREFIX/repo"
fi

# Licenses before anything else is downloaded (docs/licenses.md).
if [ "$DRY" = 1 ]; then
  say "[dry-run] would show the license review: python3 $PREFIX/repo/scripts/licenses.py gate"
elif [ "$UNINSTALL" != 1 ]; then
  python3 "$PREFIX/repo/scripts/licenses.py" gate || die "licenses not accepted; nothing else was downloaded. Review: python3 $PREFIX/repo/scripts/licenses.py review (or re-run with --yes, plus --accept-unknown for unknown licenses)"
fi
# Every pinned part to its pin, together (scripts/sync_pins.py); again after each later git pull.
if [ "$DRY" = 1 ]; then
  [ -f "$PREFIX/repo/scripts/sync_pins.py" ] && python3 "$PREFIX/repo/scripts/sync_pins.py" --dry-run --root "$PREFIX/repo" || say "[dry-run] would sync the pinned parts (scripts/sync_pins.py)"
elif [ "$UNINSTALL" != 1 ] && [ -f "$PREFIX/repo/scripts/sync_pins.py" ]; then
  python3 "$PREFIX/repo/scripts/sync_pins.py" --root "$PREFIX/repo" || die "the pinned parts could not be synced (see above)"
  python3 "$PREFIX/repo/scripts/sync_pins.py" --root "$PREFIX/repo" --install-hooks || true
fi

# miryam's Intel iGPU is Vulkan. Build llama.cpp on miryam itself with GPU=vulkan.
_lin_auto=$(CDPATH='' cd -- "$(dirname -- "$0")/../lib" 2>/dev/null && pwd || true)
# shellcheck disable=SC1091
[ -f "$_lin_auto/auto-install.sh" ] && . "$_lin_auto/auto-install.sh"
_familia_miryam_vulkan() {
  if type familia_miryam_vulkan >/dev/null 2>&1; then
    familia_miryam_vulkan "$PREFIX/repo"
  else
    _mh=$(hostname 2>/dev/null || true)
    _mh=${_mh%%.*}
    [ "$_mh" = miryam ] || [ "${FAMILIA_HOST:-}" = miryam ]
  fi
}
if [ "$RUNTIME" = 1 ] && [ "$(uname -s)" = Linux ] && _familia_miryam_vulkan; then
  _src=""
  for _c in "$PREFIX/repo/code-bootstraps-llama.cpp" "$PREFIX/src/code-bootstraps-llama.cpp" "$PREFIX/code-bootstraps-llama.cpp"; do
    [ -f "$_c/scripts/build-linux.sh" ] && { _src=$_c; break; }
  done
  if [ -n "$_src" ]; then
    _gpu=${FAMILIA_BACKEND:-${GPU:-vulkan}}
    [ "$_gpu" = auto ] && _gpu=vulkan
    say "miryam: building llama.cpp natively with GPU=$_gpu"
    if [ "$DRY" = 1 ]; then
      say "[dry-run] GPU=$_gpu BUILD=1 sh $_src/scripts/build-linux.sh"
    else
      (
        cd "$_src"
        FAMILIA_BACKEND="$_gpu" GPU="$_gpu" BUILD=1 sh scripts/build-linux.sh
      ) || die "miryam llama.cpp GPU=$_gpu build failed"
      . "$_src/config/llama-pin.env"
      _bdir="$_src/build-linux-$(uname -m)-${_gpu}-$LLAMA_TAG"
      [ -x "$_bdir/bin/llama-server" ] || die "miryam GPU build did not produce $_bdir/bin/llama-server"
      if [ "$_gpu" = vulkan ]; then
        ls "$_bdir"/bin/libggml-vulkan.so* >/dev/null 2>&1 || \
          LD_LIBRARY_PATH="$_bdir/bin${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" "$_bdir/bin/llama-server" --list-devices 2>&1 | grep -qi vulkan || \
          die "miryam llama.cpp build has no Vulkan backend"
      fi
      mkdir -p "$BIN_DIR" "$PREFIX/runtime/current"
      ln -sfn "$_bdir/bin/llama-server" "$BIN_DIR/llama-server"
      ln -sfn "$_bdir/bin/llama-server" "$PREFIX/runtime/current/llama-server"
    fi
    RUNTIME=0
  else
    ASSET_RE='bin-ubuntu-vulkan-x64\.(tar\.gz|zip)$'
    say "miryam: no llama.cpp source checkout; selecting the Vulkan runtime asset"
  fi
fi

# 2. llama.cpp runtime, sha256 verified against the release API digest
if [ "$RUNTIME" = 1 ] && [ "$CHANNEL" = stable ] && [ "$BUILD_SET" = 0 ]; then
  if [ -f "$PREFIX/repo/scripts/channel.py" ]; then
    BUILD=$(python3 "$PREFIX/repo/scripts/channel.py" resolve llama.cpp --asset-re "$ASSET_RE") ||
      die "stable channel: could not resolve a llama.cpp build (pass --build bNNNN to choose one)"
    case "$BUILD" in b[0-9]*) case "$BUILD" in *[!b0-9]*) die "stable channel: unexpected build name" ;; esac ;;
      *) die "stable channel: unexpected build name" ;; esac
    say "stable channel ($STABLE_DAYS days): llama.cpp $BUILD"
  elif [ "$DRY" = 1 ]; then
    say "[dry-run] would resolve the stable llama.cpp build: python3 scripts/channel.py resolve llama.cpp"
  else
    die "stable channel needs scripts/channel.py in $PREFIX/repo"
  fi
fi
if [ "$RUNTIME" = 1 ]; then
  if [ "$BUILD" = latest ]; then URL="$API?per_page=30"; else URL="$API/tags/$BUILD"; fi
  say "querying $URL"
  JSON=$(curl -fsSL -H 'Accept: application/vnd.github+json' "$URL") || die "release API query failed"
  SEL=$(printf '%s' "$JSON" | ASSET_RE="$ASSET_RE" python3 -c '
import json, os, re, sys
j = json.load(sys.stdin)
for r in (j if isinstance(j, list) else [j]):
    if not re.fullmatch(r"b[0-9]+", r.get("tag_name", "")):
        continue
    hit = [a for a in r.get("assets", []) if re.search(os.environ["ASSET_RE"], a["name"])]
    if hit:
        a = hit[0]; d = a.get("digest") or ""
        print(r["tag_name"], a["name"], a["browser_download_url"], d.split(":", 1)[1] if d.startswith("sha256:") else "")
        break
')
  [ -n "$SEL" ] || die "no asset matching $ASSET_RE in release"
  # shellcheck disable=SC2086 # intentional split of four space-free fields
  set -- $SEL
  TAG=$1; ANAME=$2; AURL=$3; SHA=${4:-}
  [ -n "$SHA" ] || die "release API published no sha256 digest for $ANAME; refusing unverified download"
  DEST="$PREFIX/runtime/$TAG"
  if [ -x "$DEST/llama-server" ] || [ -x "$DEST/build/bin/llama-server" ]; then
    say "runtime $TAG already installed"
  elif [ "$DRY" = 1 ]; then
    say "[dry-run] download $AURL, verify sha256 $SHA, extract to $DEST"
  else
    TMP=$(umask 077; mktemp -d "${TMPDIR:-/tmp}/grz.XXXXXX") || die "mktemp failed"
    trap 'rm -rf -- "$TMP"' EXIT; trap 'exit 130' INT HUP TERM
    curl -fL --retry 3 -o "$TMP/$ANAME" "$AURL"
    if command -v sha256sum >/dev/null 2>&1; then GOT=$(sha256sum "$TMP/$ANAME" | cut -d' ' -f1)
    else GOT=$(shasum -a 256 "$TMP/$ANAME" | cut -d' ' -f1); fi
    [ "$GOT" = "$SHA" ] || die "sha256 mismatch for $ANAME: got $GOT want $SHA"
    say "sha256 ok ($SHA)"
    mkdir -p "$DEST"
    case "$ANAME" in
      *.zip) command -v unzip >/dev/null 2>&1 || die "unzip required for $ANAME"; unzip -q -o "$TMP/$ANAME" -d "$DEST" ;;
      *) tar -xzf "$TMP/$ANAME" -C "$DEST" ;;
    esac
    # flatten a single top-level directory so llama-server sits at $DEST or $DEST/build/bin
    S=$(find "$DEST" -name llama-server -type f | head -n 1)
    [ -n "$S" ] || die "llama-server not found in $ANAME"
    D=$(dirname "$S"); [ "$D" = "$DEST" ] || ln -sfn "$S" "$DEST/llama-server"
  fi
  run ln -sfn "$TAG" "$PREFIX/runtime/current"
fi

# 3. measured host entry (never guessed) + graph validation
REPO="$PREFIX/repo"
if [ "$DRY" = 1 ] && [ ! -d "$REPO" ]; then
  resolve_host_name "$REPO"
  say "[dry-run] measure host $NAME into $REPO/graph.yaml"
else
  MFLAGS=""; [ "$DRY" = 1 ] && MFLAGS=--dry-run
  KIND=laptop; [ -d /sys/class/power_supply/BAT0 ] || KIND=desktop
  resolve_host_name "$REPO"
  python3 "$REPO/scripts/host_measure.py" --name "$NAME" --kind "$KIND" --graph "$REPO/graph.yaml" $MFLAGS $FORCE_HOST
  if [ "$DRY" != 1 ]; then
    python3 "$REPO/scripts/hostname_pin.py" set "$NAME" || say "warning: could not write hostname pin"
  fi
  # numpy (LittleBit runtime): the spec depends only on the x86-64 level (scripts/cpu_level.py).
  # pre-v2 x86 tries our cpu-baseline=none wheel first when one matches this Python, then numpy<2.4.
  NPCANDS=$(python3 "$REPO/scripts/cpu_level.py" --numpy-candidates 2>/dev/null || echo numpy)
  if ! python3 -c 'import numpy' 2>/dev/null; then
    NPOK=0; for NPSPEC in $NPCANDS; do python3 -m pip install --user --quiet "$NPSPEC" 2>/dev/null && python3 -c 'import numpy' 2>/dev/null && { NPOK=1; break; }; done
    [ "$NPOK" = 1 ] || say "note: numpy not installed (optional; pip install --user '$NPSPEC')"
  fi
  if python3 -c 'import yaml' 2>/dev/null; then
    python3 "$REPO/scripts/validate_graph.py" --no-files --graph "$REPO/graph.yaml" || say "warning: graph validation reported problems (see above)"
  fi
fi
# shellcheck disable=SC1091
# Standalone download (curl ... install/linux/install.sh): no install/lib beside
# the script, so use the checkout that was just cloned or updated.
_node_lib="$SCRIPT_DIR/../lib"
[ -f "$_node_lib/call-oneshot.sh" ] || _node_lib="$REPO/install/lib"
. "$_node_lib/call-oneshot.sh"
call_oneshot "$DRY" "$_node_lib/oneshot.sh" "$REPO/install/lib/oneshot.sh" || die "one-shot graph step failed"
# shellcheck disable=SC1091
[ -f "$_node_lib/auto-install.sh" ] && . "$_node_lib/auto-install.sh"
if [ "$DRY" != 1 ] && type familia_generate_host_graph >/dev/null 2>&1; then
  familia_generate_host_graph_checked "$REPO" "$NAME" say || die "private host graph generation failed"
fi

# 4. launcher + optional systemd --user unit (not enabled until a model is set)
# F-10: an API key is required on every bind, loopback included (other local users/processes
# can reach 127.0.0.1). Generate a 0600 key once, written with printf '%s' (no newline).
FAMILIA_KEY_DEFAULT="$HOME/.config/familia/api.key"
if [ "$DRY" = 1 ]; then say "[dry-run] generate $FAMILIA_KEY_DEFAULT (0600) if missing"
elif [ ! -e "$FAMILIA_KEY_DEFAULT" ] && [ ! -L "$FAMILIA_KEY_DEFAULT" ]; then
  if ! { ( umask 077; mkdir -p "$HOME/.config/familia" && _k=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n') && printf '%s' "$_k" > "$FAMILIA_KEY_DEFAULT.tmp.$$" ) \
    && chmod 600 "$FAMILIA_KEY_DEFAULT.tmp.$$" && mv -f "$FAMILIA_KEY_DEFAULT.tmp.$$" "$FAMILIA_KEY_DEFAULT"; }; then
    die "could not generate $FAMILIA_KEY_DEFAULT"
  fi
  say "generated API key $FAMILIA_KEY_DEFAULT (0600); clients send Authorization: Bearer <key>"
fi
LAUNCH="$BIN_DIR/familia-start"
if [ "$DRY" = 1 ]; then say "[dry-run] write $LAUNCH"
else
  cat > "$LAUNCH" <<EOS
#!/bin/sh
# generated by familia install/linux/install.sh
B="$PREFIX/runtime/current/llama-server"; [ -x "\$B" ] || B="$PREFIX/runtime/current/build/bin/llama-server"
# Default: the host graph is the input. Model, port, tools grant, UI config and API key come from it
# (scripts/start_graph.py, same path as every graph host); nothing is set by hand. Fail-closed roles,
# graph opt-outs, loopback-only tools and the key requirement are enforced there.
# FAMILIA_MODEL is an optional one-off override (a bare llama-server on that model), never required.
if [ -z "\${FAMILIA_MODEL:-}" ]; then
  [ "\$#" -eq 0 ] && [ -z "\${FAMILIA_EXTRA:-}" ] || { echo "familia-start: graph mode takes no extra arguments; set them on the graph node (or set FAMILIA_MODEL for a one-off server)" >&2; exit 2; }
  _R="$PREFIX/repo"; _O="\${XDG_CONFIG_HOME:-\$HOME/.config}/familia/generated"
  [ -f "\$_R/scripts/start_graph.py" ] || { echo "familia-start: \$_R/scripts/start_graph.py missing; re-run install.sh" >&2; exit 2; }
  _s=\$(python3 "\$_R/install/lib/host-graph.py" --repo "\$_R" --bin "\$B" --out "\$_O") || { echo "familia-start: could not write the host graph (needs python3 with PyYAML); re-run install.sh" >&2; exit 2; }
  FAMILIA_GENERATED_DIR="\$_O"; export FAMILIA_GENERATED_DIR
  exec python3 "\$_R/scripts/start_graph.py" --graph "\$_O/graph-\$_s.yaml" --host "\$_s"
fi
echo "familia-start: deprecated: FAMILIA_MODEL builds a llama-server command line outside scripts/start_graph.py; removed in 0.7.0. Unset FAMILIA_MODEL to start from the host graph." >&2
M="\$FAMILIA_MODEL"; [ -f "\$M" ] || M="$PREFIX/models/\$FAMILIA_MODEL"
echo "familia-start: logs: this terminal (stdout/stderr; under systemd: journalctl --user -u familia-node)" >&2
# F-6 + Boundary Reviewer items: FAMILIA_EXTRA (whitespace-split) and the launcher's own argv ("\$@") are checked
# token by token. If any token would override bind, port, auth, TLS or a path
# (--host* --port* --api-key* --ssl* --path*) the whole launch is refused, never stripped.
# set -f is turned on here and deliberately LEFT ON for the rest of the launcher: the exec
# below expands \${FAMILIA_EXTRA} unquoted and must not glob. Nothing after this relies on globbing.
# The launcher's own arguments are passed to llama-server exactly ("\$@", after the key, before
# FAMILIA_EXTRA), once they pass the same check (#279 routing-extra-args).
familia_extra_check() {
  set -f
  for _t in \${FAMILIA_EXTRA:-} "\$@"; do
    case "\$_t" in
      --host*|--port*|--api-key*|--ssl*|--path*) echo "familia-start: token \$_t (FAMILIA_EXTRA or argv) would override bind/port/auth/TLS/path; refusing" >&2; exit 2 ;;
    esac
  done
}
# BEGIN familia-linux-key (extracted by tests/test_linux_launcher_key.py)
# Canonical store is instances/<port>/api-keys (#419). ~/.config/familia/api.key and
# ~/code-bootstraps-llama.cpp/.secrets/api-keys are copied in on first start only.
_familia_publish_instance() { # token dest source
  _tok=\$1; _dest=\$2; _src=\$3
  [ -L "\$_dest" ] && { echo "familia-start: \$_dest is a symlink; refusing" >&2; exit 2; }
  _dir=\$(dirname "\$_dest")
  ( umask 077; mkdir -p "\$_dir" ) || { echo "familia-start: cannot create \$_dir; refusing" >&2; exit 2; }
  _tmp="\$_dir/.api-keys.\$\$"
  rm -f "\$_tmp"
  ( umask 077; set -C; printf '%s\n' "# llama-server API key(s), one per line" "\$_tok" > "\$_tmp" ) || {
    echo "familia-start: cannot write \$_tmp; refusing" >&2; exit 2; }
  chmod 600 "\$_tmp" || { rm -f "\$_tmp"; echo "familia-start: cannot chmod \$_tmp; refusing" >&2; exit 2; }
  _published=0
  if [ -e "\$_dest" ] || [ -L "\$_dest" ]; then
    rm -f "\$_tmp"
  elif ln "\$_tmp" "\$_dest" 2>/dev/null; then
    rm -f "\$_tmp"; _published=1
  elif [ -e "\$_dest" ] || [ -L "\$_dest" ]; then
    rm -f "\$_tmp"
  elif mv "\$_tmp" "\$_dest" 2>/dev/null; then
    chmod 600 "\$_dest" || { echo "familia-start: cannot chmod \$_dest; refusing" >&2; exit 2; }
    _published=1
  else
    rm -f "\$_tmp"
    echo "familia-start: cannot publish \$_dest; refusing" >&2
    exit 2
  fi
  [ -L "\$_dest" ] && { echo "familia-start: \$_dest is a symlink; refusing" >&2; exit 2; }
  if [ "\$_published" -eq 1 ]; then
    echo "familia-start: migrated API key from \$_src into \$_dest (#419). \$_src is a migration source only and is not used for lookup." >&2
  fi
}
_familia_strict_key() { # one-token file (no CR/LF/whitespace). sets FAMILIA_KF
  KF=\$1; FAMILIA_KF=""
  [ -e "\$KF" ] || [ -L "\$KF" ] || { echo "familia-start: API key file \$KF missing; a key is required on every bind (loopback included); re-run install or set FAMILIA_API_KEY_FILE to a 0600 key file" >&2; exit 2; }
  [ -L "\$KF" ] && { echo "familia-start: \$KF is a symlink; refusing" >&2; exit 2; }
  _r=\$(realpath -e -- "\$KF" 2>/dev/null) || { echo "familia-start: \$KF does not resolve; refusing" >&2; exit 2; }
  KF="\$_r"
  [ -f "\$KF" ] || { echo "familia-start: \$KF is not a regular file" >&2; exit 2; }
  case "\$(stat -c %a "\$KF" 2>/dev/null)" in 600|400) ;; *) echo "familia-start: \$KF must be mode 0600" >&2; exit 2 ;; esac
  [ "\$(stat -c %u "\$KF" 2>/dev/null)" = "\$(id -u)" ] || { echo "familia-start: \$KF is not owned by you" >&2; exit 2; }
  _all=\$(wc -c < "\$KF"); _tok=\$(tr -d '[:space:]' < "\$KF" | wc -c)
  [ "\$_tok" -gt 0 ] || { echo "familia-start: \$KF is empty; refusing" >&2; exit 2; }
  [ "\$_all" -eq "\$_tok" ] || { echo "familia-start: \$KF contains CR/LF/whitespace (write it with printf '%s'); refusing" >&2; exit 2; }
  FAMILIA_KF="\$KF"
}
_familia_instance_key() { # canonical file: '#' comments and LF are allowed; a key line is not
  KF=\$1; FAMILIA_KF=""
  [ -e "\$KF" ] || [ -L "\$KF" ] || { echo "familia-start: API key file \$KF missing; a key is required on every bind (loopback included); re-run install or set FAMILIA_API_KEY_FILE to a 0600 key file" >&2; exit 2; }
  [ -L "\$KF" ] && { echo "familia-start: \$KF is a symlink; refusing" >&2; exit 2; }
  _r=\$(realpath -e -- "\$KF" 2>/dev/null) || { echo "familia-start: \$KF does not resolve; refusing" >&2; exit 2; }
  KF="\$_r"
  [ -f "\$KF" ] || { echo "familia-start: \$KF is not a regular file" >&2; exit 2; }
  case "\$(stat -c %a "\$KF" 2>/dev/null)" in 600|400) ;; *) echo "familia-start: \$KF must be mode 0600" >&2; exit 2 ;; esac
  [ "\$(stat -c %u "\$KF" 2>/dev/null)" = "\$(id -u)" ] || { echo "familia-start: \$KF is not owned by you" >&2; exit 2; }
  _all=\$(wc -c < "\$KF"); _nocr=\$(tr -d "\$(printf '\r')" < "\$KF" | wc -c)
  [ "\$_all" -eq "\$_nocr" ] || { echo "familia-start: \$KF contains CR/LF/whitespace (write it with printf '%s'); refusing" >&2; exit 2; }
  _ok=0; _tok=""
  while IFS= read -r _line || [ -n "\$_line" ]; do
    case "\$_line" in
      ''|'#'*) continue ;;
      *[[:space:]]*|*,*) echo "familia-start: \$KF contains CR/LF/whitespace (write it with printf '%s'); refusing" >&2; exit 2 ;;
    esac
    _ok=1; _tok=\$_line
  done < "\$KF"
  [ "\$_ok" -eq 1 ] || { echo "familia-start: \$KF is empty; refusing" >&2; exit 2; }
  FAMILIA_KF="\$KF"
}
familia_key_args() { # F-10: key on every bind, loopback included. The server gets the instance file.
  _port="\${FAMILIA_PORT:-9941}"
  case "\$_port" in
    *[!0-9]*) echo "familia-start: FAMILIA_PORT must be a number; refusing" >&2; exit 2 ;;
  esac
  if [ "\$_port" -lt 1 ] || [ "\$_port" -gt 65535 ]; then
    echo "familia-start: FAMILIA_PORT must be 1-65535; refusing" >&2; exit 2
  fi
  _base="\${XDG_CONFIG_HOME:-\$HOME/.config}"
  _inst="\$_base/familia/instances/\$_port/api-keys"
  _legacy="\$HOME/.config/familia/api.key"
  FAMILIA_KF=""
  if [ -n "\${FAMILIA_API_KEY_FILE:-}" ]; then
    _familia_strict_key "\$FAMILIA_API_KEY_FILE"
    if [ -n "\${XDG_CONFIG_HOME:-\${HOME:-}}" ] && [ ! -e "\$_inst" ] && [ ! -L "\$_inst" ]; then
      _tok=\$(tr -d '[:space:]' < "\$FAMILIA_KF")
      _familia_publish_instance "\$_tok" "\$_inst" "\$FAMILIA_KF"
    fi
    return 0
  fi
  if [ -e "\$_inst" ] || [ -L "\$_inst" ]; then
    _familia_instance_key "\$_inst"
    return 0
  fi
  if [ -e "\$_legacy" ] || [ -L "\$_legacy" ]; then
    _familia_strict_key "\$_legacy"
    _src=\$FAMILIA_KF
    _tok=\$(tr -d '[:space:]' < "\$_src")
    _familia_publish_instance "\$_tok" "\$_inst" "\$_src"
    _familia_instance_key "\$_inst"
    return 0
  fi
  _xdgleg="\$_base/familia/api.key"
  if [ "\$_xdgleg" != "\$_legacy" ] && { [ -e "\$_xdgleg" ] || [ -L "\$_xdgleg" ]; }; then
    _familia_strict_key "\$_xdgleg"
    _src=\$FAMILIA_KF
    _tok=\$(tr -d '[:space:]' < "\$_src")
    _familia_publish_instance "\$_tok" "\$_inst" "\$_src"
    _familia_instance_key "\$_inst"
    return 0
  fi
  _sec="\${HOME:-}/code-bootstraps-llama.cpp/.secrets/api-keys"
  if [ -n "\${HOME:-}" ] && { [ -e "\$_sec" ] || [ -L "\$_sec" ]; }; then
    _familia_instance_key "\$_sec"
    _src=\$FAMILIA_KF
    _tok=""
    while IFS= read -r _line || [ -n "\$_line" ]; do
      case "\$_line" in ''|'#'*) continue ;; esac
      _tok=\$_line; break
    done < "\$_src"
    _familia_publish_instance "\$_tok" "\$_inst" "\$_src"
    _familia_instance_key "\$_inst"
    return 0
  fi
  echo "familia-start: API key file \$_legacy missing; a key is required on every bind (loopback included); re-run install or set FAMILIA_API_KEY_FILE to a 0600 key file" >&2
  exit 2
}
# llama-server also reads LLAMA_API_KEY, LLAMA_ARG_API_KEY_FILE and every LLAMA_ARG_*.
familia_env_scrub() {
  unset LLAMA_API_KEY LLAMA_ARG_API_KEY_FILE
  for _v in \$(env | sed -n 's/^\(LLAMA_ARG_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "\$_v"; done
}
# END familia-linux-key
familia_extra_check "\$@"
familia_key_args
familia_env_scrub
[ -n "\$FAMILIA_KF" ] || { echo "familia-start: no API key; refusing" >&2; exit 2; }
# F-9: llama-server --host takes a bare IPv6 address: [::1] -> ::1.
H="\${FAMILIA_BIND:-127.0.0.1}"; [ "\$H" = '[::1]' ] && H=::1
# Same rule as graph_types server_tools: llama.cpp --tools is host-exec, so FAMILIA_EXTRA/argv
# may enable it only on a loopback bind (Boundary Reviewer, #541).
familia_tools_check() {
  _h="\$1"; shift
  case "\$_h" in 127.0.0.1|localhost|::1) return 0 ;; esac
  for _t in \${FAMILIA_EXTRA:-} "\$@"; do
    case "\$_t" in --tools*) echo "familia-start: --tools (host-exec) is allowed only on a loopback bind; refusing" >&2; exit 2 ;; esac
  done
}
familia_tools_check "\$H" "\$@"
# #630: reapply a saved --tools value after a crash, a systemd restart, or a
# hand-start that omits the flag. --tools none clears the save. A missing
# script keeps the old one-shot behavior. decide uses the same bind allowlist
# as familia_tools_check (127.0.0.1, ::1, localhost). Windows start.bat skips
# this hook.
_tp="$PREFIX/repo/scripts/tools_persist.py"
if [ -f "\$_tp" ]; then
  _act=\$(python3 "\$_tp" decide --bind "\$H" --port "\${FAMILIA_PORT:-9941}" -- "\$@" \${FAMILIA_EXTRA:-}) || exit \$?
  case "\$_act" in
    keep) ;;
    append\ *)
      set -- "\$@" --tools "\${_act#append }"
      ;;
    clear)
      set -- "\$@" \${FAMILIA_EXTRA:-}
      _n=\$#
      _skip=0
      for _t do
        set -- "\$@" "\$_t"
      done
      shift \$_n
      for _t do
        if [ "\$_skip" = 1 ]; then _skip=0; shift; continue; fi
        case \$_t in
          --tools) _skip=1; shift; continue ;;
          --tools=*) shift; continue ;;
        esac
        set -- "\$@" "\$_t"
        shift
      done
      FAMILIA_EXTRA=
      ;;
    *)
      echo "familia-start: tools persistence returned \${_act:-nothing}; refusing" >&2
      exit 2
      ;;
  esac
fi
# One-shot tier args (context and sampler). MoE flags are not stored here.
_oa="\$HOME/.config/familia/llama.args"
if [ -f "\$_oa" ]; then
  while IFS= read -r _line || [ -n "\$_line" ]; do
    case "\$_line" in '') continue ;; esac
    set -- "\$@" "\$_line"
  done < "\$_oa"
fi
# Llama Chat Enable MCP defaults on when this loopback launch carries a tools grant.
case "\$H" in
  127.0.0.1|localhost|::1)
    _mcp=0
    _skip=0
    for _t in "\$@" \${FAMILIA_EXTRA:-}; do
      if [ "\$_skip" = 1 ]; then _skip=0; continue; fi
      case "\$_t" in
        --tools) _skip=1; _mcp=1 ;;
        --tools=none|--tools=) ;;
        --tools=*) _mcp=1 ;;
      esac
    done
    if [ "\$_mcp" = 1 ]; then
      set -- "\$@" --ui-agent
      _uk=\$(grep -v '^#' "\${FAMILIA_KF:-/nonexistent}" 2>/dev/null | tail -n 1)
      if [ -n "\$_uk" ]; then
        _uc="\$(dirname "\$FAMILIA_KF")/llama-chat.json"
        ( umask 077; printf '{"enableMcp":true,"apiKey":"%s"}\n' "\$_uk" > "\$_uc" ) && chmod 600 "\$_uc"
        set -- "\$@" --ui-config-file "\$_uc"
      else
        set -- "\$@" --ui-config '{"enableMcp":true}'
      fi
    fi
    ;;
esac
_th="$PREFIX/repo/install/lib/tools-hook.sh"
if [ -f "\$_th" ]; then
  # shellcheck disable=SC1090
  . "\$_th"
  familia_android_tools_hook "\$H" || true
fi
exec "\$B" -m "\$M" --host "\$H" --port "\${FAMILIA_PORT:-9941}" -c "\${FAMILIA_CTX:-4096}" --api-key-file "\$FAMILIA_KF" "\$@" \${FAMILIA_EXTRA:-}
EOS
  chmod +x "$LAUNCH"
fi
if [ "$SYSTEMD" = 1 ]; then
  if [ "$DRY" = 1 ]; then say "[dry-run] write $UNIT (not enabled)"
  else
    mkdir -p "$(dirname "$UNIT")"
    cat > "$UNIT" <<EOS
[Unit]
Description=familia llama-server node (user)
[Service]
EnvironmentFile=-%h/.config/familia/node.env
ExecStart=$LAUNCH
Restart=on-failure
MemoryHigh=80%
[Install]
WantedBy=default.target
EOS
    say "wrote $UNIT; then: systemctl --user enable --now familia-node (no model setting needed; it reads the host graph) (logs: journalctl --user -u familia-node)"
  fi
fi
# 5. `familia` on PATH: a 2-line shim in $BIN_DIR that runs $PREFIX/repo/familia (docs/install.md)
if [ "$NOPATH" = 1 ]; then say "--no-path: familia not put on PATH (later: sh $PREFIX/repo/scripts/install-cli.sh)"
elif [ -f "$PREFIX/repo/scripts/install-cli.sh" ]; then
  CF=""; [ "$DRY" = 1 ] && CF=--dry-run
  XDG_BIN_HOME=$BIN_DIR sh "$PREFIX/repo/scripts/install-cli.sh" $CF | sed 's/^/  /' >&2 || say "warning: could not put familia on PATH"
else say "[dry-run] put familia on PATH: sh $PREFIX/repo/scripts/install-cli.sh (shim $BIN_DIR/familia)"; fi
# Charm gum → user-local bin (no sudo). Soft-fail.
GUM_SH=$PREFIX/repo/scripts/install-gum.sh
if [ -f "$GUM_SH" ]; then
  if [ "$DRY" = 1 ]; then
    say "[dry-run] would ensure gum: sh $GUM_SH --dry-run"
  else
    GF=""; [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ] && GF=--yes
    # shellcheck disable=SC2086
    XDG_BIN_HOME=$BIN_DIR sh "$GUM_SH" $GF || say "warning: gum not installed; retry: sh $GUM_SH  (legacy: ./familia --legacy-menu)"
  fi
fi
# Storage roots (~/.config/familia/storage.yaml, scripts/storage.py): written once, never overwritten.
_st_repo="$REPO"
if [ -f "$_st_repo/scripts/storage.py" ]; then
  if [ "${DRY:-0}" = 1 ]; then
    python3 "$_st_repo/scripts/storage.py" setup --dry-run || true
  else
    python3 "$_st_repo/scripts/storage.py" setup || say "warning: storage setup did not finish; the default storage root is used"
  fi
fi

say "done. start with: familia-start (reads the host graph in ~/.config/familia/generated; FAMILIA_MODEL=x.gguf is an optional one-off override; loopback grants the full tool set unless FAMILIA_NODE_TYPE is decision, embed, diffusion, guardian, pentest, or defender)"
say "what now: run $PREFIX/repo/familia for the Charm/gum home (Talk to the protomodel). Quick start: $PREFIX/repo/QUICKSTART.md"
