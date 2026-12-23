#!/bin/sh
# LFM3 (+ optional DFlash2) serve smoke: graph argv, health, one completion.
# Default: freebsd-chat on :18210 under nv-sglrun (G84 SM11).
# Miryam: NODE=laptop-chat PORT=9942 FAMILIA_SKIP_NV_SGLRUN=1
# Does not require validate_graph.py to pass fleet-wide (builds argv via server_args).
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
CBL=${CBL:-$FAMILIA/code-bootstraps-llama.cpp}
if [ -z "${PYTHON:-}" ]; then
  if [ -x /home/green/.pyenv/versions/3.11.15/bin/python3.11 ]; then
    PYTHON=/home/green/.pyenv/versions/3.11.15/bin/python3.11
  else
    PYTHON=python3
  fi
fi
NODE=${NODE:-freebsd-chat}
PORT=${PORT:-18210}
SPEC=${SPEC:-1}   # 1 = append freebsd-chat-dflash2 flags when present in graph.yaml
SKIP_SPEC=${SKIP_SPEC:-0}  # 1 = force freebsd-chat-dflash2 planned (main-only SM11 smoke)
LOG=${LOG:-/tmp/lfm3-serve-smoke.log}
HEALTH_WAIT=${HEALTH_WAIT:-600}
# G84 SM11 can be ~30–40s/decode token after load; 300s often dies mid-prompt/generation.
COMPLETION_WAIT=${COMPLETION_WAIT:-1800}
# LFM3 chat template preserves reasoning by default; a tiny budget leaves content empty.
SMOKE_MAX_TOKENS=${SMOKE_MAX_TOKENS:-48}
STOP_SERVER=${STOP_SERVER:-1}

# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"

fail() { printf 'lfm3-serve-smoke: %s\n' "$1" >&2; exit 1; }

KF="${XDG_CONFIG_HOME:-$HOME/.config}/familia/instances/$PORT/api-keys"
KEY=$("$PYTHON" -c "
import os, sys
sys.path.insert(0, sys.argv[1])
import familia_auth
print(familia_auth._read(sys.argv[2]))
" "$FAMILIA/scripts" "$KF")
[ -n "$KEY" ] || fail "no API key in $KF (start via serve.sh once or add a key line)"

sh "$(dirname -- "$0")/ensure-lfm3-gguf.sh"
if [ "${FAMILIA_SKIP_NV_SGLRUN:-0}" != 1 ]; then
  sm11_llama_env
fi

ARGS=$("$PYTHON" - "$FAMILIA" "$NODE" "$SPEC" "$SKIP_SPEC" <<'PY'
import os, shlex, sys
familia, node, spec, skip_spec = sys.argv[1:5]
sys.path.insert(0, os.path.join(familia, "scripts"))
import validate_graph as vg, hosts_overlay, tools_persist
graph = vg.load(os.path.join(familia, "graph.yaml"))
graph["_path"] = os.path.join(familia, "graph.yaml")
hosts_overlay.merge_connection_overlay(graph, graph_path=graph["_path"])
tools_persist.restore_server_tools(graph)
sp_key = sp = None
for k, v in (graph.get("speculative") or {}).items():
    if isinstance(v, dict) and v.get("target") == node and v.get("spec_type") == "draft-dflash2":
        sp_key, sp = k, v
        break
if skip_spec == "1" and sp and sp_key:
    sp = dict(sp)
    sp["status"] = "planned"
    graph.setdefault("speculative", {})[sp_key] = sp
elif spec == "1" and sp and sp_key and sp.get("status") == "planned":
    sp = dict(sp)
    sp["status"] = "experimental"
    graph.setdefault("speculative", {})[sp_key] = sp
a = vg.server_args(graph, node)
print(shlex.join(a))
PY
) || fail "server_args build failed"

if curl -sf --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
  printf 'lfm3-serve-smoke: server already on :%s\n' "$PORT" >&2
  SRV=""
else
  rm -f "$LOG"
  printf 'lfm3-serve-smoke: starting (log=%s)\n' "$LOG" >&2
  printf 'lfm3-serve-smoke: live tail -> tail -f %s  (or: sh gpu-legacy/scripts/smoke-live-konsole.sh)\n' "$LOG" >&2
  if [ "${FAMILIA_SKIP_NV_SGLRUN:-0}" = 1 ]; then
    eval "$ARGS" >>"$LOG" 2>&1 &
  else
    eval "nv_sglrun $ARGS" >>"$LOG" 2>&1 &
  fi
  SRV=$!
  ok=0
  i=0
  while [ "$i" -lt "$HEALTH_WAIT" ]; do
    if [ -n "$SRV" ] && ! kill -0 "$SRV" 2>/dev/null; then
      tail -40 "$LOG" >&2
      fail "llama-server exited during load"
    fi
    if curl -sf --max-time 5 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
      ok=1
      break
    fi
    sleep 2
    i=$((i + 2))
  done
  [ "$ok" = 1 ] || { tail -40 "$LOG" >&2; kill "$SRV" 2>/dev/null || true; fail "health timeout (${HEALTH_WAIT}s)"; }
  printf 'lfm3-serve-smoke: health OK after %ss\n' "$i" >&2
fi

BODY=$(curl -sS --max-time "$COMPLETION_WAIT" \
  -H "Authorization: Bearer $KEY" \
  -H "Content-Type: application/json" \
  "http://127.0.0.1:$PORT/v1/chat/completions" \
  -d "{\"messages\":[{\"role\":\"user\",\"content\":\"Reply with the single word: ok\"}],\"max_tokens\":${SMOKE_MAX_TOKENS},\"temperature\":0.1}") \
  || fail "chat completion request failed"

echo "$BODY" | "$PYTHON" -c "
import json, sys
raw = sys.stdin.read()
try:
    d = json.loads(raw)
except json.JSONDecodeError:
    print('bad JSON:', raw[:500], file=sys.stderr)
    raise SystemExit(1)
if 'error' in d:
    print('API error:', d['error'], file=sys.stderr)
    raise SystemExit(1)
if 'choices' not in d or not d['choices']:
    print('no choices:', raw[:500], file=sys.stderr)
    raise SystemExit(1)
m = d['choices'][0].get('message') or {}
c = (m.get('content') or '').strip()
r = (m.get('reasoning_content') or '').strip()
t = d.get('timings') or {}
print('content:', repr(c[:120]))
if t:
    print('draft_n:', t.get('draft_n'), 'draft_n_accepted:', t.get('draft_n_accepted'))
text = (c + ' ' + r).lower()
if c.lower() == 'ok' or ' ok' in text or text.startswith('ok'):
    print('lfm3-serve-smoke: OK')
else:
    print('lfm3-serve-smoke: weak reply (no ok in content/reasoning)', file=sys.stderr)
    raise SystemExit(1)
"

if [ "$STOP_SERVER" = 1 ] && [ -n "${SRV:-}" ]; then
  kill "$SRV" 2>/dev/null || true
  wait "$SRV" 2>/dev/null || true
fi