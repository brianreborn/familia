#!/bin/sh
# Non-interactive self-update. Fast-forwards the familia checkout from origin/main
# (stash local work, never reset, never pop) and refreshes install/lib +
# install/termux/worker from FW_OVERLAY_BRANCH (default main), then runs setup.sh --update.
# Merges to familia main and to this branch are the deploy channel.
# Safe to run from a timer. Does not download models.
set -eu
HERE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
. "$HERE/lib.sh"
umask 077
# Do not source the tier before the overlay refresh. die() is exit, so a
# redirected source_tier still ends this process with status 1 and hides the
# message. setup.sh resolves the checkout after the refresh and logs the path.

NOFETCH=0
[ "${1:-}" = --no-fetch ] && NOFETCH=1

install_tree() {
  src=$1
  # $src is a repo root that contains install/lib and install/termux/worker
  [ -d "$src/install/termux/worker" ] || [ -d "$src/install/lib" ] || return 1
  mkdir -p "$FW_DIR/lib" "$FW_HOME/.termux/boot"
  if [ -d "$src/install/lib" ]; then
    for f in "$src/install/lib/"*; do
      [ -f "$f" ] && cp -f "$f" "$FW_DIR/lib/$(basename "$f")"
    done
    chmod 755 "$FW_DIR/lib/"*.sh 2>/dev/null || true
  fi
  if [ -d "$src/install/termux/worker" ]; then
    for f in "$src/install/termux/worker/"*; do
      [ -e "$f" ] || continue
      base=$(basename "$f")
      [ "$base" = graph ] && continue
      [ -f "$f" ] && cp -f "$f" "$FW_DIR/$base"
    done
    if [ -d "$src/install/termux/worker/graph" ]; then
      mkdir -p "$FW_DIR/graph"
      for f in "$src/install/termux/worker/graph/"*; do
        [ -f "$f" ] && cp -f "$f" "$FW_DIR/graph/$(basename "$f")"
      done
    fi
    chmod 755 "$FW_DIR/"*.sh 2>/dev/null || true
  fi
  if [ -f "$src/install/termux/boot/familia-worker.sh" ]; then
    cp -f "$src/install/termux/boot/familia-worker.sh" "$FW_HOME/.termux/boot/familia-worker.sh"
    chmod 755 "$FW_HOME/.termux/boot/familia-worker.sh"
  fi
  [ -f "$src/install/termux/README-A57.md" ] && cp -f "$src/install/termux/README-A57.md" "$FW_HOME/README-A57.md"
  return 0
}

if [ "$NOFETCH" != 1 ]; then
  mkdir -p "$(dirname "$OVERLAY_CACHE")"
  if [ ! -d "$OVERLAY_CACHE/.git" ]; then
    say "cloning overlay $OVERLAY_BRANCH (sparse install/)"
    if git clone --depth 1 --filter=blob:none --sparse --branch "$OVERLAY_BRANCH" --single-branch "$REPO_URL" "$OVERLAY_CACHE"; then
      git -C "$OVERLAY_CACHE" sparse-checkout set install || warn "overlay sparse-checkout set failed"
    elif git clone --depth 1 --branch "$OVERLAY_BRANCH" --single-branch "$REPO_URL" "$OVERLAY_CACHE"; then
      warn "overlay sparse clone failed; used a shallow full clone"
    else
      warn "overlay fetch failed (offline?); setup will still fast-forward the familia checkout if origin is reachable"
    fi
  else
    _ob=$OVERLAY_BRANCH
    git -C "$OVERLAY_CACHE" fetch -q origin "+refs/heads/$_ob:refs/remotes/origin/$_ob" ||
      die "overlay fetch of $_ob failed (offline or no access); old code is still running"
    _cur=$(git -C "$OVERLAY_CACHE" rev-parse --abbrev-ref HEAD 2>/dev/null || echo ?)
    if [ "$_cur" = "$_ob" ] && git -C "$OVERLAY_CACHE" merge-base --is-ancestor HEAD "origin/$_ob" 2>/dev/null; then
      git -C "$OVERLAY_CACHE" merge -q --ff-only "origin/$_ob" || die "overlay fast-forward to origin/$_ob failed"
    else
      _bk="backup/fw-overlay-$(date +%Y%m%d-%H%M%S)"
      if [ -n "$(git -C "$OVERLAY_CACHE" status --porcelain 2>/dev/null)" ]; then
        git -C "$OVERLAY_CACHE" stash push -q -u -m "$_bk" || die "could not stash local overlay changes"
        say "overlay had local changes; stashed as $_bk"
      fi
      git -C "$OVERLAY_CACHE" branch -f "$_bk" HEAD || die "could not write backup ref $_bk"
      git -C "$OVERLAY_CACHE" checkout -q -B "$_ob" "origin/$_ob" || die "could not switch the overlay to origin/$_ob"
      say "overlay was on $_cur; now tracks origin/$_ob (old HEAD kept as $_bk)"
    fi
  fi
fi

_local=""
for _c in "${FAMILIA_ROOT:-$FW_HOME/familia}" "${FAMILIA_ROOT:-$FW_HOME/familia}/repo"; do
  if [ -f "$_c/install/lib/models.tsv" ] && grep -q '^lfm3dflash2' "$_c/install/lib/models.tsv" 2>/dev/null; then
    _local=$_c
    break
  fi
done
if [ -n "$_local" ] && [ "${FW_UPDATE_OVERLAY:-0}" != 1 ]; then
  install_tree "$_local" || die "local worker install failed"
  mkdir -p "$FW_STATE"
  printf '%s local\n' "$(date -Iseconds 2>/dev/null || date '+%Y-%m-%dT%H:%M:%S')" > "$FW_STATE/last-update"
elif [ -d "$OVERLAY_CACHE/install/termux/worker" ]; then
  if [ "$NOFETCH" != 1 ] && [ -f "$OVERLAY_CACHE/install/termux/worker/update.sh" ] && \
     ! cmp -s "$OVERLAY_CACHE/install/termux/worker/update.sh" "$HERE/update.sh" 2>/dev/null; then
    install_tree "$OVERLAY_CACHE" || die "overlay install failed"
    exec sh "$FW_DIR/update.sh" --no-fetch
  fi
  install_tree "$OVERLAY_CACHE" || die "overlay install failed"
  if [ -d "$OVERLAY_CACHE/.git" ]; then
    mkdir -p "$FW_STATE"
    printf '%s %s\n' "$(date -Iseconds 2>/dev/null || date '+%Y-%m-%dT%H:%M:%S')" \
      "$(git -C "$OVERLAY_CACHE" rev-parse --short HEAD 2>/dev/null || echo ?)" > "$FW_STATE/last-update"
  fi
else
  warn "no overlay at $OVERLAY_CACHE/install/termux/worker; continuing with the installed scripts"
  mkdir -p "$FW_STATE"
  printf '%s no-overlay\n' "$(date -Iseconds 2>/dev/null || date '+%Y-%m-%dT%H:%M:%S')" > "$FW_STATE/last-update"
fi

sh "$FW_DIR/setup.sh" --update || die "setup.sh --update failed; old serve scripts and servers are unchanged"
_old=" $(pgrep -f '[l]lama-server -m' 2>/dev/null | tr '\n' ' ') "
for _s in "$SWARM_DIR"/serve-text-lfm3.sh "$SWARM_DIR"/serve-text-minicpm5.sh "$SWARM_DIR"/serve-vision.sh "$SWARM_DIR"/serve-audio.sh "$SWARM_DIR"/serve-*.sh; do
  [ -f "$_s" ] && grep -q 'generated by familia-worker/setup.sh' "$_s" || continue
  _m=$(sed -n 's/.*llama-server -m "\([^"]*\)".*/\1/p' "$_s" | head -n 1)
  [ -n "$_m" ] || continue
  for _pid in $(pgrep -f "[l]lama-server -m $_m" 2>/dev/null); do
    case "$_old" in *" $_pid "*) ;; *) continue ;; esac
    _old=$(printf '%s' "$_old" | sed "s/ $_pid / /")
    kill "$_pid" 2>/dev/null || true
    sleep 3
    mkdir -p "$SWARM_DIR/logs"
    nohup sh "$_s" >> "$SWARM_DIR/logs/$(basename "$_s" .sh).log" 2>&1 </dev/null &
    say "restarted $(basename "$_s") on the new code"
  done
done
