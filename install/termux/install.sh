#!/data/data/com.termux/files/usr/bin/sh
# Legacy platform installer. Prefer install/unix/install.sh for new installs.
# familia one-click installer: Android via Termux (F-Droid or GitHub build, not Play Store).
# Usage: sh install/termux/install.sh [flags]   (flags below)
# Add-ons must match Termux's signing key: with Termux from GitHub releases, get Termux:API from
#   https://github.com/termux/termux-api/releases (the termux-api pkg alone is not enough; termux-battery-status hangs).
#   p=familia                                         && \
#   o=brianreborn                                     && \
#   h=raw.githubusercontent.com                       && \
#   u=https://$h/$o/$p/main/install/termux/install.sh && \
#   curl -fsSLo install-$p.sh $u                      && \
#   sh        ./install-$p.sh
#   one line:
#   p=familia && o=brianreborn && h=raw.githubusercontent.com && u=https://$h/$o/$p/main/install/termux/install.sh && curl -fsSLo install-$p.sh $u && sh ./install-$p.sh
# Runtime comes from Termux's own `llama-cpp` package (pkg verifies package
# signatures/hashes), so no unverified binary is downloaded here.
# Flags: --dry-run  --uninstall [--purge]  --name NAME  --sshd (install+start openssh)
# familia-start runs the local graph; set FAMILIA_MODEL for the standalone server.
# Standalone mode requires a key (FAMILIA_API_KEY_FILE or ~/.config/familia/api.key, 0600/0400, Termux $HOME, not /sdcard) on every bind.
#        --yes (accept the license review; summary still printed)  --accept-unknown
#        --no-runtime  --force-host  --no-wakelock
#        --branch BRANCH  select the familia branch (default: checkout branch, else main)
#        --no-path (do not write the $PREFIX/bin/familia shim; scripts/install-cli.sh)
#   --name is optional: default is the saved name, else a fresh <device-model-or-hostname>-<6hex> name;
#          it is saved and reused. Never has to match a graph node (install/lib/host-name.sh).
# Example: sh install/termux/install.sh --dry-run
set -eu

PREFIX_DIR=${FAMILIA_PREFIX:-$HOME/familia}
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
# Phones: Android + apps leave only ~2-2.6 GiB free on a 7.4 GiB A57 (docs/ram-safety.md); policy, not measured.
RESERVE_MIB=${FAMILIA_RESERVE_MIB:-5120}
RAW_URL=${FAMILIA_RAW_URL:-https://raw.githubusercontent.com/brianreborn/familia}
DRY=0; UNINSTALL=0; PURGE=0; NAME=""; SSHD=0; RUNTIME=1; FORCE_HOST=""; WAKE=1; NOPATH=0

say() { echo "familia-termux: $*" >&2; }
die() { say "error: $*"; exit 1; }
run() { if [ "$DRY" = 1 ]; then say "[dry-run] $*"; else "$@"; fi; }

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run|-n) DRY=1 ;;
    --branch) shift; [ -n "${1:-}" ] || die "--branch needs a branch name"; BRANCH=$1; SELECT_BRANCH=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --purge) PURGE=1 ;;
    --name) shift; NAME=${1:-} ;;
    --sshd) SSHD=1 ;;
    --no-runtime) RUNTIME=0 ;;
    --force-host) FORCE_HOST=--force ;;
    --no-wakelock) WAKE=0 ;;
    --no-path) NOPATH=1 ;;
    --yes|-y)
      FAMILIA_ACCEPT_LICENSES=yes
      FAMILIA_ONESHOT_YES=1
      export FAMILIA_ACCEPT_LICENSES FAMILIA_ONESHOT_YES
      ;;
    --accept-unknown) FAMILIA_ACCEPT_UNKNOWN_LICENSES=yes; export FAMILIA_ACCEPT_UNKNOWN_LICENSES ;;
    -h|--help) sed -n '2,14p' "$0" 2>/dev/null | sed 's/^# \{0,1\}//' || true; exit 0 ;;
    *) die "unknown flag: $1 (see --help)" ;;
  esac
  shift
done

git check-ref-format --branch "$BRANCH" >/dev/null 2>&1 || die "invalid branch name: $BRANCH"

if [ -z "${TERMUX_VERSION:-}" ] && [ ! -d /data/data/com.termux ]; then
  [ "$DRY" = 1 ] || die "not running inside Termux (use install/linux/install.sh on desktop Linux)"
  say "not in Termux; continuing because --dry-run"
fi
BOOT="$HOME/.termux/boot/familia-node.sh"

if [ "$UNINSTALL" = 1 ]; then
  run rm -f "$BOOT" "$PREFIX/bin/familia-start" 2>/dev/null || true
  if [ -f "$PREFIX_DIR/repo/scripts/install-cli.sh" ]; then  # the familia shim, exactly what it recorded
    if [ "$DRY" = 1 ]; then sh "$PREFIX_DIR/repo/scripts/install-cli.sh" uninstall --dry-run
    else sh "$PREFIX_DIR/repo/scripts/install-cli.sh" uninstall --yes; fi
  fi
  if [ "$PURGE" = 1 ]; then run rm -rf -- "$PREFIX_DIR"
  else run rm -rf -- "$PREFIX_DIR/repo"; say "kept $PREFIX_DIR/models (use --purge)"; fi
  say "left Termux packages (git python llama-cpp openssh) installed; remove with pkg uninstall if wanted"
  say "uninstalled"; exit 0
fi

# Default Termux packages (Brian 2026-10-27): getconf + pytest were missing on phones.
# Full list / --profile build: sh install/deps.sh or install/termux/deps.sh
PKGS="git python getconf"
[ "$RUNTIME" = 1 ] && PKGS="$PKGS llama-cpp llama-cpp-backend-vulkan"
[ "$SSHD" = 1 ] && PKGS="$PKGS openssh"
# shellcheck disable=SC2086 # word list
run pkg install -y $PKGS
run pip install --quiet pyyaml || say "warning: pyyaml not installed; graph validation skipped"
# pytest: prefer Termux python-pytest when the index has it; else pip (scripts/run-tests.sh also vendors into .cache/pylib).
if [ "$DRY" = 1 ]; then
  say "[dry-run] would ensure pytest (pkg python-pytest or pip install pytest)"
elif python -m pytest --version >/dev/null 2>&1 || command -v pytest >/dev/null 2>&1; then
  :
elif pkg search python-pytest 2>/dev/null | grep -q '^python-pytest'; then
  run pkg install -y python-pytest || run pip install --quiet pytest || say "warning: pytest not installed"
else
  run pip install --quiet pytest || say "warning: pytest not installed (pip); tests can still use scripts/run-tests.sh"
fi

if [ "$WAKE" = 1 ]; then
  if command -v termux-wake-lock >/dev/null 2>&1; then run termux-wake-lock
  else say "termux-wake-lock not found; Android may kill the node when the screen is off"; fi
fi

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
say "prefix $PREFIX_DIR"
run mkdir -p "$PREFIX_DIR/models"
# Vulkan: Termux's loader only sees llvmpipe; llama.cpp finds the real GPU (e.g. Xclipse 550)
# when LD_LIBRARY_PATH holds BOTH libvulkan.so and libvulkan.so.1 -> /system/lib64/libvulkan.so (#34).
VKDIR="$PREFIX_DIR/vulkan"
if [ -e /system/lib64/libvulkan.so ]; then
  run mkdir -p "$VKDIR"
  run ln -sf /system/lib64/libvulkan.so "$VKDIR/libvulkan.so"
  run ln -sf /system/lib64/libvulkan.so "$VKDIR/libvulkan.so.1"
else
  say "no /system/lib64/libvulkan.so; Vulkan offload unavailable, CPU only"
fi

# An existing checkout may be PREFIX_DIR itself rather than PREFIX_DIR/repo.
# The checkout that contains this installer wins. Otherwise PREFIX_DIR itself
# is reused when it is already a familia checkout.
REPO_EXISTING=0
if [ -f "$PREFIX_DIR/graph.yaml" ] && [ -d "$PREFIX_DIR/.git" ]; then
  REPO_EXISTING=1
  if [ -n "${SOURCE_ROOT:-}" ] && [ "$SOURCE_ROOT" = "$PREFIX_DIR/repo" ] && [ -d "$PREFIX_DIR/repo/.git" ]; then
    REPO_EXISTING=0
  fi
fi
if [ "$REPO_EXISTING" = 1 ]; then
  say "using existing checkout $PREFIX_DIR"
  if [ "$SELECT_BRANCH" = 1 ]; then
    if [ "$DRY" = 1 ]; then
      say "[dry-run] would switch $PREFIX_DIR to track origin/$BRANCH and fast-forward only"
    else
      git -C "$PREFIX_DIR" fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" ||
        die "could not fetch origin/$BRANCH"
      if git -C "$PREFIX_DIR" show-ref --verify --quiet "refs/heads/$BRANCH"; then
        run git -C "$PREFIX_DIR" switch "$BRANCH"
      else
        run git -C "$PREFIX_DIR" switch --track -c "$BRANCH" "origin/$BRANCH"
      fi
      run git -C "$PREFIX_DIR" branch --set-upstream-to="origin/$BRANCH" "$BRANCH" 2>/dev/null || true
      run git -C "$PREFIX_DIR" merge --ff-only "origin/$BRANCH" ||
        say "warning: $PREFIX_DIR branch $BRANCH could not be fast-forwarded; left as is (stash or commit local changes, then re-run with --branch $BRANCH)"
    fi
  else
    run git -C "$PREFIX_DIR" pull --ff-only -q || say "warning: checkout not fast-forwardable; left as is"
  fi
elif [ -d "$PREFIX_DIR/repo/.git" ]; then
  if [ "$SELECT_BRANCH" = 1 ]; then
    if [ "$DRY" = 1 ]; then
      say "[dry-run] would switch $PREFIX_DIR/repo to track origin/$BRANCH and fast-forward only"
    else
      git -C "$PREFIX_DIR/repo" fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" ||
        die "could not fetch origin/$BRANCH"
      if git -C "$PREFIX_DIR/repo" show-ref --verify --quiet "refs/heads/$BRANCH"; then
        run git -C "$PREFIX_DIR/repo" switch "$BRANCH"
      else
        run git -C "$PREFIX_DIR/repo" switch --track -c "$BRANCH" "origin/$BRANCH"
      fi
      run git -C "$PREFIX_DIR/repo" branch --set-upstream-to="origin/$BRANCH" "$BRANCH"
      run git -C "$PREFIX_DIR/repo" merge --ff-only "origin/$BRANCH" ||
        die "repo branch $BRANCH could not be fast-forwarded; local changes were preserved"
    fi
  else
    run git -C "$PREFIX_DIR/repo" pull --ff-only -q || say "warning: repo not fast-forwardable; left as is"
  fi
else
  run git clone -q --branch "$BRANCH" "$REPO_URL" "$PREFIX_DIR/repo"
fi

if [ "${REPO_EXISTING:-0}" = 1 ]; then REPO="$PREFIX_DIR"; else REPO="$PREFIX_DIR/repo"; fi
# Licenses before anything else is downloaded (docs/licenses.md).
if [ "$DRY" = 1 ]; then
  say "[dry-run] would show the license review: python $REPO/scripts/licenses.py gate"
elif [ -f "$REPO/scripts/licenses.py" ]; then
  python "$REPO/scripts/licenses.py" gate || die "licenses not accepted; nothing else was downloaded. Review: python $REPO/scripts/licenses.py review (or re-run with --yes, plus --accept-unknown)"
fi
# Native GPU llama.cpp on the phone. Vulkan is the Xclipse path; Hexagon is for Qualcomm DSP.
phone_gpu_backend() {
  if [ -n "${FAMILIA_BACKEND:-${GPU:-}}" ]; then
    _g=${FAMILIA_BACKEND:-$GPU}
    [ "$_g" = cpu ] && _g=off
    echo "$_g"
    return
  fi
  if [ -e /system/lib64/libvulkan.so ]; then echo vulkan
  elif [ -e /dev/adsprpc-smd ] || [ -e /dev/adsprpc ] || [ -e /vendor/lib64/libcdsprpc.so ]; then echo hexagon
  elif [ -e "${PREFIX:-/data/data/com.termux/files/usr}/lib/libOpenCL.so" ] || [ -e /system/lib64/libOpenCL.so ]; then echo opencl
  else echo off
  fi
}
PHONE_GPU=$(phone_gpu_backend)
_tlib_auto=$(CDPATH='' cd -- "$(dirname -- "$0")/../lib" 2>/dev/null && pwd || true)
# shellcheck disable=SC1091
[ -f "$_tlib_auto/auto-install.sh" ] && . "$_tlib_auto/auto-install.sh"
if [ "$RUNTIME" = 1 ] && [ "$PHONE_GPU" != off ]; then
  _src=""
  for _c in "$REPO/code-bootstraps-llama.cpp" "$PREFIX_DIR/code-bootstraps-llama.cpp" "$HOME/code-bootstraps-llama.cpp"; do
    [ -f "$_c/scripts/build-termux.sh" ] && { _src=$_c; break; }
  done
  if [ -n "$_src" ]; then
    say "building llama.cpp natively with GPU=$PHONE_GPU"
    if [ "$DRY" = 1 ]; then
      say "[dry-run] GPU=$PHONE_GPU sh $_src/scripts/build-termux.sh"
    else
      _arch=$(uname -m)
      _bdir="$_src/build-termux-$_arch"
      if [ -x "$_bdir/bin/llama-server" ] && [ -e "$_bdir/bin/libggml-$PHONE_GPU.so" ] && [ "${FAMILIA_REBUILD_LLAMA:-0}" != 1 ]; then
        say "native GPU=$PHONE_GPU llama-server already built"
        familia_termux_llama_wrapper "$_bdir" "$PHONE_GPU" "\$HOME/familia/vulkan" "${PREFIX:-/data/data/com.termux/files/usr}" 2>/dev/null \
          || say "warning: could not refresh llama-server wrapper"
      elif [ "${FAMILIA_BUILD_LLAMA:-1}" != 0 ]; then
        (
          cd "$_src"
          JOBS=${JOBS:-2} GPU="$PHONE_GPU" FAMILIA_BACKEND="$PHONE_GPU" sh scripts/build-termux.sh
        ) || die "native GPU=$PHONE_GPU llama.cpp build failed"
      fi
      if [ ! -x "$_bdir/bin/llama-server" ] || [ ! -e "$_bdir/bin/libggml-$PHONE_GPU.so" ]; then
        say "native GPU=$PHONE_GPU build not ready; keeping the Termux llama-server"
      else
        familia_termux_llama_wrapper "$_bdir" "$PHONE_GPU" "\$HOME/familia/vulkan" "${PREFIX:-/data/data/com.termux/files/usr}" \
          || die "could not install llama-server wrapper"
        familia_termux_path_profile
      fi
    fi
  else
    say "no llama.cpp checkout; using the Termux llama-cpp package"
  fi
fi

# Every pinned part to its pin, together (scripts/sync_pins.py); again after each later git pull.
if [ "$DRY" = 1 ]; then
  say "[dry-run] would sync the pinned parts: python $REPO/scripts/sync_pins.py"
elif [ -f "$REPO/scripts/sync_pins.py" ]; then
  python "$REPO/scripts/sync_pins.py" --root "$REPO" || die "the pinned parts could not be synced (see above)"
  python "$REPO/scripts/sync_pins.py" --root "$REPO" --install-hooks || true
fi
SELF_REPO=$(cd "$(dirname "$0")/../.." 2>/dev/null && pwd || true)
MTMP=""
if [ -f "$REPO/scripts/host_measure.py" ]; then MREPO="$REPO"
elif [ "$DRY" = 1 ] && [ -n "$SELF_REPO" ] && [ -f "$SELF_REPO/scripts/host_measure.py" ]; then MREPO="$SELF_REPO"
elif [ "$DRY" = 1 ] && command -v curl >/dev/null 2>&1; then
  # Dry run has no clone; fetch the read-only measurer + graph into a temp dir and delete it after.
  MTMP=$(umask 077; mktemp -d "${TMPDIR:-${PREFIX:-}/tmp}/grz.XXXXXX" 2>/dev/null || true)
  [ -n "$MTMP" ] && { trap 'rm -rf -- "$MTMP"' EXIT; trap 'exit 130' INT HUP TERM; }
  if [ -n "$MTMP" ] && mkdir -p "$MTMP/scripts" && curl -fsSL "$RAW_URL/$BRANCH/scripts/host_measure.py" -o "$MTMP/scripts/host_measure.py" \
     && curl -fsSL "$RAW_URL/$BRANCH/graph.yaml" -o "$MTMP/graph.yaml"; then MREPO="$MTMP"
  else MREPO=""; say "warning: could not fetch host_measure.py from $BRANCH"; fi
NPSPEC=numpy; [ -n "$MREPO" ] && [ -f "$MREPO/scripts/cpu_level.py" ] && NPSPEC=$(python "$MREPO/scripts/cpu_level.py" --numpy-spec 2>/dev/null || echo numpy)
python -c 'import numpy' 2>/dev/null || run pip install --quiet "$NPSPEC" || say "note: numpy not installed (optional; pkg install python-numpy)"
else MREPO=""; fi
if [ -n "$MREPO" ]; then
  resolve_host_name "$REPO"
  MF=""; [ "$DRY" = 1 ] && MF=--dry-run
  python3 "$MREPO/scripts/host_measure.py" --name "$NAME" --kind phone --reserve-mib "$RESERVE_MIB" --graph "$MREPO/graph.yaml" $MF $FORCE_HOST || say "warning: host measurement failed"
  if [ "$DRY" != 1 ] && [ -f "$REPO/scripts/hostname_pin.py" ]; then
    python3 "$REPO/scripts/hostname_pin.py" set "$NAME" || say "warning: could not write hostname pin"
  fi
  if [ "$DRY" != 1 ]; then
    python3 -c 'import yaml' 2>/dev/null && { python3 "$REPO/scripts/validate_graph.py" --no-files --graph "$REPO/graph.yaml" || say "warning: graph validation reported problems"; }
  fi
else
  say "warning: host_measure.py unavailable; host not measured"
fi
[ -n "$MTMP" ] && rm -rf -- "$MTMP"
_tlib=$(CDPATH='' cd -- "$(dirname -- "$0")/../lib" 2>/dev/null && pwd || true)  # absent when downloaded standalone
# shellcheck disable=SC1091
[ -f "$_tlib/call-oneshot.sh" ] || _tlib="$REPO/install/lib"  # standalone download: use the checkout
. "$_tlib/call-oneshot.sh"
call_oneshot "$DRY" "$_tlib/oneshot.sh" "${SOURCE_ROOT:-}/install/lib/oneshot.sh" || die "one-shot graph step failed"
# shellcheck disable=SC1091
[ -f "$_tlib/auto-install.sh" ] && . "$_tlib/auto-install.sh"
if [ "$DRY" != 1 ] && [ -f "$_tlib/auto-install.sh" ]; then
  familia_generate_host_graph_checked "$REPO" "$NAME" say || die "private host graph generation failed"
fi

LAUNCH="${PREFIX:-/data/data/com.termux/files/usr}/bin/familia-start"
# Phones always require an API key (Brian 2026-11-02), loopback included: generate a 0600 key
# in ~/.config/familia/api.key once; the launcher uses it unless FAMILIA_API_KEY_FILE is set.
FAMILIA_KEY_DEFAULT="$HOME/.config/familia/api.key"
if [ "$DRY" = 1 ]; then say "[dry-run] generate $FAMILIA_KEY_DEFAULT (0600) if missing"
elif [ ! -e "$FAMILIA_KEY_DEFAULT" ] && [ ! -L "$FAMILIA_KEY_DEFAULT" ]; then
  if ! { ( umask 077; mkdir -p "$HOME/.config/familia" && _k=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n') && printf '%s' "$_k" > "$FAMILIA_KEY_DEFAULT.tmp.$$" ) \
    && chmod 600 "$FAMILIA_KEY_DEFAULT.tmp.$$" && mv -f "$FAMILIA_KEY_DEFAULT.tmp.$$" "$FAMILIA_KEY_DEFAULT"; }; then
    say "error: could not generate $FAMILIA_KEY_DEFAULT"; exit 1
  fi
  say "generated API key $FAMILIA_KEY_DEFAULT (0600); clients send Authorization: Bearer <key>"
fi
if [ "$DRY" = 1 ]; then say "[dry-run] write $LAUNCH"
else
  cat > "$LAUNCH" <<EOS
#!/data/data/com.termux/files/usr/bin/sh
# generated by familia install/termux/install.sh
command -v termux-wake-lock >/dev/null 2>&1 && termux-wake-lock
echo "familia-start: logs: this terminal (stdout/stderr)" >&2
VK="$VKDIR"; NGL="\${FAMILIA_NGL:-0}"
if [ -e /system/lib64/libvulkan.so ]; then
  mkdir -p "\$VK"
  ln -sf /system/lib64/libvulkan.so "\$VK/libvulkan.so"
  ln -sf /system/lib64/libvulkan.so "\$VK/libvulkan.so.1"
  export LD_LIBRARY_PATH="\$VK\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
  NGL="\${FAMILIA_NGL:-99}"
fi
if [ -z "\${FAMILIA_MODEL:-}" ]; then
  case ":\${PATH:-}:" in
    *":\$HOME/.local/bin:"*) ;;
    *) PATH="\$HOME/.local/bin\${PATH:+:\$PATH}" ;;
  esac
  export PATH
  exec sh "$REPO/start.sh" "\$@"
fi
echo "familia-start: deprecated: FAMILIA_MODEL builds a llama-server command line outside scripts/start_graph.py; removed in 0.7.0. Unset FAMILIA_MODEL to start from the host graph." >&2
M="\$FAMILIA_MODEL"; [ -f "\$M" ] || M="$PREFIX_DIR/models/\$FAMILIA_MODEL"
# Loopback by default. A key file (0600) is required on EVERY bind, loopback included (other
# Termux apps / adb on the same phone can reach 127.0.0.1).
# BEGIN familia-bind-check (extracted by tests/test_termux_bind_check.py)
is_loopback() {
  case "\$1" in
    localhost|::1|'[::1]') return 0 ;;
    127.*) ;;
    *) return 1 ;;
  esac
  # Strict dotted quad 127.a.b.c, decimal octets 0-255 (127.example / 127.0.0.1.evil are not loopback).
  _ip="\$1"; _n=0; _rest="\$_ip."
  while [ -n "\$_rest" ]; do
    _o="\${_rest%%.*}"; _rest="\${_rest#*.}"; _n=\$((_n+1))
    case "\$_o" in ''|*[!0-9]*) return 1 ;; esac
    [ \${#_o} -le 3 ] && [ "\$_o" -le 255 ] || return 1
  done
  [ "\$_n" -eq 4 ]
}
# Canonical store is instances/<port>/api-keys on Termux too (#419). api.key is only
# copied in on first start. There is no Termux-only lookup order.
_familia_shared_ok() {
  KF=\$1
  case "\$KF" in /storage|/storage/*|/sdcard|/sdcard/*|/mnt/sdcard|/mnt/sdcard/*|/mnt/user|/mnt/user/*|/mnt/media_rw|/mnt/media_rw/*|/data/media|/data/media/*|/data/local/tmp|/data/local/tmp/*) echo "familia-start: \$KF (resolved) is on shared/adb storage; refusing" >&2; exit 2 ;; esac
}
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
  # F-7: resolve first (a symlinked parent dir must not dodge the shared-storage check).
  _r=\$(realpath -e -- "\$KF" 2>/dev/null) || { echo "familia-start: \$KF does not resolve; refusing" >&2; exit 2; }
  KF="\$_r"
  # Same list as green-roomz config/shared-storage-prefixes.txt (duplicated on purpose: the
  # launcher is standalone; tests/test_termux_bind_check.py keeps them in sync).
  _familia_shared_ok "\$KF"
  [ -f "\$KF" ] || { echo "familia-start: \$KF is not a regular file" >&2; exit 2; }
  case "\$(stat -c %a "\$KF" 2>/dev/null)" in 600|400) ;; *) echo "familia-start: \$KF must be mode 0600" >&2; exit 2 ;; esac
  [ "\$(stat -c %u "\$KF" 2>/dev/null)" = "\$(id -u)" ] || { echo "familia-start: \$KF is not owned by you" >&2; exit 2; }
  # One token: no CR, no LF (incl. trailing newline), no whitespace. llama-server reads one key
  # per line and does not trim; install writes the legacy file with printf '%s'.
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
  _familia_shared_ok "\$KF"
  [ -f "\$KF" ] || { echo "familia-start: \$KF is not a regular file" >&2; exit 2; }
  case "\$(stat -c %a "\$KF" 2>/dev/null)" in 600|400) ;; *) echo "familia-start: \$KF must be mode 0600" >&2; exit 2 ;; esac
  [ "\$(stat -c %u "\$KF" 2>/dev/null)" = "\$(id -u)" ] || { echo "familia-start: \$KF is not owned by you" >&2; exit 2; }
  _all=\$(wc -c < "\$KF"); _nocr=\$(tr -d "\$(printf '\r')" < "\$KF" | wc -c)
  [ "\$_all" -eq "\$_nocr" ] || { echo "familia-start: \$KF contains CR/LF/whitespace (write it with printf '%s'); refusing" >&2; exit 2; }
  _ok=0
  while IFS= read -r _line || [ -n "\$_line" ]; do
    case "\$_line" in
      ''|'#'*) continue ;;
      *[[:space:]]*|*,*) echo "familia-start: \$KF contains CR/LF/whitespace (write it with printf '%s'); refusing" >&2; exit 2 ;;
    esac
    _ok=1
  done < "\$KF"
  [ "\$_ok" -eq 1 ] || { echo "familia-start: \$KF is empty; refusing" >&2; exit 2; }
  FAMILIA_KF="\$KF"
}
familia_key_args() { # sets positional-safe FAMILIA_KF or exits
  B="\${FAMILIA_BIND:-127.0.0.1}"; FAMILIA_KF=""
  # F-9: llama-server --host takes a bare IPv6 address: [::1] -> ::1.
  [ "\$B" = '[::1]' ] && B=::1
  # Brian 2026-11-02: key required on every bind, loopback included.
  _port="\${FAMILIA_PORT:-9941}"
  case "\$_port" in
    *[!0-9]*) echo "familia-start: FAMILIA_PORT must be a number; refusing" >&2; exit 2 ;;
  esac
  if [ "\$_port" -lt 1 ] || [ "\$_port" -gt 65535 ]; then
    echo "familia-start: FAMILIA_PORT must be 1-65535; refusing" >&2; exit 2
  fi
  _base="\${XDG_CONFIG_HOME:-\$HOME/.config}"
  _inst="\$_base/familia/instances/\$_port/api-keys"
  # Refuse shared storage before creating the canonical file (F-7).
  _familia_shared_ok "\$_inst"
  _legacy="\$HOME/.config/familia/api.key"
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
# F-6 + Boundary Reviewer items: FAMILIA_EXTRA (whitespace-split) and the launcher's own argv ("\$@") are checked
# token by token. If any token would override bind, port, auth, TLS or a path
# (--host* --port* --api-key* --ssl* --path*) the whole launch is refused, never stripped.
# set -f is turned on here and deliberately LEFT ON for the rest of the launcher: the exec
# below expands \${FAMILIA_EXTRA} unquoted and must not glob. Nothing after this relies on globbing.
familia_extra_check() {
  set -f
  for _t in \${FAMILIA_EXTRA:-} "\$@"; do
    case "\$_t" in
      --host*|--port*|--api-key*|--ssl*|--path*) echo "familia-start: token \$_t (FAMILIA_EXTRA or argv) would override bind/port/auth/TLS/path; refusing" >&2; exit 2 ;;
    esac
  done
}
# llama-server also reads LLAMA_API_KEY, LLAMA_ARG_API_KEY_FILE and every LLAMA_ARG_*: drop them
# so the caller's environment cannot add or swap a key or flags.
familia_env_scrub() {
  unset LLAMA_API_KEY LLAMA_ARG_API_KEY_FILE
  for _v in \$(env | sed -n 's/^\(LLAMA_ARG_[A-Za-z0-9_]*\)=.*/\1/p'); do unset "\$_v"; done
}
# END familia-bind-check
familia_key_args
familia_extra_check "\$@"
familia_env_scrub
# Same rule as graph_types server_tools: llama.cpp --tools is host-exec, so FAMILIA_EXTRA/argv
# may enable it only on a loopback bind (Boundary Reviewer, #541).
if ! is_loopback "\$B"; then
  for _t in \${FAMILIA_EXTRA:-} "\$@"; do
    case "\$_t" in --tools*) echo "familia-start: --tools (host-exec) is allowed only on a loopback bind; refusing" >&2; exit 2 ;; esac
  done
fi
# The launcher's own arguments (checked above) follow the key, exactly as given (#279 routing-extra-args).
[ -n "\$FAMILIA_KF" ] || { echo "familia-start: no API key; refusing" >&2; exit 2; }
set -- --api-key-file "\$FAMILIA_KF" "\$@"
# #630: reapply a saved --tools value after a crash or a hand-start that omits
# the flag. --tools none clears the save. A missing script keeps one-shot behavior.
# decide uses the same bind allowlist as the check above (127.0.0.1, ::1, localhost).
# Windows start.bat skips this hook.
_tp="$PREFIX_DIR/repo/scripts/tools_persist.py"
if [ -f "\$_tp" ]; then
  _act=\$(python3 "\$_tp" decide --bind "\$B" --port "\${FAMILIA_PORT:-9941}" -- "\$@" \${FAMILIA_EXTRA:-}) || exit \$?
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
case "\$B" in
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
      set -- "\$@" --ui-agent --ui-config '{"enableMcp":true}'
    fi
    ;;
esac
# Defaults from the 2026-10-10 A57 sweep (#34): 3 threads, flash-attn on; -ngl 99 on Vulkan (CPU ngl 0 on 0.6.0 collapses to <1 t/s tg).
# One-shot tier args (one token per line) override the default context.
_oa="\$HOME/.config/familia/llama.args"
if [ -f "\$_oa" ]; then
  while IFS= read -r _line || [ -n "\$_line" ]; do
    case "\$_line" in '') continue ;; esac
    set -- "\$@" "\$_line"
  done < "\$_oa"
fi
_th="$REPO/install/lib/tools-hook.sh"
if [ -f "\$_th" ]; then
  # shellcheck disable=SC1090
  . "\$_th"
  familia_android_tools_hook "\$B" || true
fi
exec llama-server -m "\$M" -ngl "\$NGL" -t "\${FAMILIA_THREADS:-3}" -fa "\${FAMILIA_FA:-on}" --host "\$B" --port "\${FAMILIA_PORT:-9941}" -c "\${FAMILIA_CTX:-128000}" "\$@" \${FAMILIA_EXTRA:-}
EOS
  chmod +x "$LAUNCH"
fi
# BEGIN familia-sshd-verify (extracted by tests)
# F-8: after writing the config, ask sshd itself for the effective settings (no restart here).
familia_sshd_verify() { # cfg
  # F-8b: evaluate with a connection spec so Match blocks apply (sshd -T alone skips them).
  # F-8c: once per loopback family (127.0.0.1 and ::1): a Match Address can differ per family.
  # v0.3 gap (documented, not fixed): Include'd files are not scanned by the awk Match check
  # below; sshd -T -C does evaluate them for these two specs.
  for _addr in 127.0.0.1 ::1; do
    _spec="user=$(id -un),addr=$_addr,host=localhost"
    _eff=$(sshd -T -C "$_spec" -f "$1" 2>&1) || { echo "error: sshd -T -C $_spec -f $1 failed: $_eff; not starting sshd" >&2; return 1; }
    printf '%s\n' "$_eff" | grep -qx 'passwordauthentication no' || { echo "error: sshd -T ($_addr): passwordauthentication is not 'no'; not starting sshd" >&2; return 1; }
    printf '%s\n' "$_eff" | grep -qx 'kbdinteractiveauthentication no' || { echo "error: sshd -T ($_addr): kbdinteractiveauthentication is not 'no'; not starting sshd" >&2; return 1; }
  done
  # Any Match block that turns an *Authentication method on (other users/addrs) is refused.
  # PubkeyAuthentication yes is the intended method and is allowed.
  _m=$(awk 'tolower($1)=="match"{m=1;next} m && tolower($1) ~ /authentication$/ && tolower($1)!="pubkeyauthentication" && tolower($2)=="yes"{print NR": "$0}' "$1") \
    || { echo "error: cannot read $1; not starting sshd" >&2; return 1; }
  [ -z "$_m" ] || { echo "error: Match block in $1 enables auth ($_m); not starting sshd" >&2; return 1; }
}
# END familia-sshd-verify
if [ "$SSHD" = 1 ]; then
  # Key auth only: disable passwords before sshd starts (idempotent).
  SSHD_CFG="${PREFIX:-/data/data/com.termux/files/usr}/etc/ssh/sshd_config"
  if [ "$DRY" = 1 ]; then say "[dry-run] set PasswordAuthentication no in $SSHD_CFG"
  else
    [ -f "$SSHD_CFG" ] || { say "error: $SSHD_CFG missing; not starting sshd"; exit 1; }
    # POSIX: no sed -i. Rewrite via temp + mv (Platform standing rule).
    _sshd_tmp=$(mktemp "${TMPDIR:-${PREFIX:-}/tmp}/familia-sshd.XXXXXX") \
      || { say "error: mktemp failed; not starting sshd"; exit 1; }
    sed -e 's/^[[:space:]#]*PasswordAuthentication[[:space:]].*$/PasswordAuthentication no/' \
        -e 's/^[[:space:]#]*KbdInteractiveAuthentication[[:space:]].*$/KbdInteractiveAuthentication no/' \
        "$SSHD_CFG" > "$_sshd_tmp" \
      || { rm -f "$_sshd_tmp"; say "error: sed rewrite of $SSHD_CFG failed"; exit 1; }
    mv "$_sshd_tmp" "$SSHD_CFG" || { rm -f "$_sshd_tmp"; say "error: mv onto $SSHD_CFG failed"; exit 1; }
    grep -q '^PasswordAuthentication no$' "$SSHD_CFG" || printf '\nPasswordAuthentication no\n' >> "$SSHD_CFG"
    grep -q '^KbdInteractiveAuthentication no$' "$SSHD_CFG" || printf 'KbdInteractiveAuthentication no\n' >> "$SSHD_CFG"
    familia_sshd_verify "$SSHD_CFG" || exit 1
  fi
  # A running sshd keeps its old config; it is not restarted here.
  run sshd
  say "sshd on port 8022 (key auth only; PasswordAuthentication no). Add your key to ~/.ssh/authorized_keys"
fi
if [ -d "$HOME/.termux/boot" ]; then
  say "Termux:Boot detected; to autostart, create $BOOT that exports FAMILIA_MODEL and runs familia-start"
fi
# `familia` on PATH: Termux's $PREFIX/bin is already on PATH, so this is just the 2-line shim.
if [ "$NOPATH" = 1 ]; then say "--no-path: no familia shim (later: sh $REPO/scripts/install-cli.sh)"
elif [ -f "$REPO/scripts/install-cli.sh" ]; then
  CF=""; [ "$DRY" = 1 ] && CF=--dry-run
  sh "$REPO/scripts/install-cli.sh" $CF | sed 's/^/  /' >&2 || say "warning: could not write the familia shim"
else say "[dry-run] write the familia shim: sh $REPO/scripts/install-cli.sh"; fi
# Charm gum (pkg or Charm Linux binary → $PREFIX/bin). Soft-fail.
if [ -f "$REPO/scripts/install-gum.sh" ]; then
  if [ "$DRY" = 1 ]; then
    say "[dry-run] would ensure gum: sh $REPO/scripts/install-gum.sh --dry-run"
  else
    sh "$REPO/scripts/install-gum.sh" --yes || say "warning: gum not installed; retry: sh $REPO/scripts/install-gum.sh"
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

# Full LFM3 + DFlash2 worker: coder, chat, vision, omni, and the DFlash2 draft.
_worker="$REPO/install/termux/worker/setup.sh"
if [ -f "$_worker" ]; then
  _wargs="--no-pkg --no-start --update"
  [ "$DRY" = 1 ] && _wargs="$_wargs --dry-run"
  [ "$PHONE_GPU" = off ] && _wargs="$_wargs --cpu"
  if [ -z "${FAMILIA_ACCEPT_LICENSES:-}" ] && ! ( : </dev/tty ) 2>/dev/null; then
    FAMILIA_ACCEPT_LICENSES=yes
    export FAMILIA_ACCEPT_LICENSES
  fi
  case "${FAMILIA_ACCEPT_LICENSES:-}" in
    yes|1|y|true) _wargs="$_wargs --yes" ;;
  esac
  [ -n "$NAME" ] && _wargs="$_wargs --name $NAME"
  say "installing the LFM3 coder, chat, VL, Omni, and DFlash2 worker"
  if [ "$DRY" = 1 ]; then
    say "[dry-run] sh $_worker $_wargs"
  else
    # shellcheck disable=SC2086
    FAMILIA_ROOT="$REPO" FW_GPU="$PHONE_GPU" FW_BUILD_LLAMA=0 sh "$_worker" $_wargs || die "LFM3 worker setup failed"
  fi
else
  say "warning: worker setup not found; LFM3 serve scripts were not written"
fi

say "done. Start the local graph: familia-start (same as: sh $REPO/start.sh --host ${NAME:-local} --yes)"
say "if familia on PATH is an old release tree: sh $REPO/scripts/install-cli.sh --force"
say "what now: run $REPO/familia for the Charm/gum home (Talk to the protomodel). Quick start: $REPO/QUICKSTART.md"
