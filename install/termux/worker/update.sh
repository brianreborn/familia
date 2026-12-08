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
    if git -C "$OVERLAY_CACHE" fetch -q origin "$OVERLAY_BRANCH"; then
      if git -C "$OVERLAY_CACHE" rev-parse -q --verify "origin/$OVERLAY_BRANCH" >/dev/null; then
        if git -C "$OVERLAY_CACHE" merge-base --is-ancestor HEAD "origin/$OVERLAY_BRANCH" 2>/dev/null; then
          git -C "$OVERLAY_CACHE" merge --ff-only "origin/$OVERLAY_BRANCH" || warn "overlay fast-forward failed; left as is"
        else
          warn "overlay cache diverged from origin; recloning"
          rm -rf "$OVERLAY_CACHE"
          git clone --depth 1 --branch "$OVERLAY_BRANCH" --single-branch "$REPO_URL" "$OVERLAY_CACHE" || warn "overlay reclone failed"
        fi
      fi
    else
      warn "overlay fetch failed (offline?); using the cached overlay"
    fi
  fi
fi

if [ -d "$OVERLAY_CACHE/install/termux/worker" ]; then
  if [ "$NOFETCH" != 1 ] && [ -f "$OVERLAY_CACHE/install/termux/worker/update.sh" ] && \
     ! cmp -s "$OVERLAY_CACHE/install/termux/worker/update.sh" "$HERE/update.sh" 2>/dev/null; then
    install_tree "$OVERLAY_CACHE" || warn "overlay install failed"
    exec sh "$FW_DIR/update.sh" --no-fetch
  fi
  install_tree "$OVERLAY_CACHE" || warn "overlay install failed"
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

exec sh "$FW_DIR/setup.sh" --update
