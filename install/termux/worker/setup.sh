#!/bin/sh
# familia swarm worker setup for a Galaxy A57 (Termux, aarch64, unrooted). Idempotent.
# usage: sh setup.sh [--name galaxy1|galaxy2] [--tier full|lfm3-vl|lfm3|minicpm5]
#        [--model minicpm5|lfm3|lfm25] [--model-file PATH] [--mode live|dry-run]
#        [--cpu] [--branch main] [--no-pkg] [--no-model] [--no-start]
#        [--enable-boot|--disable-boot] [--update] [--dry-run]
# Internet-only: models from pinned Hugging Face revisions (sha256 checked);
# familia checkout from GitHub; worker talks to GitHub and local llama servers on loopback.
# Memory policy (install/lib/model-tier.sh): full LFM3 text+VL+audio if MemAvailable
# fits with headroom; else drop audio, then vision; bottom is MiniCPM5-1B alone.
# Never resets or deletes local git work (dirty tree is stashed, never popped, and reported).
# No tokens or keys ship in this overlay: gh login is an interactive device flow.
set -eu
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
source_tier
umask 077

NAME=""; MODEL_PIN=""; MODEL_FILE=""; MODE=""; CPU=0; BRANCH=main; NOPKG=0; NOMODEL=0; NOSTART=0
BOOT=""; DRY=0; UPDATE=0; TIER_FLAG=""
while [ $# -gt 0 ]; do
  case "$1" in
    --name) shift; NAME=${1:-} ;;
    --tier) shift; TIER_FLAG=${1:-}; FW_TIER=$TIER_FLAG; export FW_TIER ;;
    --model) shift; MODEL_PIN=${1:-} ;;
    --small) MODEL_PIN=minicpm5 ;;
    --model-file) shift; MODEL_FILE=${1:-} ;;
    --mode) shift; MODE=${1:-} ;;
    --cpu) CPU=1 ;;
    --branch) shift; BRANCH=${1:-} ;;
    --no-pkg) NOPKG=1 ;;
    --no-model) NOMODEL=1 ;;
    --no-start) NOSTART=1 ;;
    --enable-boot) BOOT=on ;;
    --disable-boot) BOOT=off ;;
    --vision) warn "--vision is no longer opt-in; vision starts when MemAvailable allows (see --tier)" ;;
    --update) UPDATE=1; NOSTART=1 ;;
    --dry-run|-n) DRY=1 ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown flag $1 (see --help)" ;;
  esac
  shift
done
run() { if [ "$DRY" = 1 ]; then say "[dry-run] $*"; else "$@"; fi; }
tty_ok() { [ -t 0 ] || ( : </dev/tty ) 2>/dev/null; }
ask() {
  [ "$UPDATE" = 1 ] && return 1
  tty_ok || die "needs a real terminal to answer: $1"
  printf '%s [y/N] ' "$1" >&2
  if [ -t 0 ]; then read -r a || a=n; else read -r a </dev/tty || a=n; fi
  case "$a" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

# ---- 0. detect --------------------------------------------------------------------------------
is_termux || die "not Termux (set FW_ALLOW_NON_TERMUX=1 only for tests)"
arch=$(uname -m 2>/dev/null || echo ?)
case "$arch" in aarch64|arm64) ;; *) [ "${FW_ALLOW_NON_TERMUX:-0}" = 1 ] || die "arch $arch, need aarch64" ;; esac
AVAIL=$(mem_avail_mib)
say "state: arch=$arch android=$(getprop ro.build.version.release 2>/dev/null || echo ?) mem_avail_mib=${AVAIL:--} prefix=$FW_PREFIX home=$FW_HOME"
free_kb=$(df -Pk "$FW_HOME" 2>/dev/null | awk 'NR==2{print $4}')
[ -z "${free_kb:-}" ] || [ "$free_kb" -gt 5000000 ] || warn "only $((free_kb/1024)) MiB free in HOME; the full model set is about 4350 MiB on disk"

if [ -z "$NAME" ]; then NAME=$(worker_name 2>/dev/null || true); fi
if [ -z "$NAME" ]; then
  [ "$UPDATE" = 1 ] && die "worker name unknown; pass --name galaxy1 or --name galaxy2"
  tty_ok || die "worker name unknown; pass --name galaxy1 or --name galaxy2"
  printf 'Worker name (galaxy1 or galaxy2): ' >&2
  if [ -t 0 ]; then read -r NAME || NAME=""; else read -r NAME </dev/tty || NAME=""; fi
fi
valid_name "$NAME" || die "bad worker name '$NAME' (a-z 0-9 -, max 32)"
case "$NAME" in galaxy1|galaxy2) ;; *) warn "name '$NAME' is not galaxy1/galaxy2; the swarm allowlists use those" ;; esac
[ "$DRY" = 1 ] || { mkdir -p "$FW_STATE"; printf '%s\n' "$NAME" > "$FW_STATE/name"; }
say "worker name: $NAME"

if [ -n "$MODEL_PIN" ]; then
  model_field "$MODEL_PIN" file >/dev/null || die "unknown model '$MODEL_PIN'"
  case "$MODEL_PIN" in
    minicpm5) FW_TIER=minicpm5; export FW_TIER ;;
    lfm3) [ -n "$TIER_FLAG" ] || { FW_TIER=lfm3; export FW_TIER; } ;;
    lfm25) warn "lfm25 is an optional text model, not part of the default stack; it will be installed if requested, but the tier picker still applies unless --tier is set" ;;
  esac
fi
[ -z "$MODE" ] && MODE=$(cfg_get mode "")
case "$MODE" in ""|live|dry-run) ;; *) die "--mode must be live or dry-run" ;; esac

TIER=$(stack_pick "$AVAIL")
REASON=$(stack_pick_reason "${AVAIL:--}" "$TIER")
say "tier: $TIER ($(stack_roles "$TIER"))"
say "$REASON"
say "models (disk / estimated runtime, not measured on the phones):"
for k in minicpm5 lfm3 lfm3vl lfm3audio lfm25; do
  printf 'fw:   %s  %s MiB disk, ~%s MiB RAM est, ctx %s  %s\n' \
    "$k" "$(model_disk_mib "$k")" "$(model_ram_est_mib "$k")" "$(model_field "$k" ctx)" "$(model_field "$k" file)" >&2
done
say "default stack is LFM3 text + VL + audio when MemAvailable fits (full needs $(stack_need_mib full) MiB including $(stack_headroom_mib) MiB headroom)."
say "otherwise drop audio ($(stack_need_mib lfm3-vl) MiB), then vision ($(stack_need_mib lfm3) MiB); bottom is MiniCPM5-1B alone ($(stack_need_mib minicpm5) MiB)."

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
# MiniCPM5-1B GGUF architecture is llama; LFM3 / VL / Audio are lfm3. Termux llama-cpp 1.1.1
# already lists both. No source build or forced upgrade is required for this stack.

# ---- 2. GitHub auth (interactive device flow) -------------------------------------------------
LOGIN=""
if have gh; then
  if gh auth status -h github.com >/dev/null 2>&1; then
    LOGIN=$(gh api user -q .login 2>/dev/null || true)
    say "gh: logged in (login recorded in $FW_STATE/login; not shipped)"
  elif [ "$DRY" = 1 ]; then say "[dry-run] would run: gh auth login (device flow, GH_CONFIG_DIR=$GH_CONFIG_DIR)"
  elif [ "$UPDATE" = 1 ]; then warn "gh not logged in; skip login on --update (re-run setup.sh interactively)"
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
[ -f "$SP_SRC" ] || [ "$DRY" = 1 ] || die "$SP_SRC missing; the checkout is not familia main"

# Keep a copy of install/lib next to the worker so start.sh can source it if the
# checkout does not yet have these files (they land on main when Release Engineer merges).
if [ "$DRY" = 0 ]; then
  mkdir -p "$FW_DIR/lib"
  if [ -f "$MODEL_CATALOG" ]; then
    cp -f "$MODEL_CATALOG" "$FW_DIR/lib/models.tsv.tmp" && mv -f "$FW_DIR/lib/models.tsv.tmp" "$FW_DIR/lib/models.tsv"
    cp -f "$MODEL_TIER_SH" "$FW_DIR/lib/model-tier.sh.tmp" && mv -f "$FW_DIR/lib/model-tier.sh.tmp" "$FW_DIR/lib/model-tier.sh"
    chmod 755 "$FW_DIR/lib/model-tier.sh"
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
  for c in "$_path" "$FW_HOME/storage/downloads/$(basename "$_path")" "$FW_HOME/$(basename "$_path")"; do
    [ -f "$c" ] || continue
    say "verifying $c ..."
    if sha_ok "$c" "$_sha" "$_bytes"; then
      if [ "$c" != "$_path" ]; then run cp "$c" "$_path.part" && run mv "$_path.part" "$_path"; fi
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
  # install_key KEY — GGUF + mmproj if listed
  _k=$1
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
  # Install in priority order while free space stays above slack. Always try the
  # fallback + current tier's roles; also install the rest of the stack if storage allows.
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
  [ -n "$_mm" ] && _mmflag="--mmproj \"$_mm\""
  if [ "$DRY" = 0 ]; then
    cat > "$_script" <<EOS
#!/bin/sh
# generated by familia-worker/setup.sh for role $_role (loopback only).
VK="$VK"; NGL=\${FW_NGL:-$NGL}
[ "\$(cat "$FW_STATE/backend" 2>/dev/null)" = cpu ] && NGL=0
[ "\$NGL" != 0 ] && [ -d "\$VK" ] && export LD_LIBRARY_PATH="\$VK\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
EXTRA=""; llama-server --help 2>&1 | grep -q -- '--reasoning-budget' && EXTRA="--reasoning-budget 0"
exec nice -n 10 llama-server -m "$_gg" $_mmflag --host 127.0.0.1 --port $_port -c \${FW_CTX_$_role:-$_ctx} -np 1 -t 2 -ngl "\$NGL" \\
  --alias $_role --api-key-file "$_kf" \$EXTRA
EOS
    chmod 700 "$_script"
  else
    say "[dry-run] would write $_script (key=$_key port=$_port)"
  fi
}
# Write a serve script for every first-class role so start.sh can pick at runtime.
write_serve text lfm3 "$TEXT_PORT"
# MiniCPM5 uses a second script so start.sh can fall back without rewriting files.
write_serve text-minicpm5 minicpm5 "$TEXT_PORT"
write_serve vision lfm3vl "$VIS_PORT"
write_serve audio lfm3audio "$AUD_PORT"
# Compat name used by older start snippets.
if [ "$DRY" = 0 ] && [ -f "$SWARM_DIR/serve-text.sh" ]; then
  ln -sf "$SWARM_DIR/serve-text.sh" "$SWARM_DIR/serve-llama.sh"
fi

if [ "$DRY" = 0 ]; then
cat > "$SWARM_DIR/run-loop.sh" <<EOS
#!/bin/sh
# generated by familia-worker/setup.sh
export NO_COLOR=1
[ -f "$SWARM_DIR/swarm-pull.conf" ] && . "$SWARM_DIR/swarm-pull.conf"
cd "$SWARM_DIR" || exit 1
exec nice -n 10 python3 "$SWARM_DIR/swarm-pull" loop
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
export SWARM_MODEL_KEY_FILE=$(key_file_for "$TEXT_PORT")
export SWARM_MODEL_THREADS=2
export SWARM_RETRY_SEC=180
export SWARM_MAX_API_CALLS=60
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
  printf '%s\n' "$REASON" > "$FW_STATE/reason"
  printf '%s\n' "$(stack_text_key "$TIER")" > "$FW_STATE/text-model"
  printf '%s\n' "${AVAIL:--}" > "$FW_STATE/mem-mib"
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
say "setup done (mode=$MODE tier=$TIER)"
