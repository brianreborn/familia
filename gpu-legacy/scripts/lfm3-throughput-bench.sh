#!/bin/sh
# LFM3 (+ DFlash2) throughput on angel: chat completions with timings from llama-server.
# For GPU vs CPU vs HVVRAM comparisons use lfm3-matrix-bench.sh (lean argv). Fleet smoke
# argv (tools, cache-reuse, large batch) can show ~0.1 tok/s while -ngl 0 is ~8–15 tok/s.
# Uses graph argv via lfm3-serve-smoke's server_args path unless the server is already healthy.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
PYTHON=${PYTHON:-/home/green/.pyenv/versions/3.11.15/bin/python3.11}
PORT=${PORT:-18210}
NODE=${NODE:-freebsd-chat}
SPEC=${SPEC:-1}
SKIP_SPEC=${SKIP_SPEC:-0}
LOG=${LOG:-/tmp/lfm3-throughput-bench.log}
START_SERVER=${START_SERVER:-1}
STOP_SERVER=${STOP_SERVER:-0}
HEALTH_WAIT=${HEALTH_WAIT:-600}
REQ_TIMEOUT=${REQ_TIMEOUT:-3600}
WARMUP_TOKENS=${WARMUP_TOKENS:-8}
# Comma-separated max_tokens for measured runs (G84 SM11: ~25–40s/gen token with DFlash2)
BENCH_MAX_TOKENS=${BENCH_MAX_TOKENS:-16,32,64}
BENCH_RUNS=${BENCH_RUNS:-1}
OUT_JSON=${OUT_JSON:-/tmp/lfm3-throughput-bench.json}

# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"

fail() { printf 'lfm3-throughput-bench: %s\n' "$1" >&2; exit 1; }

KF="${XDG_CONFIG_HOME:-$HOME/.config}/familia/instances/$PORT/api-keys"
KEY=$("$PYTHON" -c "
import os, sys
sys.path.insert(0, sys.argv[1])
import familia_auth
print(familia_auth._read(sys.argv[2]))
" "$FAMILIA/scripts" "$KF")
[ -n "$KEY" ] || fail "no API key in $KF"

if [ "$START_SERVER" = 1 ] && ! curl -sf --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
  START_SERVER=1
  sh "$(dirname -- "$0")/ensure-lfm3-gguf.sh"
  sm11_llama_env
  ARGS=$("$PYTHON" - "$FAMILIA" "$NODE" "$SPEC" "$SKIP_SPEC" <<'PY'
import os, shlex, sys
familia, node, spec, skip_spec = sys.argv[1:5]
sys.path.insert(0, os.path.join(familia, "scripts"))
import validate_graph as vg, hosts_overlay, tools_persist
graph = vg.load(os.path.join(familia, "graph.yaml"))
graph["_path"] = os.path.join(familia, "graph.yaml")
hosts_overlay.merge_connection_overlay(graph, graph_path=graph["_path"])
tools_persist.restore_server_tools(graph)
sp = graph.get("speculative", {}).get("freebsd-chat-dflash2")
if skip_spec == "1" and sp:
    sp = dict(sp)
    sp["status"] = "planned"
    graph.setdefault("speculative", {})["freebsd-chat-dflash2"] = sp
elif spec == "1" and sp and sp.get("status") == "planned":
    sp = dict(sp)
    sp["status"] = "experimental"
    graph.setdefault("speculative", {})["freebsd-chat-dflash2"] = sp
print(shlex.join(vg.server_args(graph, node)))
PY
  ) || fail "server_args build failed"
  rm -f "$LOG"
  printf 'lfm3-throughput-bench: starting server (log=%s)\n' "$LOG" >&2
  eval "nv_sglrun $ARGS" >>"$LOG" 2>&1 &
  SRV=$!
  ok=0
  i=0
  while [ "$i" -lt "$HEALTH_WAIT" ]; do
    if ! kill -0 "$SRV" 2>/dev/null; then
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
  [ "$ok" = 1 ] || fail "health timeout"
  printf 'lfm3-throughput-bench: health OK after %ss\n' "$i" >&2
elif curl -sf --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
  printf 'lfm3-throughput-bench: using server on :%s\n' "$PORT" >&2
  SRV=""
else
  fail "no server on :$PORT (set START_SERVER=1)"
fi

export PORT KEY PYTHON REQ_TIMEOUT WARMUP_TOKENS BENCH_MAX_TOKENS BENCH_RUNS FAMILIA OUT_JSON
PYTHONUNBUFFERED=1 "$PYTHON" <<'PY'
import json, os, sys, time, urllib.error, urllib.request

port = int(os.environ["PORT"])
key = os.environ["KEY"]
timeout = float(os.environ["REQ_TIMEOUT"])
warmup = int(os.environ["WARMUP_TOKENS"])
sizes = [int(x) for x in os.environ["BENCH_MAX_TOKENS"].split(",") if x.strip()]
runs = int(os.environ["BENCH_RUNS"])

SYS = "You are a concise technical assistant. Answer in plain text."
USER_SHORT = "List three properties of binary search trees in numbered lines."
USER_LONG = (
    "Explain how LFM3 recurrent memory and sliding-window attention interact "
    "during incremental decoding. Use two short paragraphs and one bullet list."
)

def chat(user, max_tokens, seed=0):
    body = {
        "messages": [
            {"role": "system", "content": SYS},
            {"role": "user", "content": user},
        ],
        "max_tokens": max_tokens,
        "temperature": 0,
        "seed": seed,
        "top_k": 1,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode())
    wall = time.time() - t0
    if "error" in data:
        raise RuntimeError(data["error"])
    ch = (data.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    text = (msg.get("content") or "") + (msg.get("reasoning_content") or "")
    tm = data.get("timings") or {}
    return {
        "wall_s": round(wall, 2),
        "chars": len(text),
        "timings": tm,
    }

def row(label, r):
    tm = r["timings"]
    pp = tm.get("prompt_per_second") or 0.0
    tg = tm.get("predicted_per_second") or 0.0
    pn = tm.get("predicted_n") or 0
    dn = tm.get("draft_n")
    da = tm.get("draft_n_accepted")
    acc = (100.0 * da / dn) if dn else None
    print(
        f"{label:28} wall={r['wall_s']:6.1f}s  "
        f"prompt_tps={pp:6.1f}  gen_tps={tg:6.2f}  gen_n={pn:4}  "
        f"draft={da}/{dn}"
        + (f"  acc={acc:.1f}%" if acc is not None else "")
    )

results = []

def record(label, r):
    row(label, r)
    tm = r["timings"]
    dn = tm.get("draft_n")
    da = tm.get("draft_n_accepted")
    results.append({
        "label": label,
        "wall_s": r["wall_s"],
        "prompt_tps": tm.get("prompt_per_second"),
        "gen_tps": tm.get("predicted_per_second"),
        "predicted_n": tm.get("predicted_n"),
        "draft_n": dn,
        "draft_n_accepted": da,
        "draft_accept_pct": (100.0 * da / dn) if dn else None,
    })

print("=== warmup ===", flush=True)
try:
    print(f"  -> max_tokens={warmup} ...", flush=True)
    record("warmup", chat("Say hello in one short sentence.", warmup, seed=0))
except Exception as e:
    print("warmup failed:", e, file=sys.stderr)
    sys.exit(1)

print("\n=== short prompt, greedy decode ===", flush=True)
for n in sizes:
    for run in range(runs):
        seed = run
        lab = f"short max_tokens={n} run={run+1}"
        try:
            print(f"  -> {lab} ...", flush=True)
            record(lab, chat(USER_SHORT, n, seed=seed))
        except Exception as e:
            print(f"FAIL {lab}: {e}", file=sys.stderr)

print("\n=== longer prompt (prefill stress) ===", flush=True)
for n in (32, 64):
    if n > max(sizes, default=0):
        continue
    lab = f"long-prompt max_tokens={n}"
    try:
        print(f"  -> {lab} ...", flush=True)
        record(lab, chat(USER_LONG, n, seed=0))
    except Exception as e:
        print(f"FAIL {lab}: {e}", file=sys.stderr)

out_path = os.environ.get("OUT_JSON", "")
if out_path:
    with open(out_path, "w") as f:
        json.dump({"port": port, "runs": results}, f, indent=2)
    print(f"\nWrote {out_path}", flush=True)

gens = [x for x in results if x.get("gen_tps")]
if gens:
    best = max(gens, key=lambda x: x["gen_tps"] or 0)
    print(
        f"\npeak gen_tps={best['gen_tps']:.3f} ({best['label']}); "
        f"draft_accept={best.get('draft_accept_pct')}",
        flush=True,
    )
print("\nlfm3-throughput-bench: done", flush=True)
PY

if [ "$STOP_SERVER" = 1 ] && [ -n "${SRV:-}" ]; then
  kill "$SRV" 2>/dev/null || true
  wait "$SRV" 2>/dev/null || true
fi