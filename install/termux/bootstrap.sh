#!/bin/sh
# Internet-only Android/Termux swarm-worker bootstrap. Lives at install/termux/bootstrap.sh.
# Download, then run (same command on every phone; --name is an optional override):
#   f=bootstrap.sh && curl -fsSLo "$f" https://raw.githubusercontent.com/brianreborn/familia/main/install/termux/bootstrap.sh && sh "./$f"
# Installs curl/git/tar if needed, fetches this branch, copies install/lib and
# install/termux/worker into place, then runs setup.sh (prompts stay on the tty).
# Hostname, model catalog, and swap/budget policy live in install/lib/ (host-name.sh,
# model-tier.sh). The same tree works on the A57s and the Note9; RAM/SoC drive residency.
set -eu
REPO_SLUG=${FAMILIA_REPO_SLUG:-brianreborn/familia}
OVERLAY_BRANCH=${FW_OVERLAY_BRANCH:-main}
ARCHIVE=${FW_BOOTSTRAP_ARCHIVE:-https://github.com/${REPO_SLUG}/archive/refs/heads/${OVERLAY_BRANCH}.tar.gz}
DEST=${FW_HOME:-${HOME:?HOME is unset}}

say()  { printf 'fw: %s\n' "$*" >&2; }
warn() { printf 'fw: WARN %s\n' "$*" >&2; }
die()  { printf 'fw: ERROR %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }

[ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux ] || [ "${FW_ALLOW_NON_TERMUX:-0}" = 1 ] || die "not Termux"

if ! have curl || ! have git || ! have tar; then
  if have pkg; then
    need=""
    have curl || need="$need curl"
    have git || need="$need git"
    have tar || need="$need tar"
    say "installing:$need"
    # shellcheck disable=SC2086
    pkg install -y $need || die "pkg install failed"
  else
    die "need curl, git, and tar on PATH"
  fi
fi

say "overlay: $ARCHIVE"
say "default text/coding model is LFM3 on every tier. MiniCPM5-1B is an option (--model minicpm5); VL and audio stay on disk and swap in on demand."
say "sidecars (router/etc.) are a reserved always-resident budget, subtracted before the primary swap pool."
say "setup prints sizes and MemAvailable before any download, and will also shallow-clone familia from GitHub."

umask 077
TMP=$(mktemp -d "${TMPDIR:-${PREFIX:-/tmp}/tmp}/fwboot.XXXXXX" 2>/dev/null || mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# An existing checkout is the source of the worker. Do not replace it with an older archive.
LOCAL_ROOT=""
if [ -z "${FW_BOOTSTRAP_ARCHIVE:-}" ]; then
  _self=$(CDPATH= cd -- "$(dirname -- "$0")/../.." 2>/dev/null && pwd || true)
  for _c in "$_self" "${FAMILIA_ROOT:-$DEST/familia}" "$DEST/familia/repo"; do
    [ -n "$_c" ] || continue
    if [ -d "$_c/install/termux/worker" ] && [ -f "$_c/install/lib/model-tier.sh" ]; then
      LOCAL_ROOT=$_c
      break
    fi
  done
fi
if [ -n "$LOCAL_ROOT" ]; then
  ROOT=$LOCAL_ROOT
  say "using existing checkout $ROOT"
else
case "$ARCHIVE" in
  /*|./*) cp "$ARCHIVE" "$TMP/src.tar.gz" ;;
  file://*) cp "${ARCHIVE#file://}" "$TMP/src.tar.gz" ;;
  *) curl -fL --retry 3 --retry-delay 5 -o "$TMP/src.tar.gz" "$ARCHIVE" || die "failed to fetch overlay archive" ;;
esac
[ -s "$TMP/src.tar.gz" ] || die "overlay archive is empty"
say "overlay archive $(wc -c < "$TMP/src.tar.gz" | tr -d ' ') bytes"
tar -tzf "$TMP/src.tar.gz" >/dev/null || die "overlay archive is not a gzip tarball"
mkdir -p "$TMP/src"
tar -xzf "$TMP/src.tar.gz" -C "$TMP/src"

# Find the repo root inside the archive (familia-<branch-with-dashes>/).
ROOT=""
for d in "$TMP/src"/* "$TMP/src"; do
  [ -d "$d/install/termux/worker" ] && [ -f "$d/install/lib/model-tier.sh" ] && ROOT=$d && break
done
[ -n "$ROOT" ] || die "archive is missing install/lib or install/termux/worker"
fi

# Full familia checkout: one command installs packages, runtime, models, and graph (no worker-only path).
if [ -f "$ROOT/install/termux/install.sh" ]; then
  _auto=1
  for _a in "$@"; do
    [ "$_a" = --interactive ] && _auto=0
    [ "$_a" = --yes ] && _auto=0
    [ "$_a" = -y ] && _auto=0
  done
  if [ "$_auto" = 1 ]; then
    FAMILIA_ACCEPT_LICENSES=${FAMILIA_ACCEPT_LICENSES:-yes}
    FAMILIA_ONESHOT_YES=${FAMILIA_ONESHOT_YES:-1}
    FAMILIA_BRANCH=${FAMILIA_BRANCH:-main}
    export FAMILIA_ACCEPT_LICENSES FAMILIA_ONESHOT_YES FAMILIA_BRANCH
  fi
  say "running full Termux install from checkout"
  case "$ROOT" in
    "$TMP"/*|"$TMP")
      # $ROOT lives inside $TMP (fresh archive download): run in foreground so the EXIT trap cleans $TMP after install finishes.
      if [ "$_auto" = 1 ]; then
        sh "$ROOT/install/termux/install.sh" --yes --branch "${FAMILIA_BRANCH:-main}" "$@"
      else
        sh "$ROOT/install/termux/install.sh" "$@"
      fi
      exit $?
      ;;
    *)
      trap - EXIT
      rm -rf "$TMP"
      if [ "$_auto" = 1 ]; then
        exec sh "$ROOT/install/termux/install.sh" --yes --branch "${FAMILIA_BRANCH:-main}" "$@"
      fi
      exec sh "$ROOT/install/termux/install.sh" "$@"
      ;;
  esac
fi

say "installing worker into $DEST/familia-worker (lib from install/lib)"
mkdir -p "$DEST/familia-worker/lib" "$DEST/familia-worker/graph" "$DEST/.termux/boot"
for f in "$ROOT/install/lib/"*; do
  [ -f "$f" ] && cp -f "$f" "$DEST/familia-worker/lib/$(basename "$f")"
done
chmod 755 "$DEST/familia-worker/lib/"*.sh 2>/dev/null || true
for f in "$ROOT/install/termux/worker/"*; do
  [ -e "$f" ] || continue
  base=$(basename "$f")
  [ "$base" = graph ] && continue
  [ -f "$f" ] && cp -f "$f" "$DEST/familia-worker/$base"
done
if [ -d "$ROOT/install/termux/worker/graph" ]; then
  for f in "$ROOT/install/termux/worker/graph/"*; do
    [ -f "$f" ] && cp -f "$f" "$DEST/familia-worker/graph/$(basename "$f")"
  done
fi
chmod 755 "$DEST/familia-worker/"*.sh 2>/dev/null || true
if [ -f "$ROOT/install/termux/boot/familia-worker.sh" ]; then
  cp -f "$ROOT/install/termux/boot/familia-worker.sh" "$DEST/.termux/boot/familia-worker.sh"
  chmod 755 "$DEST/.termux/boot/familia-worker.sh"
fi
[ -f "$ROOT/install/termux/README-A57.md" ] && cp -f "$ROOT/install/termux/README-A57.md" "$DEST/README-A57.md"
trap - EXIT
rm -rf "$TMP"
# Automatic install: accept the pinned model licenses unless the caller asks to be prompted.
_auto=1
for _a in "$@"; do
  [ "$_a" = --interactive ] && _auto=0
  [ "$_a" = --yes ] && _auto=0
  [ "$_a" = -y ] && _auto=0
done
if [ "$_auto" = 1 ]; then
  FAMILIA_ACCEPT_LICENSES=${FAMILIA_ACCEPT_LICENSES:-yes}
  FAMILIA_ONESHOT_YES=${FAMILIA_ONESHOT_YES:-1}
  export FAMILIA_ACCEPT_LICENSES FAMILIA_ONESHOT_YES
fi
if [ "$#" -gt 0 ]; then
  _n=$#
  while [ "$_n" -gt 0 ]; do
    _a=$1
    shift
    [ "$_a" = --interactive ] || set -- "$@" "$_a"
    _n=$((_n - 1))
  done
fi
exec sh "$DEST/familia-worker/setup.sh" "$@"
