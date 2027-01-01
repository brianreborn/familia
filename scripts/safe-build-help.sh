#!/bin/sh
# Print the safe-mode build-helper pin and how to reach it. Starts nothing.
# See docs/safe-mode-bootstrap.md and harness/safe-build/systemprompt.md.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)

usage() {
  cat <<'USAGE'
Usage: sh scripts/safe-build-help.sh [-h|--help]

Print the safe-mode build-helper model and how to get deps/build
help. Starts nothing.

Example:
  sh scripts/safe-build-help.sh
  familia run setup.safe-build

Docs: docs/safe-mode-bootstrap.md
USAGE
}

case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  "") ;;
  *) usage >&2; exit 2 ;;
esac

cat <<'TXT'
familia safe-mode build helper
==============================

Build helper (familia graph, small LFM3 install):
  alias coder → the local LFM3 coder node (LFM3-1.7B-Uncensored-AD-Q4_K_M + DFlash2)
  prompt: harness/safe-build/systemprompt.md

Next steps:
  1) sh install/deps.sh --install [--profile build]   # or menu setup.deps
  2) ./start.sh --bootstrap                           # code-bootstraps router
  3) Graph gateway: use alias "coder" once the local LFM3 coder is active

Docs: docs/safe-mode-bootstrap.md
Home: pinned code-bootstraps-llama.cpp (pins.txt) — not a parallel familia stack.
TXT
if [ -f "$ROOT/harness/safe-build/systemprompt.md" ]; then
  echo
  echo "---- harness/safe-build/systemprompt.md ----"
  cat "$ROOT/harness/safe-build/systemprompt.md"
fi
