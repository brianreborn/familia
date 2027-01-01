#!/bin/sh
# LFM3 angel: GPU vs CPU and HVVRAM on/off — one config at a time, JSONL + summary.
# Avoids fleet graph extras (tools, cache-reuse, huge ubatch) so tok/s reflects inference path.
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
FAMILIA=$(CDPATH= cd -- "$ROOT/.." && pwd)
CBL=${CBL:-$FAMILIA/code-bootstraps-llama.cpp}
PYTHON=${PYTHON:-/home/green/.pyenv/versions/3.11.15/bin/python3.11}
BIN=${BIN:-$CBL/build-freebsd-amd64-sm11-b12977/bin/llama-server}
MODEL=${MODEL:-$HOME/.local/share/gguf/models/general/LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf}
DRAFT=${DRAFT:-$HOME/.local/share/gguf/models/draft/LFM3-1.7B-DFlash2-Q4_K_M.gguf}
PORT_BASE=${PORT_BASE:-18300}
CTX=${CTX:-2048}
BATCH=${BATCH:-512}
UBATCH=${UBATCH:-32}
GEN_TOKENS=${GEN_TOKENS:-24}
SPEC_DRAFT_N_MAX=${SPEC_DRAFT_N_MAX:-15}
WARMUP_TOKENS=${WARMUP_TOKENS:-8}
HEALTH_WAIT=${HEALTH_WAIT:-600}
REQ_TIMEOUT=${REQ_TIMEOUT:-1800}
RUN_DIR=${RUN_DIR:-/tmp/lfm3-matrix/$(date +%Y%m%dT%H%M%S)}
# Space-separated config ids; default = full matrix
CONFIGS=${CONFIGS:-cpu_ngl0 sm11_hvvram1_main sm11_hvvram0_main sm11_hvvram1_dflash2 sm11_hvvram0_dflash2}

# shellcheck source=/dev/null
. "$(dirname -- "$0")/nv-sglrun-env.sh"

mkdir -p "$RUN_DIR"
MANIFEST="$RUN_DIR/manifest.env"
RESULTS="$RUN_DIR/results.jsonl"
SUMMARY="$RUN_DIR/SUMMARY.md"

{
  echo "run_dir=$RUN_DIR"
  echo "model=$MODEL"
  echo "draft=$DRAFT"
  echo "bin=$BIN"
  echo "ctx=$CTX batch=$BATCH ubatch=$UBATCH gen_tokens=$GEN_TOKENS"
  echo "configs=$CONFIGS"
} >"$MANIFEST"

fail() { printf 'lfm3-matrix-bench: %s\n' "$1" >&2; exit 1; }
[ -x "$BIN" ] || fail "missing $BIN"
[ -r "$MODEL" ] || fail "missing $MODEL"

KF="${XDG_CONFIG_HOME:-$HOME/.config}/familia/instances/18210/api-keys"
KEY=$("$PYTHON" -c "
import os, sys
sys.path.insert(0, sys.argv[1])
import familia_auth
print(familia_auth._read(sys.argv[2]))
" "$FAMILIA/scripts" "$KF")
[ -n "$KEY" ] || fail "no API key in $KF"

sm11_llama_env
export BIN MODEL DRAFT KEY PYTHON RUN_DIR RESULTS SUMMARY PORT_BASE CTX BATCH UBATCH
export GEN_TOKENS WARMUP_TOKENS HEALTH_WAIT REQ_TIMEOUT CONFIGS FAMILIA SPEC_DRAFT_N_MAX

PYTHONUNBUFFERED=1 "$PYTHON" <<'PY'
import json, os, subprocess, sys, time, urllib.request

sys.path.insert(0, os.path.join(os.environ["FAMILIA"], "scripts", "perf"))
import proc_cpu

bin_p = os.environ["BIN"]
model = os.environ["MODEL"]
draft = os.environ["DRAFT"]
key = os.environ["KEY"]
run_dir = os.environ["RUN_DIR"]
results_path = os.environ["RESULTS"]
summary_path = os.environ["SUMMARY"]
port_base = int(os.environ["PORT_BASE"])
ctx = int(os.environ["CTX"])
batch = int(os.environ["BATCH"])
ubatch = int(os.environ["UBATCH"])
gen_tokens = int(os.environ["GEN_TOKENS"])
warmup_tokens = int(os.environ["WARMUP_TOKENS"])
health_wait = int(os.environ["HEALTH_WAIT"])
req_timeout = float(os.environ["REQ_TIMEOUT"])
want = os.environ["CONFIGS"].split()

nv_sglrun = None
for root in [
    os.path.join(os.environ["FAMILIA"], "gpu-legacy", "scripts"),
]:
    pass
# nv_sglrun from PATH after env script
nv_sglrun = os.environ.get("NV_SGLRUN", "nv-sglrun")

BASE = [
    bin_p, "-m", model,
    "-c", str(ctx), "-np", "1", "-t", "4",
    "-ctk", "f16", "-ctv", "f16",
    "-b", str(batch), "-ub", str(ubatch),
    "-lm", "mmap", "-fa", "off", "--no-repack",
    "--jinja",
    "--host", "127.0.0.1",
    "--temp", "0", "--top-k", "1",
    "--api-key-file", os.path.expanduser("~/.config/familia/instances/18210/api-keys"),
]

SM11_EXTRA = [
    "--no-kv-offload", "--no-op-offload",
    "--fit", "on", "--fit-target", "48",
    "-sm", "none", "-mg", "0",
]

SPEC_EXTRA = [
    "-md", draft,
    "--spec-type", "draft-dflash2",
    "--spec-draft-n-max", os.environ["SPEC_DRAFT_N_MAX"],
    "--spec-draft-n-min", "0",
    "--spec-draft-p-min", "0.0",
    "-ngld", "0",
    "--spec-draft-device", "none",
]

CONFIGS = {
    "cpu_ngl0": {
        "desc": "CPU only (-ngl 0), no ggml-sm11 backend required",
        "ngl": "0",
        "use_nv": False,
        "env": {},
        "spec": False,
    },
    "cpu_dflash2": {
        "desc": "CPU only (-ngl 0) LFM3 + DFlash2 draft on CPU",
        "ngl": "0",
        "use_nv": False,
        "env": {},
        "spec": True,
    },
    "sm11_hvvram1_main": {
        "desc": "SM11 partial GPU, SM11_HVVVRAM=1 (default pager)",
        "ngl": "auto",
        "use_nv": True,
        "env": {"SM11_HVVVRAM": "1", "SM11_HVVVRAM_MAP": "hybrid", "SM11_ARENA_MIB": "32"},
        "spec": False,
    },
    "sm11_hvvram0_main": {
        "desc": "SM11 partial GPU, SM11_HVVVRAM=0 (no host-backed sparse buffers)",
        "ngl": "auto",
        "use_nv": True,
        "env": {"SM11_HVVVRAM": "0"},
        "spec": False,
    },
    "sm11_hvvram1_dflash2": {
        "desc": "SM11 + DFlash2 draft on CPU, HVVRAM on",
        "ngl": "auto",
        "use_nv": True,
        "env": {"SM11_HVVVRAM": "1", "SM11_HVVVRAM_MAP": "hybrid", "SM11_ARENA_MIB": "32"},
        "spec": True,
    },
    "sm11_hvvram0_dflash2": {
        "desc": "SM11 + DFlash2, HVVRAM off",
        "ngl": "auto",
        "use_nv": True,
        "env": {"SM11_HVVVRAM": "0"},
        "spec": True,
    },
}

SYS = "You are a helpful assistant."
USER = "Explain binary search in three short bullet points."


def chat(port, max_tokens, root_pid=None):
    body = {
        "messages": [{"role": "system", "content": SYS}, {"role": "user", "content": USER}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "seed": 0,
        "top_k": 1,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/v1/chat/completions",
        json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    t0 = time.time()
    with proc_cpu.CpuSpan(root_pid) as span:
        with urllib.request.urlopen(req, timeout=req_timeout) as resp:
            data = json.loads(resp.read().decode())
    wall = time.time() - t0
    if "error" in data:
        raise RuntimeError(data["error"])
    tm = data.get("timings") or {}
    ch = (data.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    text = (msg.get("content") or "") + (msg.get("reasoning_content") or "")
    row = {
        "wall_s": round(wall, 3),
        "chars": len(text),
        "text": text,
        "timings": tm,
        "gen_tps": tm.get("predicted_per_second"),
        "prompt_tps": tm.get("prompt_per_second"),
        "predicted_n": tm.get("predicted_n"),
        "draft_n": tm.get("draft_n"),
        "draft_accepted": tm.get("draft_n_accepted"),
    }
    return proc_cpu.attach_cpu(row, span)


def wait_health(port, proc, log_path, timeout):
    for i in range(0, timeout, 2):
        if proc.poll() is not None:
            tail = open(log_path).read().splitlines()[-20:]
            raise RuntimeError(f"server exited rc={proc.returncode}: " + " | ".join(tail))
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3)
            return i
        except Exception:
            time.sleep(2)
    raise RuntimeError("health timeout")


def run_config(cfg_id, idx):
    spec = CONFIGS.get(cfg_id)
    if not spec:
        return {"config": cfg_id, "error": "unknown config"}
    port = port_base + idx
    args = list(BASE) + ["-ngl", spec["ngl"], "--port", str(port)]
    if spec["use_nv"]:
        args += SM11_EXTRA
    if spec["spec"]:
        args += SPEC_EXTRA
    env = os.environ.copy()
    libdir = os.path.dirname(bin_p)
    if spec["use_nv"]:
        env["GGML_BACKEND_PATH"] = os.path.join(libdir, "libggml-sm11.so")
        env["LD_LIBRARY_PATH"] = libdir + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    else:
        env.pop("GGML_BACKEND_PATH", None)
    for k, v in spec["env"].items():
        env[k] = str(v)
    log_path = os.path.join(run_dir, f"{cfg_id}.log")
    argv_display = args[1:]
    with open(log_path, "w") as logf:
        if spec["use_nv"]:
            env_sh = os.path.join(os.environ["FAMILIA"], "gpu-legacy", "scripts", "nv-sglrun-env.sh")
            cmd = ["sh", "-c", '. "$1" && shift && nv_sglrun "$@"', "sh", env_sh] + args
        else:
            cmd = args
        proc = subprocess.Popen(
            cmd,
            stdout=logf,
            stderr=subprocess.STDOUT,
            env=env,
        )
    rec = {
        "config": cfg_id,
        "desc": spec["desc"],
        "port": port,
        "env": spec["env"],
        "args": argv_display,
        "log": log_path,
    }
    try:
        rec["health_wait_s"] = wait_health(port, proc, log_path, health_wait)
        if warmup_tokens > 0:
            print(f"[{cfg_id}] health OK ({rec['health_wait_s']}s), warmup...", flush=True)
            rec["warmup"] = chat(port, warmup_tokens, root_pid=proc.pid)
            print(f"[{cfg_id}] warmup gen_tps={rec['warmup'].get('gen_tps')}", flush=True)
        else:
            print(f"[{cfg_id}] health OK ({rec['health_wait_s']}s), no warmup", flush=True)
        rec["measured"] = chat(port, gen_tokens, root_pid=proc.pid)
        print(
            f"[{cfg_id}] measured gen_tps={rec['measured'].get('gen_tps')} "
            f"cpu_pct={rec['measured'].get('cpu_pct')} cpu_s/tok={rec['measured'].get('cpu_s_per_tok')}",
            flush=True,
        )
        g = rec["measured"].get("gen_tps") or 0
        if g > 0 and g < 0.5:
            rec["warning"] = "gen_tps<0.5 — check log for graph reallocs, SET_ROWS spam, or batch>ubatch"
    except Exception as e:
        rec["error"] = str(e)
        print(f"[{cfg_id}] FAIL: {e}", flush=True)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
        time.sleep(3)
    return rec


rows = []
for i, cid in enumerate(want):
    if cid not in CONFIGS:
        print(f"skip unknown {cid}", flush=True)
        continue
    print(f"\n=== {cid} ===", flush=True)
    row = run_config(cid, i)
    rows.append(row)
    with open(results_path, "a") as f:
        f.write(json.dumps(row) + "\n")

lines = [
    "# LFM3 matrix bench",
    "",
    f"Run dir: `{run_dir}`",
    "",
    "| config | gen tok/s | prompt tok/s | gen_n | draft acc | wall s | CPU % | CPU-s/tok | win | note |",
    "|--------|-----------|--------------|-------|-----------|--------|-------|-----------|-----|------|",
]
cpu_base = None
for row in rows:
    if row.get("config") == "cpu_ngl0" and not row.get("error"):
        cpu_base = row.get("measured") or {}
        break
for row in rows:
    if row.get("error"):
        lines.append(f"| {row['config']} | — | — | — | — | — | — | — | — | **{row['error'][:60]}** |")
        continue
    m = row.get("measured") or {}
    tm = m.get("timings") or {}
    g = m.get("gen_tps") or 0
    pp = m.get("prompt_tps") or 0
    dn, da = m.get("draft_n"), m.get("draft_accepted")
    acc = f"{100*da/dn:.1f}%" if dn else "—"
    note = row.get("warning", "")
    win = "baseline" if row.get("config") == "cpu_ngl0" else "—"
    if cpu_base and row.get("config") != "cpu_ngl0":
        win = proc_cpu.score_hybrid(
            {
                "pass": 1,
                "median_gen_tps": cpu_base.get("gen_tps"),
                "median_cpu_s_per_tok": cpu_base.get("cpu_s_per_tok"),
            },
            {
                "pass": 1,
                "median_gen_tps": m.get("gen_tps"),
                "median_cpu_s_per_tok": m.get("cpu_s_per_tok"),
            },
        )["win"]
    lines.append(
        f"| {row['config']} | {g:.3f} | {pp:.1f} | {m.get('predicted_n')} | {acc} | {m.get('wall_s')} | "
        f"{m.get('cpu_pct')} | {m.get('cpu_s_per_tok')} | {win} | {note} |"
    )
lines += ["", "## Config notes", ""]
for row in rows:
    if "desc" in row:
        lines.append(f"- **{row['config']}**: {row['desc']}")
open(summary_path, "w").write("\n".join(lines) + "\n")
print(f"\nWrote {results_path} and {summary_path}", flush=True)
PY

INDEX=/tmp/lfm3-matrix/INDEX.md
mkdir -p /tmp/lfm3-matrix
{
  echo "## $(date -u +%Y-%m-%dT%H:%MZ)"
  echo "- run: \`$RUN_DIR\`"
  echo "- configs: $CONFIGS"
  echo ""
  cat "$SUMMARY"
  echo ""
} >>"$INDEX"

printf 'lfm3-matrix-bench: results in %s (indexed in %s)\n' "$RUN_DIR" "$INDEX"
cat "$SUMMARY"
