#!/bin/sh
# familia unified installer: Linux, FreeBSD, macOS (Darwin), Android (Termux).
# Standard Base Prefix Layout: ~/brianreborn/familia-0.6.0 (symlink ~/brianreborn/familia)
# Usage: sh install/unix/install.sh [flags]
# Flags:
#   --prefix DIR       install root (default: ~/brianreborn/familia-0.6.0, or $INSTALL_PREFIX)
#   --dry-run, -n      print every action, change nothing
#   --yes, -y          accept license review without prompt; attests root; acknowledges contribution
#   --accept-unknown   also accept components whose license could not be found
#   --allow-root       attest running as root
#   --auto-deps        install missing OS packages after confirmation (AUTO_DEPS=1)
#   --uninstall        remove installed files (models kept unless --purge)
#   --purge            with --uninstall: also remove models
#   --name NAME        optional override for the host name in graph.yaml (default: the saved name, else a fresh <model-or-hostname>-<6hex>; never required)
#   --branch BRANCH    familia branch (default: current checkout branch, else main)
#   --build bNNNN      llama.cpp release tag (Linux/macOS pre-built; default b11539)
#   --no-runtime       skip llama.cpp download/build
#   --no-start         stop after setup; do not auto-start familia-start
#   --no-pgo           skip Python PGO compilation offer
#   --no-hermes        skip Hermes agent installation
#   --no-path          skip putting familia on PATH
#   --systemd          install systemd --user unit (Linux)
#   --no-wakelock      skip termux-wake-lock (Termux)
#   --sshd             install+start openssh key-auth (Termux)
#   --channel CH       release channel: bleeding|stable (default bleeding)
# Env: FAMILIA_START_GRAPH=yes starts the resolved graph after install (unless --no-start).
#   --stable-days N    stable channel soak days, 1..365 (default 30)
#   --force-host       replace existing host entry in graph.yaml
#
# No sudo/root required. User-space prefix layout in compliance with Unix FHS.
set -eu

umask 077

VERSION="0.6.0"
DEFAULT_PREFIX="$HOME/brianreborn/familia-$VERSION"
SYMLINK_PREFIX="$HOME/brianreborn/familia"

# Prefix: accept $INSTALL_PREFIX or $FAMILIA_PREFIX or default
PREFIX=${INSTALL_PREFIX:-${FAMILIA_PREFIX:-$DEFAULT_PREFIX}}
REPO_URL=${FAMILIA_REPO_URL:-${FEELD_REPO_URL:-https://github.com/brianreborn/familia.git}}
SOURCE_BRANCH=""
if [ -f "$0" ]; then
  SOURCE_ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/../.." 2>/dev/null && pwd || true)
  if [ -n "$SOURCE_ROOT" ] && git -C "$SOURCE_ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    SOURCE_BRANCH=$(git -C "$SOURCE_ROOT" branch --show-current 2>/dev/null || true)
  fi
fi
BRANCH=${FAMILIA_BRANCH:-${SOURCE_BRANCH:-}}
SELECT_BRANCH=0
{ [ -n "${FAMILIA_BRANCH:-}" ] || [ -n "$SOURCE_BRANCH" ]; } && SELECT_BRANCH=1
export SELECT_BRANCH

API=${FAMILIA_LLAMA_API:-https://api.github.com/repos/ggml-org/llama.cpp/releases}
DRY=0; UNINSTALL=0; PURGE=0; NAME=""; BUILD=${FAMILIA_LLAMA_BUILD:-b13171}
RUNTIME=1; PGO=1; HERMES=1; SYSTEMD=0; FORCE_HOST=""; NOPATH=0; WAKELOCK=1; SSHD=0; NO_START=0
AUTO_DEPS=${AUTO_DEPS:-0}
BUILD_SET=0; [ -n "${FAMILIA_LLAMA_BUILD:-}" ] && BUILD_SET=1
export BUILD_SET
CHANNEL=${FAMILIA_CHANNEL:-bleeding}; STABLE_DAYS=${FAMILIA_STABLE_DAYS:-30}

[ "${INSTALL_NO_START:-0}" = 1 ] && NO_START=1
[ "${INSTALL_NO_PATH:-0}" = 1 ] && NOPATH=1

say() { printf 'familia-unix: %s\n' "$*" >&2; }
die() { say "error: $*"; exit 1; }
run() { if [ "$DRY" = 1 ]; then say "[dry-run] $*"; else "$@"; fi; }

# Save the original arguments before parsing consumes them.
_fi_reexecuted=0
if [ "${FAMILIA_UNIX_INSTALLER_REEXEC:-}" = 1 ]; then
  _fi_reexecuted=1
fi
unset FAMILIA_UNIX_INSTALLER_REEXEC
# Saved installer arguments: begin
_fi_saved_args=
for _fi_arg do
  _fi_encoded=$(printf '%sX' "$_fi_arg" | od -An -v -t o1 | tr -d ' \n')
  _fi_saved_args="$_fi_saved_args$_fi_encoded:"
done

# Saved installer arguments: end

# Parse arguments
while [ $# -gt 0 ]; do
  case "$1" in
    --prefix) shift; [ -n "${1:-}" ] || die "--prefix needs a directory path"; PREFIX=$1 ;;
    --dry-run|-n) DRY=1 ;;
    --yes|-y)
      INSTALL_ACK=yes
      FAMILIA_ACCEPT_LICENSES=yes
      FAMILIA_ONESHOT_YES=1
      export INSTALL_ACK FAMILIA_ACCEPT_LICENSES FAMILIA_ONESHOT_YES
      FAMILIA_ALLOW_ROOT=${FAMILIA_ALLOW_ROOT:-yes}
      ;;
    --accept-unknown) FAMILIA_ACCEPT_UNKNOWN_LICENSES=yes; export FAMILIA_ACCEPT_UNKNOWN_LICENSES ;;
    --allow-root) FAMILIA_ALLOW_ROOT=yes ;;
    --auto-deps) AUTO_DEPS=1; export AUTO_DEPS ;;
    --uninstall) UNINSTALL=1 ;;
    --purge) PURGE=1 ;;
    --name) shift; NAME=${1:-} ;;
    --branch) shift; [ -n "${1:-}" ] || die "--branch needs a branch name"; BRANCH=$1; SELECT_BRANCH=1 ;;
    --build) shift; BUILD=${1:-}; BUILD_SET=1 ;;
    --no-runtime) RUNTIME=0 ;;
    --no-start) NO_START=1 ;;
    --no-pgo) PGO=0 ;;
    --no-hermes) HERMES=0 ;;
    --no-path) NOPATH=1 ;;
    --systemd) SYSTEMD=1 ;;
    --no-wakelock) WAKELOCK=0 ;;
    --sshd) SSHD=1 ;;
    --channel) shift; CHANNEL=${1:-} ;;
    --stable-days) shift; STABLE_DAYS=${1:-} ;;
    --force-host) FORCE_HOST=--force ;;
    -h|--help)
      sed -n '2,28p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *) die "unknown flag: $1 (see --help)" ;;
  esac
  shift
done

# Dry-run early exit preview
if [ "$DRY" = 1 ]; then
  say "[dry-run] release channel $CHANNEL (stable window $STABLE_DAYS days)"
  say "[dry-run] install target prefix: $PREFIX${BRANCH:+ on branch $BRANCH}"
  say "[dry-run] would install preliminary stock if missing: sh install/deps.sh --install (git/curl/python3/...)"
  say "[dry-run] would ensure Charm gum in ~/.local/bin: sh scripts/install-gum.sh --dry-run"
  say "[dry-run] would show license review (scripts/licenses.py gate)"
  say "[dry-run] would download/build inference runtime (llama.cpp) if enabled"
  if [ "$(uname -s 2>/dev/null || echo unknown)" = FreeBSD ] && [ "$RUNTIME" = 1 ]; then
    _fb=${FAMILIA_BACKEND:-${GPU:-auto}}
    [ "$_fb" = off ] && _fb=cpu
    say "[dry-run] FreeBSD runtime source build uses FAMILIA_BACKEND=$_fb even with --no-start"
  fi
  say "[dry-run] would setup Hermes agent and measure host into graph.yaml"
  [ "$NOPATH" = 1 ] || say "[dry-run] would put familia on PATH: sh scripts/install-cli.sh"
  if [ "$NO_START" != 1 ]; then
    if [ "${FAMILIA_START_GRAPH:-}" = yes ]; then
      say "[dry-run] would start the resolved host graph after install"
    else
      say "[dry-run] would start: $PREFIX/bin/familia-start"
    fi
  fi
  _unix_lib=$(CDPATH='' cd -- "$(dirname -- "$0")/../lib" 2>/dev/null && pwd || true)  # absent when downloaded standalone
  # shellcheck disable=SC1091
  [ -f "$_unix_lib/call-oneshot.sh" ] || _unix_lib="$PREFIX/src/familia/install/lib"  # standalone download
  [ -f "$_unix_lib/call-oneshot.sh" ] || _unix_lib="$PREFIX/install/lib"
  . "$_unix_lib/call-oneshot.sh"
  call_oneshot 1 "$_unix_lib/oneshot.sh" || die "one-shot graph step failed"
  exit 0
fi

# Platform detection
PLATFORM="unknown"
if [ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux/files/usr ]; then
  PLATFORM="termux"
else
  UNAME_S=$(uname -s 2>/dev/null || echo unknown)
  case "$UNAME_S" in
    Linux) PLATFORM="linux" ;;
    Darwin) PLATFORM="macos" ;;
    FreeBSD) PLATFORM="freebsd" ;;
    *) die "unsupported operating system: $UNAME_S" ;;
  esac
fi

ARCH=$(uname -m 2>/dev/null || echo unknown)
say "detected platform: $PLATFORM ($ARCH)"

# Validate release channel
case "$CHANNEL" in bleeding|stable) ;; *) die "invalid --channel (use bleeding or stable)" ;; esac
case "$STABLE_DAYS" in ''|*[!0-9]*|0*|????*) die "invalid --stable-days (an integer 1..365)" ;; esac
[ "$STABLE_DAYS" -le 365 ] || die "invalid --stable-days (an integer 1..365)"
FAMILIA_CHANNEL=$CHANNEL; FAMILIA_STABLE_DAYS=$STABLE_DAYS; export FAMILIA_CHANNEL FAMILIA_STABLE_DAYS

# Root check
if [ "$(id -u 2>/dev/null || echo 1)" = 0 ] && [ "$PLATFORM" != "termux" ]; then
  say "warning: running as root is not recommended; this installer targets user-space ($PREFIX)"
  case "${FAMILIA_ALLOW_ROOT:-}" in
    [Yy][Ee][Ss]) say "continuing as root (FAMILIA_ALLOW_ROOT=yes)" ;;
    *)
      if [ "$_fi_reexecuted" = 1 ]; then
        say "continuing as root"
      elif [ -t 0 ]; then
        printf 'Type yes to continue as root: ' >&2
        ans=""; read -r ans || ans=""
        case "$ans" in [Yy][Ee][Ss]) say "continuing as root" ;; *) die "not confirmed; aborting" ;; esac
      else
        die "running as root needs an attestation (--allow-root, --yes, or FAMILIA_ALLOW_ROOT=yes)"
      fi ;;
  esac
fi

# Contribution acknowledgement (non-blocking if INSTALL_ACK=yes or --yes)
ack_notice() {
  # Preserve the acknowledgement from the first invocation without changing its environment.
  [ "$_fi_reexecuted" = 1 ] && return 0
  case "${INSTALL_ACK:-}" in
    yes) return 0 ;;
    no) die "not acknowledged" ;;
  esac
  if [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ]; then
    return 0
  fi
  say "This product includes software developed by Brian Fundakowski Feldman."
  say "If this is useful, a contribution toward rent, groceries, or keeping the lights on is welcome."
  if [ ! -r /dev/tty ]; then
    die "type yes on a terminal, or set INSTALL_ACK=yes (or pass --yes)"
  fi
  printf 'familia-unix: type yes to continue: ' >&2
  read -r ans < /dev/tty || die "no acknowledgement"
  case "$ans" in
    yes|y) ;;
    *) die "not acknowledged" ;;
  esac
}
ack_notice

# Directory layout paths under $PREFIX
BIN_DIR="$PREFIX/bin"
LIB_DIR="$PREFIX/lib"
LIBEXEC_DIR="$PREFIX/libexec/familia"
SHARE_DIR="$PREFIX/share/familia"
SKILLS_DIR="$SHARE_DIR/skills"
MODELS_DIR="$SHARE_DIR/models"
ETC_DIR="$PREFIX/etc/familia"
SRC_DIR="$PREFIX/src"
REPO_DIR="$SRC_DIR/familia"
# If installing directly into a cloned repo target (e.g. bootstrap test), use $PREFIX directly
if [ -d "$PREFIX/.git" ]; then
  REPO_DIR="$PREFIX"
fi
HERMES_DIR="$SRC_DIR/hermes-agent"
KEY_FILE="$ETC_DIR/api.key"
LAUNCHER="$BIN_DIR/familia-start"

# Supervision unit targets
SYSTEMD_UNIT="$HOME/.config/systemd/user/familia-node.service"
MACOS_PLIST="$HOME/Library/LaunchAgents/com.brianreborn.familia-node.plist"
TERMUX_BOOT_DIR="$HOME/.termux/boot"
TERMUX_BOOT_SCRIPT="$TERMUX_BOOT_DIR/familia-node.sh"

# Handle uninstall
if [ "$UNINSTALL" = 1 ]; then
  say "uninstalling from $PREFIX..."
  if [ "$PLATFORM" = "linux" ] && [ -f "$SYSTEMD_UNIT" ]; then
    run systemctl --user disable --now familia-node.service 2>/dev/null || true
    run rm -f "$SYSTEMD_UNIT"
  elif [ "$PLATFORM" = "macos" ] && [ -f "$MACOS_PLIST" ]; then
    run launchctl unload "$MACOS_PLIST" 2>/dev/null || true
    run rm -f "$MACOS_PLIST"
  elif [ "$PLATFORM" = "termux" ] && [ -f "$TERMUX_BOOT_SCRIPT" ]; then
    run rm -f "$TERMUX_BOOT_SCRIPT"
  fi

  if [ -L "$SYMLINK_PREFIX" ]; then
    _target=$(readlink "$SYMLINK_PREFIX" 2>/dev/null || true)
    if [ "$_target" = "$PREFIX" ] || [ "$_target" = "$PREFIX/" ]; then
      run rm -f "$SYMLINK_PREFIX"
    fi
  fi

  _cli_shim="$HOME/.local/bin/familia"
  [ -f "$_cli_shim" ] && run rm -f "$_cli_shim"

  if [ "$PURGE" = 1 ]; then
    run rm -rf -- "$PREFIX"
    say "purged entire prefix $PREFIX"
  else
    run rm -rf -- "$BIN_DIR" "$LIB_DIR" "$LIBEXEC_DIR" "$SRC_DIR"
    say "uninstalled executables and source; kept $MODELS_DIR and $ETC_DIR (use --purge to remove all)"
  fi
  say "uninstall complete"; exit 0
fi

# Setup directory hierarchy
say "install target prefix: $PREFIX"
run mkdir -p "$BIN_DIR" "$LIB_DIR" "$LIBEXEC_DIR" "$SKILLS_DIR" "$MODELS_DIR" "$ETC_DIR" "$SRC_DIR"

if [ "$PREFIX" = "$DEFAULT_PREFIX" ]; then
  _link_dir=$(dirname "$SYMLINK_PREFIX")
  run mkdir -p "$_link_dir"
  ln -sfn "$PREFIX" "$SYMLINK_PREFIX"
fi

# Ensure dependencies via install/deps.sh
SCRIPT_SELF_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
REPO_ROOT_SRC=$(CDPATH='' cd -- "$SCRIPT_SELF_DIR/../.." 2>/dev/null && pwd || true)
DEPS_SH=""
if [ -f "$REPO_ROOT_SRC/install/deps.sh" ]; then DEPS_SH="$REPO_ROOT_SRC/install/deps.sh";
elif [ -f "$PREFIX/install/deps.sh" ]; then DEPS_SH="$PREFIX/install/deps.sh";
fi

if [ -n "$DEPS_SH" ]; then
  if ! sh "$DEPS_SH" >/dev/null 2>&1; then
    if [ "$AUTO_DEPS" != 1 ]; then
      say "preliminary OS packages missing"
      sh "$DEPS_SH" || true
      if ! python3 -c 'import yaml' >/dev/null 2>&1; then
        python3 -m pip install --user --quiet pyyaml >/dev/null 2>&1 \
          || python3 -m pip install --user --break-system-packages --quiet pyyaml >/dev/null 2>&1 || true
      fi
      if sh "$DEPS_SH" >/dev/null 2>&1; then
        say "preliminary packages satisfied without root"
      else
        die "install the packages with the command above, or re-run with --auto-deps (or AUTO_DEPS=1) to install them (needs root)"
      fi
    else
      say "WARNING: the next step installs OS packages AS ROOT (sudo / package manager)."
      if [ "${INSTALL_ACK:-}" = yes ] || [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ]; then
        sh "$DEPS_SH" --install --yes || die "deps install failed; see docs/safe-mode-bootstrap.md"
      else
        sh "$DEPS_SH" --install || die "deps install failed or declined"
      fi
    fi
  fi
fi

# Installer reexecution: begin
# Parse the whole update block before Git can replace this file.
_fi_update_familia() {
  _fi_self=
  _fi_before=
  if [ -d "$REPO_DIR/.git" ] && [ -f "$0" ]; then
    _fi_self_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" 2>/dev/null && pwd -P || true)
    _fi_target_dir=$(CDPATH='' cd -- "$REPO_DIR/install/unix" 2>/dev/null && pwd -P || true)
    if [ -n "$_fi_self_dir" ] && [ -n "$_fi_target_dir" ] &&
       [ "$_fi_self_dir" = "$_fi_target_dir" ] && [ "${0##*/}" = install.sh ]; then
      case "$0" in
        /*) _fi_self=$0 ;;
        *) _fi_self="$(pwd)/$0" ;;
      esac
      _fi_before=$(git -C "$REPO_DIR" rev-parse -q --verify HEAD 2>/dev/null || true)
    fi
  fi

  if [ "$_fi_reexecuted" = 1 ]; then
    : # The first invocation already updated the checkout.
  else
    # Clone or update the familia repository under $REPO_DIR
    if [ -d "$REPO_DIR/.git" ]; then
      if [ -n "$BRANCH" ]; then
        git -C "$REPO_DIR" fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" || die "fetch origin/$BRANCH failed"
        if git -C "$REPO_DIR" show-ref --verify --quiet "refs/heads/$BRANCH"; then
          git -C "$REPO_DIR" switch -q "$BRANCH" || die "switch to $BRANCH failed"
        else
          git -C "$REPO_DIR" switch -q --track -c "$BRANCH" "origin/$BRANCH" || die "track origin/$BRANCH failed"
        fi
        git -C "$REPO_DIR" branch --set-upstream-to="origin/$BRANCH" "$BRANCH" >/dev/null 2>&1 || true
        git -C "$REPO_DIR" merge --ff-only -q "origin/$BRANCH" || say "warning: fast-forward merge failed; keeping local state"
      else
        git -C "$REPO_DIR" pull --ff-only -q >/dev/null 2>&1 || say "warning: repo not fast-forwardable; left as is"
      fi
    elif [ -d "$REPO_ROOT_SRC/.git" ] && [ "$REPO_ROOT_SRC" != "$REPO_DIR" ] && [ -z "${FAMILIA_REPO_URL:-}" ]; then
      if [ -n "$BRANCH" ]; then
        git clone -q --branch "$BRANCH" "$REPO_ROOT_SRC" "$REPO_DIR" 2>/dev/null ||
          git clone -q "$REPO_URL" "$REPO_DIR"
      else
        git clone -q "$REPO_ROOT_SRC" "$REPO_DIR" 2>/dev/null ||
          git clone -q "$REPO_URL" "$REPO_DIR"
      fi
    else
      if [ -n "$BRANCH" ]; then
        git clone -q --branch "$BRANCH" "$REPO_URL" "$REPO_DIR"
      else
        git clone -q "$REPO_URL" "$REPO_DIR"
      fi
    fi
  fi
  # Git replaces the running script during an update. Start the new installer
  # from the beginning of its file so it uses the updated code and pins.
  if [ -n "$_fi_self" ] && [ "$_fi_reexecuted" != 1 ]; then
    _fi_after=$(git -C "$REPO_DIR" rev-parse -q --verify HEAD 2>/dev/null || true)
    if [ -n "$_fi_after" ] && [ "$_fi_before" != "$_fi_after" ] && [ -f "$_fi_self" ]; then
      say "Familia checkout updated; restarting with the new installer"
      set --
      _fi_remaining=$_fi_saved_args
      while [ -n "$_fi_remaining" ]; do
        _fi_encoded=${_fi_remaining%%:*}
        _fi_remaining=${_fi_remaining#*:}
        _fi_escapes=$(printf '%s\n' "$_fi_encoded" | sed 's/\(...\)/\\0\1/g')
        _fi_arg=$(printf "%b" "$_fi_escapes"; printf X)
        _fi_arg=${_fi_arg%XX}
        set -- "$@" "$_fi_arg"
      done
      FAMILIA_UNIX_INSTALLER_REEXEC=1
      export FAMILIA_UNIX_INSTALLER_REEXEC
      exec sh "$_fi_self" "$@"
      die "could not restart the updated installer"
    fi
  fi
}
_fi_update_familia
# Installer reexecution: end

# Ensure Charm gum via scripts/install-gum.sh
GUM_SH=""
if [ -f "$REPO_DIR/scripts/install-gum.sh" ]; then GUM_SH="$REPO_DIR/scripts/install-gum.sh";
elif [ -f "$REPO_ROOT_SRC/scripts/install-gum.sh" ]; then GUM_SH="$REPO_ROOT_SRC/scripts/install-gum.sh";
fi
if [ -n "$GUM_SH" ]; then
  say "ensuring Charm gum in ~/.local/bin..."
  GUM_FLAGS=""
  if [ "${INSTALL_ACK:-}" = yes ] || [ "${FAMILIA_ACCEPT_LICENSES:-}" = yes ]; then
    GUM_FLAGS="--yes"
  fi
  # shellcheck disable=SC2086
  sh "$GUM_SH" $GUM_FLAGS 2>/dev/null || say "warning: gum not installed; fallback: ./familia --legacy-menu"
fi

# License review gate
if [ -f "$REPO_DIR/scripts/licenses.py" ]; then
  python3 "$REPO_DIR/scripts/licenses.py" gate || die "licenses not accepted"
fi
FAMILIA_ACCEPT_LICENSES=yes; FAMILIA_ACCEPT_UNKNOWN_LICENSES=yes; export FAMILIA_ACCEPT_LICENSES FAMILIA_ACCEPT_UNKNOWN_LICENSES

# Sync pinned parts (pins.txt)
if [ -f "$REPO_DIR/scripts/sync_pins.py" ]; then
  python3 "$REPO_DIR/scripts/sync_pins.py" --root "$REPO_DIR" || say "warning: pins sync had non-fatal errors"
fi

# Copy skills to $SKILLS_DIR
if [ -d "$REPO_DIR/skills" ]; then
  cp -R "$REPO_DIR/skills/"* "$SKILLS_DIR/" 2>/dev/null || true
fi

# Python 3.15+ / Profile-Guided Optimization (PGO) offer
if [ "$PLATFORM" != "termux" ] && [ "$PGO" = 1 ] && [ "$RUNTIME" = 1 ] && [ "$NO_START" != 1 ]; then
  PY_NEEDS_PGO=0
  python3 -c 'import sys; sys.exit(0 if sys.version_info < (3, 15) else 1)' 2>/dev/null && PY_NEEDS_PGO=1 || true
  if [ "$PY_NEEDS_PGO" = 1 ]; then
    DO_PGO=0
    if [ "${FAMILIA_ACCEPT_LICENSES:-}" = "yes" ]; then
      DO_PGO=0 # Skip full compilation in fast unattended tests unless requested
    elif [ -t 0 ]; then
      PY_VER=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null || echo "0.0")
      printf 'Python %s detected (< 3.15). Build optimized Python 3.15+ with PGO & LTO into prefix? [y/N]: ' "$PY_VER" >&2
      ans=""; read -r ans || ans=""
      case "$ans" in [Yy]*) DO_PGO=1 ;; *) DO_PGO=0 ;; esac
    fi

    if [ "$DO_PGO" = 1 ]; then
      say "building Python with PGO optimizations into $PREFIX (this may take several minutes)..."
      NPROC=$(nproc 2>/dev/null || getconf NPROCESSORS_ONLN 2>/dev/null || echo 2)
      PGO_TMP=$(umask 077; mktemp -d "${TMPDIR:-/tmp}/py-pgo.XXXXXX") || die "mktemp failed"
      (
        cd "$PGO_TMP"
        PY_TAR="Python-3.15.0a1.tar.xz"
        PY_SRC_URL="https://www.python.org/ftp/python/3.15.0/$PY_TAR"
        if curl -fsSL -o "$PY_TAR" "$PY_SRC_URL" 2>/dev/null; then
          tar -xf "$PY_TAR"
          cd Python-3.15*
          ./configure --enable-optimizations --with-lto --prefix="$PREFIX" >/dev/null 2>&1
          make -j"$NPROC" >/dev/null 2>&1
          make install >/dev/null 2>&1
          say "Python PGO runtime installed into $PREFIX/bin"
        else
          say "note: Python 3.15 tarball not fetched; using system python"
        fi
      ) || say "warning: Python PGO build skipped; using system python"
      rm -rf -- "$PGO_TMP"
    fi
  fi
fi

# miryam's Intel iGPU is Vulkan. Build llama.cpp on miryam itself with GPU=vulkan.
_auto_lib=$(CDPATH='' cd -- "$(dirname -- "$0")/../lib" 2>/dev/null && pwd || true)
# shellcheck disable=SC1091
[ -f "$_auto_lib/auto-install.sh" ] && . "$_auto_lib/auto-install.sh"
_familia_miryam_vulkan() {
  if type familia_miryam_vulkan >/dev/null 2>&1; then
    familia_miryam_vulkan "$REPO_DIR"
  else
    _mh=$(hostname 2>/dev/null || true)
    _mh=${_mh%%.*}
    [ "$_mh" = miryam ] || [ "${FAMILIA_HOST:-}" = miryam ]
  fi
}
_familia_build_miryam_vulkan() { # SRC
  _src=$1
  _gpu=${FAMILIA_BACKEND:-${GPU:-vulkan}}
  [ "$_gpu" = auto ] && _gpu=vulkan
  say "miryam: building llama.cpp natively with GPU=$_gpu"
  if [ "$DRY" = 1 ]; then
    say "[dry-run] GPU=$_gpu BUILD=1 sh $_src/scripts/build-linux.sh"
    return 0
  fi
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
  mkdir -p "$BIN_DIR"
  ln -sfn "$_bdir/bin/llama-server" "$BIN_DIR/llama-server"
}

# Install Engine (llama.cpp)
if [ "$RUNTIME" = 1 ]; then
  if [ "$PLATFORM" = "linux" ] && _familia_miryam_vulkan && [ -f "$SRC_DIR/code-bootstraps-llama.cpp/scripts/build-linux.sh" ]; then
    _familia_build_miryam_vulkan "$SRC_DIR/code-bootstraps-llama.cpp"
  elif [ "$PLATFORM" = "linux" ] && _familia_miryam_vulkan && [ -f "$REPO_DIR/code-bootstraps-llama.cpp/scripts/build-linux.sh" ]; then
    _familia_build_miryam_vulkan "$REPO_DIR/code-bootstraps-llama.cpp"
  elif [ "$PLATFORM" = "termux" ]; then
    say "installing llama-cpp via Termux pkg..."
    pkg install -y llama-cpp 2>/dev/null || say "warning: pkg install llama-cpp failed (ensure repo is updated)"
  elif [ "$PLATFORM" = "freebsd" ]; then
    say "FreeBSD source build via code-bootstraps-llama.cpp (auto: SM11 when G84 + libcuda)..."
    LLAMA_SRC="$SRC_DIR/code-bootstraps-llama.cpp"
    if [ -f "$REPO_DIR/code-bootstraps-llama.cpp/scripts/build-linux.sh" ] && [ ! -f "$LLAMA_SRC/scripts/build-linux.sh" ]; then
      LLAMA_SRC="$REPO_DIR/code-bootstraps-llama.cpp"
    fi
    if [ -f "$LLAMA_SRC/scripts/build-linux.sh" ]; then
      (
        cd "$LLAMA_SRC"
        fb=${FAMILIA_BACKEND:-${GPU:-auto}}
        [ "$fb" = off ] && fb=cpu
        if [ "$DRY" = 1 ]; then
          say "[dry-run] FAMILIA_BACKEND=$fb BUILD=1 sh scripts/build-linux.sh"
        else
          BUILD=1 FAMILIA_BACKEND="$fb" GPU="$fb" INSTALL_ACK=${INSTALL_ACK:-yes} \
            sh scripts/build-linux.sh || die "FreeBSD llama.cpp source build failed; check cmake/compiler and SM11_LIBCUDA for sm11"
          bbin=""
          if type familia_freebsd_llama_server_path >/dev/null 2>&1; then
            bbin=$(familia_freebsd_llama_server_path "$LLAMA_SRC" 2>/dev/null || true)
          fi
          if [ ! -x "$bbin" ]; then
            # shellcheck disable=SC2012
            bbin=$(ls -t "$LLAMA_SRC"/build-freebsd-"$(uname -m)"-*/bin/llama-server 2>/dev/null | head -n 1 || true)
          fi
          [ -n "$bbin" ] && [ -x "$bbin" ] || die "FreeBSD llama.cpp build did not produce an executable llama-server"
          cp "$bbin" "$BIN_DIR/llama-server" || die "could not install FreeBSD llama-server into $BIN_DIR"
        fi
      ) || die "FreeBSD llama.cpp source build failed; check cmake/compiler and SM11_LIBCUDA for sm11"
    else
      die "code-bootstraps-llama.cpp/scripts/build-linux.sh is missing; cannot install FreeBSD runtime"
    fi
  else
    ASSET_RE=""
    case "$PLATFORM/$ARCH" in
      linux/x86_64) ASSET_RE='bin-ubuntu-x64\.(tar\.gz|zip)$' ;;
      linux/aarch64) ASSET_RE='bin-ubuntu-arm64\.(tar\.gz|zip)$' ;;
      macos/arm64) ASSET_RE='bin-macos-arm64\.(tar\.gz|zip)$' ;;
      macos/x86_64) ASSET_RE='bin-macos-x64\.(tar\.gz|zip)$' ;;
      *) say "warning: no pre-built binary for $PLATFORM/$ARCH; skipping binary download" ;;
    esac

    if [ -n "$ASSET_RE" ]; then
      URL="$API/tags/$BUILD"
      say "querying llama.cpp release asset ($BUILD)..."
      JSON=$(curl -fsSL -H 'Accept: application/vnd.github+json' "$URL" 2>/dev/null || echo "{}")
      SEL=$(printf '%s' "$JSON" | ASSET_RE="$ASSET_RE" python3 -c '
import json, os, re, sys
try:
    j = json.load(sys.stdin)
    hits = [a for a in j.get("assets", []) if re.search(os.environ["ASSET_RE"], a.get("name", ""))]
    if hits:
        a = hits[0]
        d = a.get("digest") or ""
        sha = d.split(":", 1)[1] if d.startswith("sha256:") else ""
        print(j.get("tag_name", "b11539"), a.get("name"), a.get("browser_download_url"), sha)
except Exception:
    pass
' 2>/dev/null || true)
      if [ -z "$SEL" ]; then
        case "$PLATFORM/$ARCH" in
          linux/x86_64) _an="llama-$BUILD-bin-ubuntu-x64.tar.gz" ;;
          linux/aarch64) _an="llama-$BUILD-bin-ubuntu-arm64.tar.gz" ;;
          *) _an="" ;;
        esac
        [ -z "$_an" ] || SEL="$BUILD $_an https://github.com/ggml-org/llama.cpp/releases/download/$BUILD/$_an"
      fi
      [ -n "$SEL" ] || say "warning: no llama.cpp asset for $BUILD on $PLATFORM/$ARCH"
      if [ -n "$SEL" ]; then
        set -- $SEL
        _tag=$1; ANAME=$2; AURL=$3; SHA=${4:-}
        : "$_tag"
        _pf="$REPO_DIR/registry/llama-runtime-pins.tsv"
        [ -f "$_pf" ] || _pf="$(dirname "$0")/../../registry/llama-runtime-pins.tsv"
        _pin=$(awk -v n="$ANAME" '$1==n{print $2}' "$_pf" 2>/dev/null)
        if [ -n "$_pin" ]; then
          [ -z "$SHA" ] || [ "$SHA" = "$_pin" ] || die "sha256 for $ANAME differs from the registry pin"
          SHA=$_pin
        fi
        [ -n "$SHA" ] || die "no sha256 for $ANAME (no registry pin, no release digest); refusing to run it"
        TMP=$(umask 077; mktemp -d "${TMPDIR:-/tmp}/llama-bin.XXXXXX") || die "mktemp failed"
        if curl -fL --retry 3 -o "$TMP/$ANAME" "$AURL" 2>/dev/null; then
          if [ -n "$SHA" ]; then
            if command -v sha256sum >/dev/null 2>&1; then GOT=$(sha256sum "$TMP/$ANAME" | cut -d' ' -f1);
            else GOT=$(shasum -a 256 "$TMP/$ANAME" | cut -d' ' -f1); fi
            [ "$GOT" = "$SHA" ] || die "sha256 mismatch for $ANAME"
          fi
          case "$ANAME" in
            *.zip) unzip -q -o "$TMP/$ANAME" -d "$TMP/ext" ;;
            *) mkdir -p "$TMP/ext"; tar -xzf "$TMP/$ANAME" -C "$TMP/ext" ;;
          esac
          S=$(find "$TMP/ext" -name llama-server -type f | head -n 1)
          if [ -n "$S" ]; then
            _rt="$PREFIX/runtime/$BUILD"
            rm -rf -- "$_rt"; mkdir -p "$_rt"
            cp -R "$(dirname "$S")"/. "$_rt"/
            rm -f -- "$BIN_DIR/llama-server"
            printf '#!/bin/sh\nLD_LIBRARY_PATH="%s${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" exec "%s/llama-server" "$@"\n' "$_rt" "$_rt" > "$BIN_DIR/llama-server"
            chmod 755 "$BIN_DIR/llama-server"
            say "llama-server binary installed to $BIN_DIR/llama-server"
          fi
        fi
        rm -rf -- "$TMP"
      fi
    fi
  fi
fi

# x86 CPU acceleration: on Linux x86_64 hosts with AMX or AVX-512 and no GPU runtime chosen
# above, build the pinned llama.cpp tuned for this CPU (install/lib/cpu-accel.sh) and point
# bin/llama-server at it. Any failure keeps the prebuilt runtime installed above.
# FAMILIA_CPU_ACCEL=0 skips this.
if [ "$RUNTIME" = 1 ] && [ "$PLATFORM" = "linux" ] && [ "$(uname -m)" = "x86_64" ] && ! _familia_miryam_vulkan; then
  _ca_lib="$(dirname "$0")/../lib/cpu-accel.sh"
  [ -f "$_ca_lib" ] || _ca_lib="$REPO_DIR/install/lib/cpu-accel.sh"
  if [ -f "$_ca_lib" ]; then
    # shellcheck disable=SC1090
    . "$_ca_lib"
    if cpu_accel_wanted; then
      _ca_rt="$PREFIX/runtime/cpu-accel-native"
      _ca_ok=0
      if [ "$DRY" = 1 ]; then
        say "[dry-run] CPU $(cpu_accel_detect): build tuned llama.cpp ($(cpu_accel_flags)) into $_ca_rt"
      elif [ -x "$_ca_rt/llama-server" ] && [ "${FAMILIA_CPU_ACCEL_REBUILD:-0}" != 1 ]; then
        say "CPU $(cpu_accel_detect): tuned llama.cpp already built at $_ca_rt"
        _ca_ok=1
      elif cpu_accel_build "$_ca_rt" >/dev/null; then
        _ca_ok=1
      else
        say "CPU-tuned llama.cpp build did not succeed; keeping the prebuilt runtime"
      fi
      if [ "$_ca_ok" = 1 ]; then
        mkdir -p "$BIN_DIR"
        rm -f -- "$BIN_DIR/llama-server"
        printf '#!/bin/sh\nLD_LIBRARY_PATH="%s${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" exec "%s/llama-server" "$@"\n' "$_ca_rt" "$_ca_rt" > "$BIN_DIR/llama-server"
        chmod 755 "$BIN_DIR/llama-server"
        say "CPU $(cpu_accel_detect): bin/llama-server -> $_ca_rt/llama-server ($(cpu_accel_threads) CPU threads on this host)"
      fi
    fi
  fi
fi

# Auto-install Hermes Agent (skip if offline/test repo without remote network or --no-runtime)
if [ "$HERMES" = 1 ] && [ "$RUNTIME" = 1 ] && [ -z "${FAMILIA_TEST_OFFLINE:-}" ]; then
  if [ "$PLATFORM" = "termux" ]; then
    say "resolving Hermes Agent (Termux development branch)..."
    if [ ! -d "$HERMES_DIR/.git" ]; then
      git clone -q --depth 1 -b development https://github.com/NousResearch/hermes-agent.git "$HERMES_DIR" 2>/dev/null || true
    fi
  else
    say "resolving Hermes Agent (pinned release)..."
    HERMES_COMMIT="d8778557d325ba4ad5c7da02ec9717c7e7b72e66"
    if [ -f "$REPO_DIR/config/hermes-agent.pins.json" ]; then
      _hc=$(python3 -c '
import json
try:
    with open("'"$REPO_DIR"'/config/hermes-agent.pins.json") as f:
        print(json.load(f)["channels"]["bleeding"]["commit"])
except Exception:
    pass
' 2>/dev/null || true)
      [ -n "$_hc" ] && HERMES_COMMIT="$_hc"
    fi
    if [ ! -d "$HERMES_DIR/.git" ]; then
      git clone -q https://github.com/NousResearch/hermes-agent.git "$HERMES_DIR" 2>/dev/null || true
    fi
    # Move an existing clean checkout to the pin. A dirty tree is left alone.
    if [ -d "$HERMES_DIR/.git" ]; then
      _hh=$(git -C "$HERMES_DIR" rev-parse HEAD 2>/dev/null || true)
      if [ "$_hh" != "$HERMES_COMMIT" ]; then
        if [ -n "$(git -C "$HERMES_DIR" status --porcelain --untracked-files=no 2>/dev/null)" ]; then
          say "warning: Hermes checkout has local changes; leaving it at ${_hh:-unknown}"
        else
          git -C "$HERMES_DIR" fetch -q origin "$HERMES_COMMIT" 2>/dev/null || git -C "$HERMES_DIR" fetch -q origin 2>/dev/null || true
          if git -C "$HERMES_DIR" checkout -q --detach "$HERMES_COMMIT" 2>/dev/null; then
            say "Hermes Agent checked out at pinned $HERMES_COMMIT"
          else
            say "warning: could not check out pinned Hermes $HERMES_COMMIT"
          fi
        fi
      fi
    fi
  fi

  if [ -f "$HERMES_DIR/bin/hermes" ]; then
    ln -sfn "$HERMES_DIR/bin/hermes" "$BIN_DIR/hermes"
  elif [ -f "$HERMES_DIR/hermes" ]; then
    ln -sfn "$HERMES_DIR/hermes" "$BIN_DIR/hermes"
  fi

  # Build the browser UI served by Green RoomZ at /hermes. Failure leaves the
  # rest of Familia installed and can be retried with the same command.
  if [ "$PLATFORM" != termux ] && [ "${FAMILIA_HERMES_WEBAPP:-1}" != 0 ]; then
    _hermes_webapp="$REPO_DIR/scripts/install_graph_hermes.sh"
    if [ -f "$_hermes_webapp" ] && [ -f "$HERMES_DIR/gateway/webapp_listener.py" ]; then
      if [ "$DRY" = 1 ]; then
        say "[dry-run] install Hermes Webapp: sh $_hermes_webapp $HERMES_DIR"
      else
        say "installing Hermes Webapp (private runtimes are used when needed)..."
        mkdir -p "$PREFIX/runtime" 2>/dev/null || true
        _hermes_log="$PREFIX/runtime/hermes-webapp-install.log"
        if FAMILIA_HERMES_PREFIX="$(CDPATH='' cd -- "$PREFIX" && pwd)" sh "$_hermes_webapp" "$HERMES_DIR" >"$_hermes_log" 2>&1; then
          say "Hermes Webapp installed."
        else
          say "warning: Hermes Webapp installation failed; continuing without it. See $_hermes_log"
          say "retry with: FAMILIA_HERMES_PREFIX=$PREFIX sh $_hermes_webapp $HERMES_DIR"
        fi
      fi
    elif [ "$DRY" != 1 ]; then
      say "warning: Hermes Webapp installer or Hermes source missing; continuing without Hermes Webapp"
    fi
  fi
fi

# Generate API key at $KEY_FILE (0600)
if [ ! -e "$KEY_FILE" ]; then
  mkdir -p "$ETC_DIR"
  _key_hex=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n')
  printf '%s' "$_key_hex" > "$KEY_FILE.tmp.$$"
  chmod 600 "$KEY_FILE.tmp.$$"
  mv -f "$KEY_FILE.tmp.$$" "$KEY_FILE"
  say "generated API key at $KEY_FILE (mode 0600)"
fi

# Measure host and write to graph.yaml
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

KIND="desktop"
[ "$PLATFORM" = "termux" ] && KIND="phone"
[ -d /sys/class/power_supply/BAT0 ] && KIND="laptop"
resolve_host_name "$REPO_DIR"
if type familia_write_hostname_pin >/dev/null 2>&1; then
  familia_write_hostname_pin "$REPO_DIR" "$NAME" || say "warning: could not write hostname pin"
elif [ -f "$REPO_DIR/scripts/hostname_pin.py" ]; then
  python3 "$REPO_DIR/scripts/hostname_pin.py" set "$NAME" || say "warning: could not write hostname pin"
fi

GRAPH_FILE="$ETC_DIR/graph.yaml"
if [ ! -f "$GRAPH_FILE" ] && [ -f "$REPO_DIR/graph.yaml" ]; then
  mkdir -p "$ETC_DIR"
  cp "$REPO_DIR/graph.yaml" "$GRAPH_FILE"
fi
if [ -f "$REPO_DIR/scripts/host_measure.py" ]; then
  if ! python3 "$REPO_DIR/scripts/host_measure.py" --name "$NAME" --kind "$KIND" --graph "$GRAPH_FILE" $FORCE_HOST; then
    say "warning: host measurement failed; no measured graph record was written"
  fi
fi
_unix_lib=$(CDPATH='' cd -- "$(dirname -- "$0")/../lib" 2>/dev/null && pwd || true)  # absent when downloaded standalone
# shellcheck disable=SC1091
[ -f "$_unix_lib/call-oneshot.sh" ] || _unix_lib="$REPO_DIR/install/lib"  # standalone download: use the checkout
. "$_unix_lib/call-oneshot.sh"
call_oneshot 0 "$_unix_lib/oneshot.sh" "$REPO_DIR/install/lib/oneshot.sh" || die "one-shot graph step failed"
# shellcheck disable=SC1091
[ -f "$_unix_lib/auto-install.sh" ] && . "$_unix_lib/auto-install.sh"
familia_generate_host_graph_checked "$REPO_DIR" "$NAME" say "$GRAPH_FILE" || die "private host graph generation failed"

# Generate Launcher: $BIN_DIR/familia-start
cat > "$LAUNCHER" <<EOS
#!/bin/sh
# familia-start: unified node launcher ($PREFIX)
set -eu
B="$BIN_DIR/llama-server"
if [ ! -x "\$B" ]; then
  B=\$(command -v llama-server 2>/dev/null || true)
fi
[ -n "\$B" ] && [ -x "\$B" ] || { echo "familia-start: llama-server executable not found" >&2; exit 2; }

# Default: the host graph is the input. Model, port, tools grant, UI config and API key come from it
# (scripts/start_graph.py, same path as every graph host); nothing is set by hand. Fail-closed roles,
# graph opt-outs, loopback-only tools and the key requirement are enforced there.
# FAMILIA_MODEL is an optional one-off override (a bare llama-server on that model), never required.
if [ -z "\${FAMILIA_MODEL:-}" ]; then
  [ "\$#" -eq 0 ] && [ -z "\${FAMILIA_EXTRA:-}" ] || { echo "familia-start: graph mode takes no extra arguments; set them on the graph node (or set FAMILIA_MODEL for a one-off server)" >&2; exit 2; }
  _R="$REPO_DIR"; _O="\${XDG_CONFIG_HOME:-\$HOME/.config}/familia/generated"
  [ -f "\$_R/scripts/start_graph.py" ] || { echo "familia-start: \$_R/scripts/start_graph.py missing; re-run the installer" >&2; exit 2; }
  # host-graph.py selects generated/graph-<host>.local.yaml, then generated/graph-local.local.yaml,
  # when an untracked local override exists. Resolve it at every start, including after reinstall.
  _s=\$(python3 "\$_R/install/lib/host-graph.py" --repo "\$_R" --bin "\$B" --out "\$_O") || { echo "familia-start: could not write the host graph (needs python3 with PyYAML); re-run the installer" >&2; exit 2; }
  FAMILIA_GENERATED_DIR="\$_O"; export FAMILIA_GENERATED_DIR
  exec python3 "\$_R/scripts/start_graph.py" --graph "\$_O/graph-\$_s.yaml" --host "\$_s"
fi
echo "familia-start: deprecated: FAMILIA_MODEL builds a llama-server command line outside scripts/start_graph.py; removed in 0.7.0. Unset FAMILIA_MODEL to start from the host graph." >&2
M="\$FAMILIA_MODEL"
[ -f "\$M" ] || M="$MODELS_DIR/\$FAMILIA_MODEL"

echo "familia-start: logs to stdout/stderr" >&2

# Security checks
familia_extra_check() {
  set -f
  for _t in \${FAMILIA_EXTRA:-} "\$@"; do
    case "\$_t" in
      --host*|--port*|--api-key*|--ssl*|--path*)
        echo "familia-start: token \$_t would override bind/port/auth/TLS/path; refusing" >&2
        exit 2
        ;;
    esac
  done
}

# Canonical store is instances/<port>/api-keys (#419). $KEY_FILE is a migration source.
familia_key_args() {
  _port="\${FAMILIA_PORT:-9941}"
  case "\$_port" in *[!0-9]*) echo "familia-start: FAMILIA_PORT must be a number; refusing" >&2; exit 2 ;; esac
  if [ "\$_port" -lt 1 ] || [ "\$_port" -gt 65535 ]; then echo "familia-start: FAMILIA_PORT must be 1-65535; refusing" >&2; exit 2; fi
  _base="\${XDG_CONFIG_HOME:-\$HOME/.config}"
  _inst="\$_base/familia/instances/\$_port/api-keys"
  _legacy="$KEY_FILE"
  if [ -n "\${FAMILIA_API_KEY_FILE:-}" ]; then
    KF="\$FAMILIA_API_KEY_FILE"
  elif [ -e "\$_inst" ] || [ -L "\$_inst" ]; then
    KF="\$_inst"
  elif [ -e "\$_legacy" ] || [ -L "\$_legacy" ]; then
    [ -L "\$_legacy" ] && { echo "familia-start: \$_legacy is a symlink; refusing" >&2; exit 2; }
    [ -f "\$_legacy" ] || { echo "familia-start: \$_legacy is not a regular file" >&2; exit 2; }
    _tok=\$(tr -d '[:space:]' < "\$_legacy")
    [ -n "\$_tok" ] || { echo "familia-start: \$_legacy is empty; refusing" >&2; exit 2; }
    _dir=\$(dirname "\$_inst")
    ( umask 077; mkdir -p "\$_dir" ) || { echo "familia-start: cannot create \$_dir; refusing" >&2; exit 2; }
    _tmp="\$_dir/.api-keys.\$\$"
    rm -f "\$_tmp"
    ( umask 077; set -C; printf '%s\n' "# llama-server API key(s), one per line" "\$_tok" > "\$_tmp" ) || {
      echo "familia-start: cannot write \$_tmp; refusing" >&2; exit 2; }
    chmod 600 "\$_tmp" || { rm -f "\$_tmp"; echo "familia-start: cannot chmod \$_tmp; refusing" >&2; exit 2; }
    if [ -L "\$_inst" ]; then rm -f "\$_tmp"; echo "familia-start: \$_inst is a symlink; refusing" >&2; exit 2; fi
    if [ ! -e "\$_inst" ]; then
      if ln "\$_tmp" "\$_inst" 2>/dev/null; then rm -f "\$_tmp"
      elif [ ! -e "\$_inst" ] && mv "\$_tmp" "\$_inst" 2>/dev/null; then chmod 600 "\$_inst"
      else rm -f "\$_tmp"; echo "familia-start: cannot publish \$_inst; refusing" >&2; exit 2
      fi
      echo "familia-start: migrated API key from \$_legacy into \$_inst (#419). \$_legacy is a migration source only and is not used for lookup." >&2
    else
      rm -f "\$_tmp"
    fi
    KF="\$_inst"
  else
    echo "familia-start: API key file \$_legacy missing (0600 required)" >&2; exit 2
  fi
  [ -e "\$KF" ] || { echo "familia-start: API key file \$KF missing (0600 required)" >&2; exit 2; }
  [ -L "\$KF" ] && { echo "familia-start: \$KF is a symlink; refusing" >&2; exit 2; }
  _r=\$(realpath -e -- "\$KF" 2>/dev/null) || _r="\$KF"
  KF="\$_r"
  [ -f "\$KF" ] || { echo "familia-start: \$KF is not a regular file" >&2; exit 2; }
  FAMILIA_KF="\$KF"
}

familia_env_scrub() {
  unset LLAMA_API_KEY LLAMA_ARG_API_KEY_FILE
  for _v in \$(env | sed -n 's/^\(LLAMA_ARG_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "\$_v"; done
}

familia_tools_check() {
  _h="\$1"; shift
  case "\$_h" in 127.0.0.1|localhost|::1) return 0 ;; esac
  for _t in \${FAMILIA_EXTRA:-} "\$@"; do
    case "\$_t" in --tools*) echo "familia-start: --tools allowed only on loopback bind; refusing" >&2; exit 2 ;; esac
  done
}

familia_extra_check "\$@"
familia_key_args
familia_env_scrub

H="\${FAMILIA_BIND:-127.0.0.1}"; [ "\$H" = '[::1]' ] && H=::1
familia_tools_check "\$H" "\$@"
# #630: reapply a saved --tools value after a crash or a hand-start that omits
# the flag. --tools none clears the save. A missing script keeps one-shot behavior.
# decide uses the same bind allowlist as familia_tools_check (127.0.0.1, ::1, localhost).
# Windows start.bat skips this hook.
_tp="$REPO_DIR/scripts/tools_persist.py"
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

# One-shot tier args (one token per line) override the default context.
_oa="\$HOME/.config/familia/llama.args"
if [ -f "\$_oa" ]; then
  while IFS= read -r _line || [ -n "\$_line" ]; do
    case "\$_line" in '') continue ;; esac
    set -- "\$@" "\$_line"
  done < "\$_oa"
fi
_th="$REPO_DIR/install/lib/tools-hook.sh"
if [ -f "\$_th" ]; then
  # shellcheck disable=SC1090
  . "\$_th"
  familia_android_tools_hook "\$H" || true
fi
exec "\$B" -m "\$M" --host "\$H" --port "\${FAMILIA_PORT:-9941}" -c "\${FAMILIA_CTX:-4096}" --api-key-file "\$FAMILIA_KF" "\$@" \${FAMILIA_EXTRA:-}
EOS
chmod 755 "$LAUNCHER"
say "wrote launcher $LAUNCHER"

# Put familia on PATH via scripts/install-cli.sh
CLI_SH=""
if [ -f "$REPO_DIR/scripts/install-cli.sh" ]; then CLI_SH="$REPO_DIR/scripts/install-cli.sh";
elif [ -f "$REPO_ROOT_SRC/scripts/install-cli.sh" ]; then CLI_SH="$REPO_ROOT_SRC/scripts/install-cli.sh";
fi
if [ "$NOPATH" != 1 ] && [ -n "$CLI_SH" ]; then
  sh "$CLI_SH" >&2 || say "warning: could not put familia on PATH: scripts/install-cli.sh"
fi

# Background service supervision setup
case "$PLATFORM" in
  linux)
    if [ "$SYSTEMD" = 1 ]; then
      mkdir -p "$(dirname "$SYSTEMD_UNIT")"
      cat > "$SYSTEMD_UNIT" <<EOS
[Unit]
Description=familia node ($PREFIX)
After=network.target

[Service]
Type=simple
EnvironmentFile=-%h/.config/familia/node.env
ExecStart=$LAUNCHER
Restart=on-failure
RestartSec=5s

[Install]
WantedBy=default.target
EOS
      say "wrote systemd user unit: $SYSTEMD_UNIT"
      say "to enable: systemctl --user enable --now familia-node"
    fi
    ;;
  macos)
    mkdir -p "$(dirname "$MACOS_PLIST")"
    cat > "$MACOS_PLIST" <<EOS
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.brianreborn.familia-node</string>
  <key>ProgramArguments</key>
  <array>
    <string>$LAUNCHER</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardErrorPath</key>
  <string>$PREFIX/familia-node.log</string>
  <key>StandardOutPath</key>
  <string>$PREFIX/familia-node.log</string>
</dict>
</plist>
EOS
    say "wrote macOS LaunchAgent: $MACOS_PLIST"
    ;;
  termux)
    mkdir -p "$TERMUX_BOOT_DIR"
    _termux_wl=""
    [ "$WAKELOCK" = 1 ] && _termux_wl="termux-wake-lock"
    cat > "$TERMUX_BOOT_SCRIPT" <<EOS
#!/data/data/com.termux/files/usr/bin/sh
${_termux_wl}
exec "$LAUNCHER" >/dev/null 2>&1 &
EOS
    chmod +x "$TERMUX_BOOT_SCRIPT"
    if [ "$WAKELOCK" = 1 ] && command -v termux-wake-lock >/dev/null 2>&1; then
      termux-wake-lock 2>/dev/null || true
    fi
    if [ "$SSHD" = 1 ]; then
      pkg install -y openssh 2>/dev/null || true
      sshd 2>/dev/null || true
    fi
    say "wrote Termux boot script: $TERMUX_BOOT_SCRIPT"
    ;;
  freebsd)
    say "FreeBSD supervision: add to crontab: @reboot sleep 30; $LAUNCHER"
    ;;
esac

# Storage roots (~/.config/familia/storage.yaml, scripts/storage.py): written once, never overwritten.
_st_repo="$REPO_DIR"
if [ -f "$_st_repo/scripts/storage.py" ]; then
  if [ "${DRY:-0}" = 1 ]; then
    python3 "$_st_repo/scripts/storage.py" setup --dry-run || true
  else
    python3 "$_st_repo/scripts/storage.py" setup || say "warning: storage setup did not finish; the default storage root is used"
  fi
fi

say "installation completed successfully."
say "prefix root: $PREFIX"
[ "$PREFIX" = "$DEFAULT_PREFIX" ] && say "active symlink: $SYMLINK_PREFIX"
if [ "$NO_START" = 1 ]; then
  say "stopped after setup (--no-start). Start with: $LAUNCHER (reads the host graph; FAMILIA_MODEL=model.gguf is an optional one-off override)"
elif [ -f "$PREFIX/start.sh" ]; then
  say "starting FAMILIA..."
  exec sh "$PREFIX/start.sh"
elif [ "${FAMILIA_START_GRAPH:-}" = yes ] && [ -f "$REPO_DIR/start.sh" ]; then
  say "starting requested graph for host $NAME..."
  exec env FAMILIA_HOST="$NAME" FAMILIA_ACCEPT_LICENSES=yes FAMILIA_ACCEPT_UNKNOWN_LICENSES=yes \
    DETACH_MODE="${DETACH_MODE:-screen}" sh "$REPO_DIR/start.sh" --host "$NAME" --yes
elif [ -x "$LAUNCHER" ]; then
  say "starting FAMILIA via $LAUNCHER..."
  exec "$LAUNCHER"
elif [ -f "$REPO_DIR/start.sh" ]; then
  say "starting FAMILIA..."
  exec sh "$REPO_DIR/start.sh"
fi
