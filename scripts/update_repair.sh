#!/bin/sh
# update_repair.sh: update this checkout and re-run the installer's checks and setup
# in place (same as the first install, without starting anything). Safe to repeat.
# Usage: sh scripts/update_repair.sh [install.sh options, e.g. --yes]
set -eu
case "${1:-}" in -h|--help)
  echo "usage: sh scripts/update_repair.sh [--yes]   (runs install.sh --no-start in this checkout)"
  echo "example: sh scripts/update_repair.sh --yes"
  exit 0 ;; esac
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
INSTALL_PREFIX=$ROOT
export INSTALL_PREFIX
exec sh "$ROOT/install.sh" --no-start "$@"
