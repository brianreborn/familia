#!/bin/sh
# familia git-only bootstrap: needs git on PATH (no curl required).
# Clones or updates ~/familia (or $INSTALL_PREFIX), then runs install.sh with the same flags.
# Usage:
#   git clone --depth 1 https://github.com/brianreborn/familia.git ~/familia && sh ~/familia/install/bootstrap.sh --yes --no-start
#   FAMILIA_BRANCH=main sh install/bootstrap.sh --yes   # from an existing shallow clone
set -eu

case "${1:-}" in -h|--help)
  sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'
  echo "Flags: forwarded to install.sh after checkout (--dry-run --yes --no-start --auto-deps --branch …)."
  exit 0
  ;;
esac

PREFIX=${INSTALL_PREFIX:-${FAMILIA_PREFIX:-$HOME/familia}}
REPO_URL=${FAMILIA_REPO_URL:-${FEELD_REPO_URL:-https://github.com/brianreborn/familia.git}}
BRANCH=${FAMILIA_BRANCH:-}

say() { printf 'familia-bootstrap: %s\n' "$*" >&2; }
die() { say "error: $*"; exit 1; }

command -v git >/dev/null 2>&1 || die "git is required on PATH (Termux: pkg install git; Debian/Ubuntu: sudo apt install git)"

SCRIPT_SELF=""
if [ -f "${0:-}" ]; then
  SCRIPT_SELF=$(CDPATH='' cd -- "$(dirname -- "$0")" 2>/dev/null && pwd || true)
fi
if [ -n "$SCRIPT_SELF" ] && [ -f "$SCRIPT_SELF/install.sh" ]; then
  exec sh "$SCRIPT_SELF/install.sh" "$@"
fi

if [ -d "$PREFIX/.git" ]; then
  say "updating $PREFIX"
  if [ -n "$BRANCH" ]; then
    git -C "$PREFIX" fetch -q origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" || die "fetch failed"
    git -C "$PREFIX" merge --ff-only -q "origin/$BRANCH" 2>/dev/null \
      || git -C "$PREFIX" pull --ff-only -q || die "could not fast-forward $PREFIX"
  else
    git -C "$PREFIX" pull --ff-only -q || die "could not fast-forward $PREFIX"
  fi
else
  say "cloning into $PREFIX"
  mkdir -p -- "$(dirname -- "$PREFIX")" || die "cannot create $(dirname -- "$PREFIX")"
  if [ -n "$BRANCH" ]; then
    git clone --branch "$BRANCH" "$REPO_URL" "$PREFIX" || die "git clone failed"
  else
    git clone "$REPO_URL" "$PREFIX" || die "git clone failed"
  fi
fi

[ -f "$PREFIX/install.sh" ] || die "$PREFIX has no install.sh; is this the familia repo?"
exec sh "$PREFIX/install.sh" "$@"