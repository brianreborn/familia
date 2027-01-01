#!/bin/sh
# familia swarm worker setup for Android/Termux (A57, Note9, same scripts). Idempotent.
# usage: sh setup.sh [--name NAME] [--tier minicpm5|minicpm5+vl|minicpm5+vl+audio]
#        [--model minicpm5|lfm3|lfm25] [--model-file PATH] [--mode live|dry-run]
#        [--cpu] [--branch main] [--no-pkg] [--no-model] [--no-start]
#        [--enable-boot|--disable-boot] [--update] [--dry-run]
# --name is an optional override only. The name is resolved from a saved pin, then
# from the device model (note9, a57, …), and persisted to the hostname_pin path.
# Internet-only: models from pinned Hugging Face revisions (sha256 checked);
# familia checkout from GitHub; worker talks to GitHub and local llama servers on loopback.
# Memory policy (install/lib/model-tier.sh): LFM3 is the default text/coding model on every tier.
# LFM3 text, VL and audio stay available and swap in on demand (llama.cpp --models-max
# LRU across loopback servers). Sidecars reserve a small budget first and are never evicted.
# Never resets or deletes local git work (dirty tree is stashed, never popped, and reported).
# No tokens or keys ship in this overlay: gh login is an interactive device flow.
set -eu
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
source_libs
umask 077

NAME=""; MODEL_PIN=""; MODEL_FILE=""; MODE=""; CPU=0; BRANCH=main; NOPKG=0; NOMODEL=0; NOSTART=0
BOOT=""; DRY=0; UPDATE=0; TIER_FLAG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --name) shift; NAME=${1:-} ;;
    --tier) shift; TIER_FLAG=${1:-}; FW_TIER=$TIER_FLAG; export FW_TIER ;;
    --model) shift; MODEL_PIN=${1:-} ;;
    --small) MODEL_PIN=lfm3; FW_DEVICE_TIER=small; export FW_DEVICE_TIER ;;
    --model-file) shift; MODEL_FILE=${1:-} ;;
    --mode) shift; MODE=${1:-} ;;
    --cpu) CPU=1 ;;
    --branch) shift; BRANCH=${1:-} ;;
    --no-pkg) NOPKG=1 ;;
    --no-model) NOMODEL=1 ;;
    --no-start) NOSTART=1 ;;
    --enable-boot) BOOT=on ;;
    --disable-boot) BOOT=off ;;
    --vision) warn "--vision is not opt-in; VL stays on disk and is preloaded or swapped in when the primary budget allows" ;;
    --update) UPDATE=1; NOSTART=1 ;;
    --dry-run|-n) DRY=1 ;;
    --yes|-y) FAMILIA_ACCEPT_LICENSES=yes; FAMILIA_ONESHOT_YES=1; export FAMILIA_ACCEPT_LICENSES FAMILIA_ONESHOT_YES ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown flag $1 (see --help)" ;;
  esac
  shift
done
run() { if [ "$DRY" = 1 ]; then say "[dry-run] $*"; else "$@"; fi; }
tty_ok() { [ -t 0 ] || ( : </dev/tty ) 2>/dev/null; }
ask() {
  [ "$UPDATE" = 1 ] && return 1
  case "$1" in
    Accept\ the\ license*)
      case "${FAMILIA_ACCEPT_LICENSES:-}" in
        yes|1|y|true) return 0 ;;
      esac
      ;;
    *)
      case "${FAMILIA_ACCEPT_LICENSES:-}" in
        yes|1|y|true) return 1 ;;
      esac
      ;;
  esac
  tty_ok || die "needs a real terminal to answer: $1"
  printf '%s [y/N] ' "$1" >&2
  if [ -t 0 ]; then read -r a || a=n; else read -r a </dev/tty || a=n; fi
  case "$a" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

# ---- 0. detect --------------------------------------------------------------------------------
is_termux || die "not Termux (set FW_ALLOW_NON_TERMUX=1 only for tests)"
arch=$(uname -m 2>/dev/null || echo ?)
case "$arch" in aarch64|arm64) ;; *) [ "${FW_ALLOW_NON_TERMUX:-0}" = 1 ] || die "arch $arch, need aarch64" ;; esac
# Libraries ship in the installed worker ($HERE/lib or $FW_DIR/lib) and in a
# checkout two levels up ($HERE/../../lib). --update keeps the models and tier
# already on disk: it does not run the one-shot confirm or abort on a low reading.
if [ "$UPDATE" = 1 ]; then
  say "update: keeping the installed models and tier; regenerating serve scripts"
else
  _wlib=""
  for _c in "$HERE/lib" "$FW_DIR/lib" "$HERE/../../lib"; do
    if [ -f "$_c/oneshot.sh" ] && [ -f "$_c/call-oneshot.sh" ]; then
      _wlib=$(CDPATH='' cd -- "$_c" && pwd) || _wlib=""
      if [ -n "$_wlib" ]; then break; fi
    fi
  done
  [ -n "$_wlib" ] || die "install/lib not found (looked in $HERE/lib, $FW_DIR/lib, $HERE/../../lib)"
  # shellcheck disable=SC1091
  . "$_wlib/call-oneshot.sh"
  call_oneshot "$DRY" "$_wlib/oneshot.sh" || die "one-shot graph step failed"
fi
AVAIL=$(mem_avail_mib)
say "state: arch=$arch android=$(getprop ro.build.version.release 2>/dev/null || echo ?) mem_avail_mib=${AVAIL:--} prefix=$FW_PREFIX home=$FW_HOME"
free_kb=$(df -Pk "$FW_HOME" 2>/dev/null | awk 'NR==2{print $4}')
[ -z "${free_kb:-}" ] || [ "$free_kb" -gt 5000000 ] || warn "only $((free_kb/1024)) MiB free in HOME; the full model set is about 4350 MiB on disk"

# --name / FW_NAME is an optional override; otherwise reuse the saved pin or
# derive from the device model. Never prompt.
if [ "$DRY" = 0 ]; then mkdir -p "$FW_STATE"; fi
if [ -n "$NAME" ]; then
  NAME=$(host_name_resolve "$NAME") || die "bad worker name '$NAME' (a-z 0-9 _-, max 32)"
else
  NAME=$(host_name_resolve) || die "could not resolve a worker name (no saved pin, no device model); pass --name once to set it"
fi
say "worker name: $NAME (pin $(host_pin_path))"

if [ -n "$MODEL_PIN" ]; then
  model_field "$MODEL_PIN" file >/dev/null || die "unknown model '$MODEL_PIN'"
  case "$MODEL_PIN" in
    minicpm5) FW_TEXT_KEY=minicpm5; export FW_TEXT_KEY ;;
    lfm3) : ;;  # LFM3 is the default text on every tier (Brian 2026-12-09).
    lfm25) warn "lfm25 is an optional text model, not part of the default stack; it will be installed if requested" ;;
    sidecar-*) die "sidecar '$MODEL_PIN' has no weights to install (reserved slot)" ;;
  esac
fi
[ -z "$MODE" ] && MODE=$(cfg_get mode "")
case "$MODE" in ""|live|dry-run) ;; *) die "--mode must be live or dry-run" ;; esac

# Device tier (small|medium|large from MemTotal; FW_DEVICE_TIER overrides) picks the per-tier
# serve settings in install/lib/model-profiles.tsv and the default text key.
if [ -z "${FW_DEVICE_TIER:-}" ]; then FW_DEVICE_TIER=$(device_tier); fi
export FW_DEVICE_TIER
DEVICE_TIER=$FW_DEVICE_TIER
say "device tier: $DEVICE_TIER (MemTotal $(mem_total_mib) MiB; phone budget $(phone_budget_mib "$DEVICE_TIER") MiB); default text: $(default_text_key)"
TIER=$(stack_label "$AVAIL")
PRELOAD=$(preload_primaries "$AVAIL")
MMAX=$(models_max "$AVAIL")
REASON=$(stack_pick_reason "${AVAIL:--}" "$TIER")
say "label: $TIER  models-max $MMAX  preload: $PRELOAD  default text: $(default_text_key)"
say "$REASON"
say "models (disk / estimated runtime, not measured on the phones; class primary|sidecar):"
for k in $(model_keys); do
  _f=$(model_field "$k" file)
  [ -n "$_f" ] || _f="(reserved, no weights yet)"
  printf 'fw:   %s  class=%s  %s MiB disk, ~%s MiB RAM est, ctx %s  %s\n' \
    "$k" "$(model_class "$k")" "$(model_disk_mib "$k")" "$(model_ram_est_mib "$k")" "$(model_field "$k" ctx)" "$_f" >&2
done
say "sidecar budget $(sidecar_budget_mib) MiB is reserved first; primary budget $(primary_budget_mib) MiB after $(stack_headroom_mib) MiB headroom."

# ---- 1. packages ------------------------------------------------------------------------------
if [ "$NOPKG" = 0 ]; then
  need=""
  for c in git:git gh:gh python3:python curl:curl tmux:tmux llama-server:llama-cpp termux-battery-status:termux-api timeout:coreutils pgrep:procps awk:gawk tar:tar; do
    cmd=${c%%:*}; pk=${c#*:}
    have "$cmd" || need="$need $pk"
  done
  if [ -n "$need" ]; then
    say "installing:$need"
    if have pkg; then run pkg install -y $need || warn "pkg install had errors; re-run after 'pkg update' or 'termux-change-repo'"
    else warn "no pkg; install manually:$need"; fi
  fi
  if [ -d /system/lib64 ] && have pkg && ! pkg list-installed 2>/dev/null | grep -q '^llama-cpp-backend-vulkan'; then
    pkg show llama-cpp-backend-vulkan >/dev/null 2>&1 && run pkg install -y llama-cpp-backend-vulkan || true
  fi
  have termux-battery-status && true || warn "Termux:API not usable; battery/thermal falls back to sysfs. Add-on app must match Termux signing (GitHub build -> termux-api GitHub release)."
fi
for c in git python3 curl; do have "$c" || [ "$DRY" = 1 ] || die "missing $c"; done
have llama-server || [ "$DRY" = 1 ] || die "no llama-server (pkg install llama-cpp)"
# Build llama.cpp on this phone with the GPU backend the device can use.
# Vulkan is preferred (Xclipse). Hexagon is used on Qualcomm DSP phones. OpenCL is next.
phone_gpu_backend() {
  if [ "$CPU" = 1 ]; then echo off; return; fi
  if [ -n "${FW_GPU:-${FAMILIA_BACKEND:-${GPU:-}}}" ]; then
    echo "${FW_GPU:-${FAMILIA_BACKEND:-$GPU}}"
    return
  fi
  if [ -e /system/lib64/libvulkan.so ]; then echo vulkan
  elif [ -e /dev/adsprpc-smd ] || [ -e /dev/adsprpc ] || [ -e /vendor/lib64/libcdsprpc.so ]; then echo hexagon
  elif [ -e "${PREFIX:-/data/data/com.termux/files/usr}/lib/libOpenCL.so" ] || [ -e /system/lib64/libOpenCL.so ]; then echo opencl
  else echo off
  fi
}
phone_llama_src() {
  for _c in "${FAMILIA_ROOT:-}/code-bootstraps-llama.cpp" "${FAMILIA_ROOT:-}/repo/code-bootstraps-llama.cpp" \
            "${REPO:-}/code-bootstraps-llama.cpp" "${FW_HOME:-}/familia/code-bootstraps-llama.cpp" \
            "${FW_HOME:-}/code-bootstraps-llama.cpp"; do
    [ -f "$_c/scripts/build-termux.sh" ] && { echo "$_c"; return 0; }
  done
  return 1
}
FW_GPU_BACKEND=$(phone_gpu_backend)
export FW_GPU_BACKEND
if [ "$FW_GPU_BACKEND" != off ]; then
  _src=$(phone_llama_src || true)
  if [ -n "$_src" ]; then
    if [ "$DRY" = 1 ]; then
      say "[dry-run] GPU=$FW_GPU_BACKEND sh $_src/scripts/build-termux.sh"
    else
      _bdir="$_src/build-termux-$arch"
      if [ -x "$_bdir/bin/llama-server" ] && [ -e "$_bdir/bin/libggml-$FW_GPU_BACKEND.so" ] && [ "${FAMILIA_REBUILD_LLAMA:-0}" != 1 ]; then
        say "native GPU=$FW_GPU_BACKEND llama-server already built"
        mkdir -p "$FW_PREFIX/bin" "$FW_HOME/.local/bin"
        if [ -e "$FW_PREFIX/bin/llama-server" ] && [ ! -L "$FW_PREFIX/bin/llama-server" ]; then
          cp -n "$FW_PREFIX/bin/llama-server" "$FW_PREFIX/bin/llama-server.pkg" 2>/dev/null || true
        fi
        cat > "$FW_HOME/.local/bin/llama-server" <<EOF
#!/data/data/com.termux/files/usr/bin/sh
VK="\$HOME/familia/vulkan"
export LD_LIBRARY_PATH="\$VK:$_bdir/bin\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
exec "$_bdir/bin/llama-server" "\$@"
EOF
        chmod 755 "$FW_HOME/.local/bin/llama-server"
        cp "$FW_HOME/.local/bin/llama-server" "$FW_PREFIX/bin/llama-server"
        PATH="$FW_HOME/.local/bin:$FW_PREFIX/bin:$PATH"
        export PATH
      elif [ "${FW_BUILD_LLAMA:-1}" = 0 ]; then
        say "native GPU=$FW_GPU_BACKEND build not ready; keeping the installed llama-server"
      else
      say "building llama.cpp on this phone with GPU=$FW_GPU_BACKEND"
      if ( cd "$_src" && GPU="$FW_GPU_BACKEND" FAMILIA_BACKEND="$FW_GPU_BACKEND" sh scripts/build-termux.sh ); then
        _bdir="$_src/build-termux-$arch"
        if [ -x "$_bdir/bin/llama-server" ] && [ -e "$_bdir/bin/libggml-$FW_GPU_BACKEND.so" ]; then
          mkdir -p "$FW_PREFIX/bin" "$FW_HOME/.local/bin"
          if [ -e "$FW_PREFIX/bin/llama-server" ] && [ ! -L "$FW_PREFIX/bin/llama-server" ]; then
            cp -n "$FW_PREFIX/bin/llama-server" "$FW_PREFIX/bin/llama-server.pkg" 2>/dev/null || true
          fi
          cat > "$FW_HOME/.local/bin/llama-server" <<EOF
#!/data/data/com.termux/files/usr/bin/sh
VK="\$HOME/familia/vulkan"
export LD_LIBRARY_PATH="\$VK:$_bdir/bin\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
exec "$_bdir/bin/llama-server" "\$@"
EOF
          chmod 755 "$FW_HOME/.local/bin/llama-server"
          cp "$FW_HOME/.local/bin/llama-server" "$FW_PREFIX/bin/llama-server"
          PATH="$FW_HOME/.local/bin:$FW_PREFIX/bin:$PATH"
          export PATH
        fi
      else
        warn "native GPU=$FW_GPU_BACKEND llama.cpp build failed; keeping the installed llama-server"
      fi
      fi
    fi
  else
    warn "no llama.cpp checkout; using the installed llama-server"
  fi
fi
if have llama-server && [ "$FW_GPU_BACKEND" = vulkan ]; then
  _vkdir="${FW_HOME}/.cache/familia-vulkan"
  mkdir -p "$_vkdir" 2>/dev/null || true
  if [ -e /system/lib64/libvulkan.so ]; then
    ln -sf /system/lib64/libvulkan.so "$_vkdir/libvulkan.so" 2>/dev/null || true
    ln -sf /system/lib64/libvulkan.so "$_vkdir/libvulkan.so.1" 2>/dev/null || true
  fi
  _devs=$(LD_LIBRARY_PATH="$_vkdir${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" llama-server --list-devices 2>&1 || true)
  printf '%s\n' "$_devs" | grep -qi vulkan || warn "llama-server does not list a Vulkan device"
  unset _vkdir _devs
fi
# MiniCPM5-1B GGUF architecture is llama; LFM3 / VL / Audio are lfm3. Termux llama-cpp 1.1.1
# already lists both. The worker builds the pinned llama.cpp with the phone GPU backend.

# ---- 2. GitHub auth (interactive device flow) -------------------------------------------------
LOGIN=""
if have gh; then
  if gh auth status -h github.com >/dev/null 2>&1; then
    LOGIN=$(gh api user -q .login 2>/dev/null || true)
    say "gh: logged in (login recorded in $FW_STATE/login; not shipped)"
  elif [ "$DRY" = 1 ]; then say "[dry-run] would run: gh auth login (device flow, GH_CONFIG_DIR=$GH_CONFIG_DIR)"
  elif [ "$UPDATE" = 1 ]; then warn "gh not logged in; skip login on --update (re-run setup.sh interactively)"
  elif ! tty_ok; then warn "gh not logged in; skip interactive login (re-run setup.sh on a terminal)"
  else
    say "gh not logged in. Starting device flow: open the URL it prints, enter the code, log in as the swarm RUNNER account (not the repo owner)."
    mkdir -p "$GH_CONFIG_DIR"; chmod 700 "$GH_CONFIG_DIR" "$SWARM_DIR"
    gh auth login --hostname github.com --git-protocol https --web || warn "gh login did not finish; re-run setup.sh"
    LOGIN=$(gh api user -q .login 2>/dev/null || true)
  fi
fi
OWNER=$(gh api "repos/$REPO_SLUG" -q .owner.login 2>/dev/null || echo "${REPO_SLUG%%/*}")
if [ -n "$LOGIN" ] && [ "$LOGIN" = "$OWNER" ]; then
  warn "gh login is the repo owner; swarm-pull refuses live mode for the owner. Run: GH_CONFIG_DIR=$GH_CONFIG_DIR gh auth logout, then re-run setup.sh as the runner account."
fi
[ "$DRY" = 1 ] || { [ -n "$LOGIN" ] && { mkdir -p "$FW_STATE"; printf '%s\n' "$LOGIN" > "$FW_STATE/login"; chmod 600 "$FW_STATE/login"; } || true; }

# ---- 3. familia checkout (fast-forward only; never reset) -------------------------------------
REPO=$(repo_dir)
if [ -d "$REPO/.git" ]; then
  git -C "$REPO" fetch -q origin 2>/dev/null || warn "fetch failed (offline?); using the local checkout"
  cur=$(git -C "$REPO" branch --show-current 2>/dev/null || true)
  dirty=$(git -C "$REPO" status --porcelain 2>/dev/null | wc -l | tr -d ' ')
  say "repo $REPO branch=${cur:-detached} head=$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null) dirty=$dirty"
  if [ "$cur" != "$BRANCH" ]; then
    warn "checkout is on '${cur:-detached}', not $BRANCH: left as is (no switch). The worker uses scripts from this tree."
  elif ! git -C "$REPO" rev-parse -q --verify "origin/$BRANCH" >/dev/null; then
    warn "no origin/$BRANCH ref; left as is"
  elif [ "$dirty" != 0 ]; then
    say "local changes in $REPO kept; not fast-forwarding"
  elif git -C "$REPO" merge-base --is-ancestor HEAD "origin/$BRANCH" 2>/dev/null; then
    if [ "$(git -C "$REPO" rev-parse HEAD)" != "$(git -C "$REPO" rev-parse "origin/$BRANCH")" ]; then
      if [ "$dirty" != 0 ]; then
        ts=$(date +%Y%m%d-%H%M%S)
        run git -C "$REPO" stash push -u -m "familia-worker-setup-$ts" || die "could not stash; nothing changed"
        warn "stashed $dirty local change(s) as 'familia-worker-setup-$ts' (not popped). Restore: git -C $REPO stash list"
      fi
      run git -C "$REPO" merge --ff-only "origin/$BRANCH" || warn "fast-forward failed; left as is"
    else say "repo up to date"; fi
  else
    warn "local $BRANCH has commits not on origin (or diverged): not touched. Review: git -C $REPO log origin/$BRANCH..HEAD"
  fi
else
  [ -e "$REPO" ] && [ -n "$(ls -A "$REPO" 2>/dev/null)" ] && die "$REPO exists and is not a git checkout; move it aside"
  run mkdir -p "$(dirname "$REPO")"
  say "cloning $REPO_URL (shallow, sparse: $SPARSE_PATHS)"
  if [ "$DRY" = 1 ]; then say "[dry-run] git clone --depth 1 --filter=blob:none --sparse --branch $BRANCH $REPO_URL $REPO"
  elif git clone --depth 1 --filter=blob:none --sparse --branch "$BRANCH" --single-branch "$REPO_URL" "$REPO"; then
    # graph.yaml is a file; cone mode would reject it. --no-cone + disable-if-empty fallback.
    if ! git -C "$REPO" sparse-checkout init --no-cone || ! git -C "$REPO" sparse-checkout set --skip-checks /scripts/swarm /install /graph.yaml; then
      warn "sparse-checkout set failed; disabling sparse to keep a usable tree"
      git -C "$REPO" sparse-checkout disable 2>/dev/null || true
    fi
    if [ ! -f "$REPO/scripts/swarm/swarm-pull" ]; then
      warn "sparse clone is missing swarm-pull; falling back to a shallow full clone"
      rm -rf "$REPO"
      git clone --depth 1 --branch "$BRANCH" --single-branch "$REPO_URL" "$REPO" || die "clone failed"
    fi
  elif git clone --depth 1 --branch "$BRANCH" --single-branch "$REPO_URL" "$REPO"; then
    warn "sparse clone failed; used a shallow full clone"
  else
    die "clone failed"
  fi
fi
SP_SRC="$REPO/scripts/swarm/swarm-pull"
if [ ! -f "$SP_SRC" ]; then
  if [ "$UPDATE" = 1 ]; then
    warn "$SP_SRC missing; keeping the installed copy and regenerating serve scripts"
  elif [ "$DRY" != 1 ]; then
    die "$SP_SRC missing; the checkout is not familia main"
  fi
fi

# Keep a copy of the worker scripts and install/lib next to the installed worker
# so start.sh and the serve scripts use this checkout's phone_graph.py.
if [ "$DRY" = 0 ]; then
  mkdir -p "$FW_DIR/lib"
  _wsrc="$REPO/install/termux/worker"
  [ -d "$_wsrc" ] || _wsrc="$HERE"
  if [ "$(CDPATH= cd -- "$_wsrc" && pwd)" != "$(CDPATH= cd -- "$FW_DIR" && pwd)" ]; then
    for f in "$_wsrc/"*; do
      [ -f "$f" ] || continue
      base=$(basename "$f")
      cp -f "$f" "$FW_DIR/$base.tmp" && mv -f "$FW_DIR/$base.tmp" "$FW_DIR/$base"
    done
    chmod 755 "$FW_DIR/"*.sh 2>/dev/null || true
  fi
  if [ -f "$MODEL_CATALOG" ]; then
    if [ -d "$MODEL_TIER_DIR" ]; then
      for f in "$MODEL_TIER_DIR/"*; do
        [ -f "$f" ] || continue
        base=$(basename "$f")
        cp -f "$f" "$FW_DIR/lib/$base.tmp" && mv -f "$FW_DIR/lib/$base.tmp" "$FW_DIR/lib/$base"
      done
      chmod 755 "$FW_DIR/lib/"*.sh 2>/dev/null || true
    fi
  fi
fi

# ---- 4. models (sha256 verified; Hugging Face default, local file if present) -----------------
mkdir -p "$MODEL_DIR" 2>/dev/null || true
sha_ok() { # sha_ok PATH SHA BYTES
  [ -f "$1" ] && [ "$(wc -c < "$1" | tr -d ' ')" = "$3" ] && [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ]
}
fetch_blob() { # fetch_blob PATH SHA BYTES URL LICENSE LICURL LABEL
  _path=$1; _sha=$2; _bytes=$3; _url=$4; _lic=$5; _licurl=$6; _label=$7
  if [ -f "$_path" ] && [ -f "$_path.verified" ] && [ "$(cat "$_path.verified")" = "$_sha:$_bytes" ]; then
    say "$_label present, previously verified: $_path"
    return 0
  fi
  if [ -f "$_path" ] && sha_ok "$_path" "$_sha" "$_bytes"; then
    [ "$DRY" = 1 ] || printf '%s:%s' "$_sha" "$_bytes" > "$_path.verified"
    say "$_label verified: $_path"
    return 0
  fi
  if [ -n "$MODEL_FILE" ] && [ -f "$MODEL_FILE" ] && [ "$(basename "$MODEL_FILE")" = "$(basename "$_path")" ]; then
    say "verifying --model-file $MODEL_FILE ..."
    if sha_ok "$MODEL_FILE" "$_sha" "$_bytes"; then
      run cp "$MODEL_FILE" "$_path.part" && run mv "$_path.part" "$_path"
      [ "$DRY" = 1 ] || printf '%s:%s' "$_sha" "$_bytes" > "$_path.verified"
      return 0
    else warn "$MODEL_FILE fails sha256/size; ignored"; fi
  fi
  _base=$(basename "$_path")
  _found="$_path $FW_HOME/storage/downloads/$_base $FW_HOME/$_base"
  for c in "$FW_HOME/.local/share/gguf/models/general/$_base" \
           "$FW_HOME/.local/share/gguf/models/draft/$_base" \
           "$FW_HOME/.local/share/gguf/models-inactive/general/$_base" \
           "$FW_HOME/.config/familia/models/$_base" \
           "$FW_HOME/.local/share/gguf/models-optional/"*/"$_base"; do
    [ -f "$c" ] && _found="$_found $c"
  done
  for c in $_found; do
    [ -f "$c" ] || continue
    say "verifying $c ..."
    if sha_ok "$c" "$_sha" "$_bytes"; then
      if [ "$c" != "$_path" ]; then
        run mkdir -p "$(dirname "$_path")"
        if [ "$DRY" = 1 ]; then say "[dry-run] link $c $_path"
        elif ln "$c" "$_path" 2>/dev/null || ln -s "$c" "$_path" 2>/dev/null; then :
        else run cp "$c" "$_path.part" && run mv "$_path.part" "$_path"; fi
      fi
      [ "$DRY" = 1 ] || printf '%s:%s' "$_sha" "$_bytes" > "$_path.verified"
      return 0
    else warn "$c fails sha256/size; ignored"; fi
  done
  if [ "$UPDATE" = 1 ]; then
    warn "$_label not on device; --update will not download $(mib_of "$_bytes") MiB. Re-run setup.sh interactively."
    return 1
  fi
  say "download $_label from the pinned Hugging Face revision: $(mib_of "$_bytes") MiB"
  say "license $_lic: $_licurl"
  if [ "$DRY" = 1 ]; then say "[dry-run] would ask: accept license, then download $_url"; return 0; fi
  if ask "Accept the license ($_lic) and download $(mib_of "$_bytes") MiB for $_label?"; then
    run nice -n 10 curl -fL --retry 3 --retry-delay 5 -C - -o "$_path.part" "$_url" || { warn "download failed for $_label (re-run resumes)"; return 1; }
    if sha_ok "$_path.part" "$_sha" "$_bytes"; then
      mv "$_path.part" "$_path"; printf '%s:%s' "$_sha" "$_bytes" > "$_path.verified"
      return 0
    fi
    rm -f "$_path.part"
    warn "sha256/size mismatch for $_label (removed the partial file)"
    return 1
  fi
  warn "license not accepted for $_label; skipped"
  return 1
}

install_key() {
  # install_key KEY — GGUF + mmproj if listed. Skip reserved sidecar slots with no file.
  _k=$1
  _f=$(model_field "$_k" file)
  if [ -z "$_f" ]; then
    say "skip $_k: reserved $(model_class "$_k") slot, no weights on the phones yet"
    return 0
  fi
  fetch_blob "$(model_path "$_k")" "$(model_field "$_k" sha256)" "$(model_field "$_k" bytes)" \
    "$(model_field "$_k" url)" "$(model_field "$_k" license)" "$(model_field "$_k" license_url)" "$_k" || return 1
  _mp=$(model_field "$_k" mmproj_file)
  if [ -n "$_mp" ]; then
    fetch_blob "$(mmproj_path "$_k")" "$(model_field "$_k" mmproj_sha256)" "$(model_field "$_k" mmproj_bytes)" \
      "$(model_field "$_k" mmproj_url)" "$(model_field "$_k" license)" "$(model_field "$_k" license_url)" "$_k-mmproj" || return 1
  fi
  return 0
}

free_mib() { df -Pk "$FW_HOME" 2>/dev/null | awk 'NR==2{print int($4/1024)}'; }
SLACK_MIB=${FW_DISK_SLACK_MIB:-1024}

if [ "$NOMODEL" = 1 ]; then say "model step skipped (--no-model)"
else
  # Install default text, then LFM3 text/VL/audio while free space stays above slack.
  # Sidecars with no file are skipped by install_key.
  want=""
  [ -n "$MODEL_PIN" ] && want="$MODEL_PIN"
  for k in $(stack_install_order); do
    case " $want " in *" $k "*) ;; *) want="$want $k" ;; esac
  done
  for k in $want; do
    need=$(model_disk_mib "$k")
    havef=0
    [ -f "$(model_path "$k").verified" ] && havef=1
    if [ "$havef" = 0 ]; then
      fr=$(free_mib)
      if [ -n "$fr" ] && [ "$fr" -lt $((need+SLACK_MIB)) ]; then
        warn "skip $k: need ${need} MiB plus ${SLACK_MIB} MiB slack, only ${fr} MiB free"
        continue
      fi
    fi
    install_key "$k" || warn "could not install $k"
  done
  # The fleet graph names these locations. Link the installed blobs there.
  link_graph_model() { # link_graph_model SRC DEST
    [ -f "$1" ] || return 0
    [ "$1" = "$2" ] && return 0
    if [ -e "$2" ] || [ -L "$2" ]; then
      if [ "$(readlink -f "$2" 2>/dev/null || echo "$2")" = "$(readlink -f "$1" 2>/dev/null || echo "$1")" ]; then
        return 0
      fi
      return 0
    fi
    run mkdir -p "$(dirname "$2")"
    if [ "$DRY" = 1 ]; then
      say "[dry-run] ln -s $1 $2"
    else
      ln -s "$1" "$2" 2>/dev/null || ln "$1" "$2" 2>/dev/null || cp -f "$1" "$2"
    fi
  }
  _g="$FW_HOME/.local/share/gguf"
  link_graph_model "$(model_path lfm3dflash2)" "$_g/models/draft/LFM3-1.7B-DFlash2-Q4_K_M.gguf"
  link_graph_model "$(model_path lfm3vl)" "$_g/models-optional/lfm3-vl/LFM3-VL-2B-Q4_K_M.gguf"
  link_graph_model "$(mmproj_path lfm3vl)" "$_g/models-optional/lfm3-vl/mmproj-LFM3-VL-2B-Q8_0.gguf"
  link_graph_model "$(model_path lfm3omni)" "$_g/models-optional/lfm3-omni/LFM3-Omni-2B-Q4_K_M.gguf"
  link_graph_model "$(mmproj_path lfm3omni)" "$_g/models-optional/lfm3-omni/mmproj-LFM3-Omni-2B-Q8_0.gguf"
  link_graph_model "$(model_path lfm3)" "$_g/models/general/LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf"
  unset _g
fi

# ---- 5. server keys, vulkan shim, serve + loop scripts ---------------------------------------
ensure_key() {
  _kf=$(key_file_for "$1")
  _kd=$(dirname "$_kf")
  if [ ! -s "$_kf" ] && [ "$DRY" = 0 ]; then
    mkdir -p "$_kd"; chmod 700 "$_kd"
    k=$(head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'); printf '%s' "$k" > "$_kf.tmp.$$"; chmod 600 "$_kf.tmp.$$"; mv "$_kf.tmp.$$" "$_kf"; k=""
    say "generated API key at $_kf (0600)"
  fi
}
TEXT_PORT=$(fw_text_port)
VIS_PORT=$(fw_vision_port "$NAME")
AUD_PORT=$(fw_audio_port "$NAME")
for _p in "$TEXT_PORT" "$VIS_PORT" "$AUD_PORT"; do
  if fw_port_reserved "$_p"; then
    die "port $_p is reserved (Polyglos / familia / Termux services). Set FW_PORT / FW_VISION_PORT / FW_AUDIO_PORT."
  fi
done
ensure_key "$TEXT_PORT"
ensure_key "$VIS_PORT"
ensure_key "$AUD_PORT"
FW_KEY_FILE=$(key_file_for "$TEXT_PORT")

VK="$FAMILIA_ROOT/vulkan"; NGL=0
if [ "$CPU" = 0 ] && [ -e /system/lib64/libvulkan.so ]; then
  run mkdir -p "$VK"; run ln -sf /system/lib64/libvulkan.so "$VK/libvulkan.so"; run ln -sf /system/lib64/libvulkan.so "$VK/libvulkan.so.1"; NGL=99
fi
[ "$CPU" = 1 ] && [ "$DRY" = 0 ] && printf 'cpu\n' > "$FW_STATE/backend"
[ "$CPU" = 0 ] && [ "$DRY" = 0 ] && printf 'auto\n' > "$FW_STATE/backend"
run mkdir -p "$SWARM_DIR/logs" "$FW_STATE"; run chmod 700 "$SWARM_DIR"

write_serve() {
  # write_serve ROLE KEY PORT
  _role=$1; _key=$2; _port=$3
  _gg=$(model_path "$_key")
  _mm=$(mmproj_path "$_key" || true)
  _ctx=$(model_field "$_key" ctx)
  _kf=$(key_file_for "$_port")
  _script="$SWARM_DIR/serve-${_role}.sh"
  _mmflag=""
  _mmarg=""
  [ -n "$_mm" ] && _mmflag="--mmproj \"$_mm\"" && _mmarg="--mmproj \"$_mm\""
  # launch_flags bakes sampler flags and, for text/coding keys, the read-only
  # --tools grant. Each role gets its own script, so swapping LFM3 in for MiniCPM5
  # starts a script that still has the grant. Does not read FAMILIA_NODE_TYPE.
  _samp=$(launch_flags "$_key")
  # Tier profile: the tier's think value replaces --reasoning; -c -b -ub -t come from the profile.
  _samp=$(profile_apply "$DEVICE_TIER" "$_key" "$_samp")
  _pargs=$(profile_args "$DEVICE_TIER" "$_key")
  _pctx=$(profile_field "$DEVICE_TIER" "$_key" ctx 2>/dev/null || echo "$_ctx")
  _rest=$(printf '%s' "$_pargs" | sed 's/^-c [0-9]* //')
  [ -n "$_rest" ] || _rest="-t 2"
  _draftarg=""
  _draftflag=""
  case "$_key" in
    lfm3|lfm3coder|lfm3chat)
      _dg=$(model_path lfm3dflash2)
      _draftarg="--draft \"$_dg\""
      _draftflag="-md \"$_dg\" --spec-type draft-dflash2 --spec-draft-n-max 15 --spec-draft-n-min 0 --spec-draft-p-min 0.0 -ngld 0"
      ;;
  esac
  if [ "$DRY" = 0 ]; then
    cat > "$_script" <<EOS
#!/bin/sh
# generated by familia-worker/setup.sh for role $_role key $_key (loopback only).
VK="$VK"; NGL=\${FW_NGL:-$NGL}
[ "\$(cat "$FW_STATE/backend" 2>/dev/null)" = cpu ] && NGL=0
[ "\$NGL" != 0 ] && [ -d "\$VK" ] && export LD_LIBRARY_PATH="\$VK\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
# scripts/start_graph.py is the one place that builds the llama-server command line: this script
# only sets the environment and priority, writes this role's one-node graph, and execs it.
# Sampler/think/KV and the tool grant come from the catalog flags below (models.tsv plus the
# catalog-role grant): sampling and kv go to the node, the rest to models.<name>.extra_args.
# Enable MCP and the key come from the graph launch (llama-chat.json beside the key file).
FLAGS="$_samp $_rest"
IDLE_NICE="$(case "$(uname -s)" in Linux) echo 19 ;; *) echo 20 ;; esac)"
ION=""; command -v ionice >/dev/null 2>&1 && ION="ionice -c3"
# The graph runs from a full checkout (scripts/ and registry/): the sparse overlay has neither.
_R=""; for _c in "$REPO" "$FAMILIA_ROOT" "$FAMILIA_ROOT/repo"; do
  [ -f "\$_c/scripts/start_graph.py" ] && [ -f "\$_c/generated/graph-minimal.yaml" ] && { _R="\$_c"; break; }; done
_GD="$SWARM_DIR/generated/$_role"
if [ -n "\$_R" ] && mkdir -p "\$_GD" \\
   && _h=\$(python3 "$FW_DIR/phone_graph.py" --repo "\$_R" --out "\$_GD/graph-phone.yaml" --role "$_role" --key "$_key" \\
        --model "$_gg" $_mmarg $_draftarg --port $_port --ctx \${FW_CTX:-$_pctx} --ngl "\$NGL" --bin "\$(command -v llama-server)" --flags "\$FLAGS") \\
   && python3 "\$_R/scripts/licenses.py" check --quiet --graph "\$_GD/graph-phone.yaml" >/dev/null 2>&1; then
  FAMILIA_GENERATED_DIR="\$_GD"; export FAMILIA_GENERATED_DIR
  exec \$ION nice -n "\$IDLE_NICE" python3 "\$_R/scripts/start_graph.py" --graph "\$_GD/graph-phone.yaml" --host "\$_h"
fi
# No graph, or its licenses are not accepted yet (a person accepts them at a terminal: scripts/licenses.py review --graph FILE).
echo "serve-$_role: deprecated: no usable graph for key $_key (or licenses not accepted); building the llama-server command line here, removed in 0.7.0" >&2
EXTRA="$_samp"
exec \$ION nice -n "\$IDLE_NICE" llama-server -m "$_gg" $_mmflag $_draftflag --host 127.0.0.1 --port $_port -c \${FW_CTX:-$_pctx} -np 1 $_rest -ngl "\$NGL" \\
  --alias $_role --api-key-file "$_kf" --ui-agent --ui-config-file "$SWARM_DIR/llama-chat.json" \$EXTRA
EOS
    chmod 700 "$_script"
  else
    say "[dry-run] would write $_script (key=$_key port=$_port)"
  fi
}
# Llama Chat Enable MCP defaults on for every worker server. One file, referenced by each script.
if [ "$DRY" = 0 ]; then
  printf '%s\n' '{"enableMcp":true}' > "$SWARM_DIR/llama-chat.json"
  chmod 600 "$SWARM_DIR/llama-chat.json"
fi
# Write a serve script for every primary role so start.sh / ensure-role.sh can swap at runtime.
CHAT_PORT=$(fw_chat_port)
OMNI_PORT=$(fw_omni_port "$NAME")
for _p in "$CHAT_PORT" "$OMNI_PORT"; do
  if fw_port_reserved "$_p"; then
    die "port $_p is reserved (Polyglos / familia / Termux services). Set FW_CHAT_PORT / FW_OMNI_PORT."
  fi
  ensure_key "$_p"
done
write_serve text-minicpm5 minicpm5 "$TEXT_PORT"
write_serve coder lfm3coder "$TEXT_PORT"
write_serve chat lfm3chat "$CHAT_PORT"
write_serve text-lfm3 lfm3coder "$TEXT_PORT"
write_serve vision lfm3vl "$VIS_PORT"
write_serve omni lfm3omni "$OMNI_PORT"
write_serve audio lfm3audio "$AUD_PORT"
say "server-side sampler flags come from models.tsv and must win. Text, vision, and audio servers get the full --tools grant and Enable MCP. swarm-pull sends that tool list and no sampler override."
# Default text server is the tier default (LFM3 on every tier). MiniCPM5 is swapped in on an explicit ask.
if [ "$DRY" = 0 ]; then
  ln -sfn "$SWARM_DIR/serve-text-$(default_text_key).sh" "$SWARM_DIR/serve-text.sh"
  ln -sfn "$SWARM_DIR/serve-text.sh" "$SWARM_DIR/serve-llama.sh"
fi

if [ "$DRY" = 0 ]; then
cat > "$SWARM_DIR/run-loop.sh" <<EOS
#!/bin/sh
# generated by familia-worker/setup.sh
export NO_COLOR=1
[ -f "$SWARM_DIR/swarm-pull.conf" ] && . "$SWARM_DIR/swarm-pull.conf"
cd "$SWARM_DIR" || exit 1
IDLE_NICE="$(case "$(uname -s)" in Linux) echo 19 ;; *) echo 20 ;; esac)"
ION=""; command -v ionice >/dev/null 2>&1 && ION="ionice -c3"
exec \$ION nice -n "\$IDLE_NICE" python3 "$SWARM_DIR/swarm-pull" loop
EOS
chmod 700 "$SWARM_DIR/run-loop.sh"
fi

# ---- 6. swarm-pull + conf (loopback model URL, GitHub direct; no LAN endpoints) --------------
if [ -f "$SP_SRC" ]; then
  if ! cmp -s "$SP_SRC" "$SWARM_DIR/swarm-pull" 2>/dev/null; then
    [ -f "$SWARM_DIR/swarm-pull" ] && run cp -p "$SWARM_DIR/swarm-pull" "$SWARM_DIR/swarm-pull.bak-$(date +%Y%m%d-%H%M%S)"
    run cp "$SP_SRC" "$SWARM_DIR/swarm-pull"; run chmod 700 "$SWARM_DIR/swarm-pull"
  fi
fi
if [ -z "$MODE" ]; then
  MODE=dry-run
  if [ "$UPDATE" = 1 ]; then
    :
  elif [ -n "$LOGIN" ] && [ "$LOGIN" != "$OWNER" ] && ask "Arm LIVE mode (claims issues, posts comments/PRs as the logged-in runner)? 'n' keeps dry-run"; then MODE=live; fi
fi
[ "$DRY" = 1 ] || printf '%s\n' "$MODE" > "$FW_STATE/mode"
if [ "$MODE" = live ] && { [ -z "$LOGIN" ] || [ "$LOGIN" = "$OWNER" ]; }; then warn "live needs a non-owner gh login; writing dry-run"; MODE=dry-run; fi
MEMLINE="export SWARM_MIN_MEM_GIB=0.7"
[ -n "$(mem_avail_mib)" ] || MEMLINE="# /proc/meminfo unreadable: no memory gate (swarm-pull would block forever)"
CONF=$SWARM_DIR/swarm-pull.conf
NEWCONF=$(mktemp "${TMPDIR:-$FW_PREFIX/tmp}/fwconf.XXXXXX" 2>/dev/null || mktemp)
cat > "$NEWCONF" <<EOC
# generated by familia-worker/setup.sh ($(date +%Y-%m-%d)); re-run setup.sh to change. No secrets here.
export SWARM_HOME="$SWARM_DIR"
export SWARM_RUNNER=$NAME
export SWARM_HOST=$NAME
export SWARM_MODE=$MODE
export SWARM_PIN_REPO=$REPO_SLUG
export SWARM_REPOS=$REPO_SLUG
export SWARM_OWNER=$OWNER
export SWARM_LEASE_HOURS=2
export SWARM_POLL_SEC=900
export NO_COLOR=1
export SWARM_PR_BASE=main
export SWARM_FORGE_VIA=direct
export GH_CONFIG_DIR="$GH_CONFIG_DIR"
export SWARM_RUNNER_LOGINS=${LOGIN:-}
export SWARM_PREFER_MILESTONE=v0.4.0
export SWARM_MODEL_URL=http://127.0.0.1:$TEXT_PORT
export SWARM_MODEL_NAME=text
export SWARM_MODEL_KEY_FILE="$FW_KEY_FILE"
export SWARM_MODEL_THREADS=$(profile_field "$DEVICE_TIER" "$(default_text_key)" threads 2>/dev/null || echo 2)
export SWARM_MODEL_THINK=$(case "$(profile_field "$DEVICE_TIER" "$(default_text_key)" think 2>/dev/null)" in off) echo 0 ;; *) echo 1 ;; esac)
export SWARM_RETRY_SEC=180
# API call cap off (0): throttle only on GitHub's real rate limit.
export SWARM_MAX_API_CALLS=0
# Phone load average idles at 13-17 with no Termux jobs (Android system), so a load gate would block forever: none set.
# SWARM_MAX_LOAD1 intentionally unset.
$MEMLINE
# SPRINT OVERRIDE 2026-11-30 (Brian): 8192 max_tokens caps only; revisit at sprint end (OW-1). Everything else stock.
export SWARM_MODEL_MAX_TOKENS=8192
export SWARM_TRIAGE_MAX_TOKENS=8192
export SWARM_REVIEW_MAX_TOKENS=8192
# Partial-output rule: swarm-pull _reject_truncated is always on; a truncated draft is rejected and retried, never posted.
# No SWARM_MODEL_GGUF on purpose: a CLI fallback would load a second copy of the model beside the server and OOM the phone.
EOC
CONF_CHANGED=0
if [ ! -f "$CONF" ]; then CONF_CHANGED=1; run cp "$NEWCONF" "$CONF"; run chmod 600 "$CONF"
elif ! cmp -s "$NEWCONF" "$CONF"; then
  CONF_CHANGED=1
  ts=$(date +%Y%m%d-%H%M%S); say "conf changed; backup $CONF.bak-$ts"
  run cp -p "$CONF" "$CONF.bak-$ts"; run cp "$NEWCONF" "$CONF"; run chmod 600 "$CONF"
fi
rm -f "$NEWCONF"

# ---- 7. boot starter --------------------------------------------------------------------------
case "$BOOT" in
  on) run mkdir -p "$FW_STATE"; [ "$DRY" = 1 ] || : > "$FW_STATE/boot-enabled"; say "boot starter enabled ($FW_HOME/.termux/boot/familia-worker.sh; needs the Termux:Boot app)" ;;
  off) run rm -f "$FW_STATE/boot-enabled"; say "boot starter disabled" ;;
esac

# ---- 8. start + report ------------------------------------------------------------------------
if [ "$DRY" = 0 ]; then
  printf '%s\n' "$TIER" > "$FW_STATE/tier"
  printf '%s\n' "$DEVICE_TIER" > "$FW_STATE/device-tier"
  printf '%s\n' "$REASON" > "$FW_STATE/reason"
  printf '%s\n' "$(default_text_key)" > "$FW_STATE/text-model"
  printf '%s\n' "${AVAIL:--}" > "$FW_STATE/mem-mib"
  printf '%s\n' "$PRELOAD" > "$FW_STATE/preload"
  printf '%s\n' "$MMAX" > "$FW_STATE/models-max"
  printf '%s\n' "$(sidecar_budget_mib)" > "$FW_STATE/sidecar-budget"
  printf '%s\n' "$(primary_budget_mib)" > "$FW_STATE/primary-budget"
fi
if [ "$DRY" = 0 ] && [ "$NOMODEL" = 0 ]; then
  if [ "$NOSTART" = 0 ]; then
    [ "$CONF_CHANGED" = 1 ] && { say "conf changed: restarting the swarm loop only"; sh "$FW_DIR/stop.sh" --loop-only; }
    sh "$FW_DIR/start.sh" || warn "start.sh reported a problem; see doctor.sh"
  elif [ "$UPDATE" = 1 ] && [ "$CONF_CHANGED" = 1 ]; then
    say "conf changed during update: restarting the swarm loop only"
    sh "$FW_DIR/stop.sh" --loop-only || true
    sh "$FW_DIR/start.sh" || warn "start.sh reported a problem; see doctor.sh"
  fi
fi
[ "$DRY" = 1 ] || sh "$FW_DIR/doctor.sh" || true
say "setup done (mode=$MODE label=$TIER preload=$PRELOAD default-text=$(default_text_key))"
