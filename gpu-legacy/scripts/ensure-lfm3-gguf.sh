#!/bin/sh
# Ensure graph-canonical LFM3 main + DFlash2 draft paths exist (symlink from hf-meta when present).
set -eu
GGUF_HOME=${GGUF_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/gguf}
MAIN=$GGUF_HOME/models/general/LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf
DRAFT=$GGUF_HOME/models/draft/LFM3-1.7B-DFlash2-Q4_K_M.gguf
WANT_DRAFT_SHA=1cc8d1243dbf03d7c3e11e29293f809db664dc3f54724a3561e2c30373569204
if [ -z "${PYTHON:-}" ]; then
  if [ -x /home/green/.pyenv/versions/3.11.15/bin/python3.11 ]; then
    PYTHON=/home/green/.pyenv/versions/3.11.15/bin/python3.11
  else
    PYTHON=python3
  fi
fi

fail() { printf 'ensure-lfm3-gguf: %s\n' "$1" >&2; exit 1; }

sha_file() {
  "$PYTHON" -c "
import hashlib, sys
p=sys.argv[1]
h=hashlib.sha256()
with open(p,'rb') as f:
  while b:=f.read(1<<20):
    h.update(b)
print(h.hexdigest())
" "$1"
}

[ -f "$MAIN" ] || fail "missing main $MAIN"

if [ ! -f "$DRAFT" ]; then
  mkdir -p "$(dirname "$DRAFT")"
  found=$("$PYTHON" -c "
import glob, os
home=os.path.expanduser('~')
pat=home+'/.local/share/gguf/hf-meta/LiquidAI--LFM3-1.7B-DFlash2-GGUF/*/LFM3-1.7B-DFlash2-Q4_K_M.gguf'
for p in glob.glob(pat):
  if os.path.isfile(p) or os.path.islink(p):
    print(os.path.realpath(p))
    break
" 2>/dev/null || true)
  [ -n "$found" ] && [ -r "$found" ] || fail "draft missing; run code-bootstraps scripts/fetch-models.sh --pick lfm3-dflash2 (or place $DRAFT)"
  ln -sf "$found" "$DRAFT"
  printf 'ensure-lfm3-gguf: linked draft -> %s\n' "$found" >&2
fi

got=$(sha_file "$DRAFT")
[ "$got" = "$WANT_DRAFT_SHA" ] || fail "draft sha256 mismatch (got $got want $WANT_DRAFT_SHA)"
printf 'ensure-lfm3-gguf: OK main + draft\n'