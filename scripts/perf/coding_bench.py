#!/usr/bin/env python3
"""Real coding-task speed benchmark (Harness² coding-v1 evolve tasks).

Measures wall time and decode tok/s on fixed Python function prompts, optionally
scores answers with the same assert harness as Harness² (offline checker).

  # Compare lean server profiles (spawns one server per profile):
  python3 scripts/perf/coding_bench.py --spawn cpu_ngl0,sm11_hvvram1_main,sm11_hvvram1_dflash2

  # Benchmark an already-running coder/chat instance:
  python3 scripts/perf/coding_bench.py --url http://127.0.0.1:18200 --label fleet_coder

Stdout: JSON summary path; writes RUN_DIR/SUMMARY.md and results.jsonl.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import familia_auth  # noqa: E402
import harness2_local as H2  # noqa: E402

sys.path.insert(0, str(HERE))
import proc_cpu  # noqa: E402

SYS_CODER = "You are a careful Python programmer. Reply with one python code block."

PROFILE_ARGS = {
    "cpu_ngl0": {"ngl": "0", "use_sm11": False, "env": {}, "spec": False},
    "sm11_hvvram1_main": {
        "ngl": "auto",
        "use_sm11": True,
        "env": {
            "SM11_HVVVRAM": "1",
            "SM11_HVVVRAM_MAP": "hybrid",
            "SM11_ARENA_MIB": "32",
            "SM11_GPU_OPS": os.environ.get("SM11_GPU_OPS", "SSM_CONV"),
        },
        "spec": False,
    },
    "sm11_hvvram1_all_ops": {
        "ngl": "auto",
        "use_sm11": True,
        "env": {"SM11_HVVVRAM": "1", "SM11_HVVVRAM_MAP": "hybrid", "SM11_ARENA_MIB": "32", "SM11_GPU_OPS": "1"},
        "spec": False,
    },
    "sm11_hvvram0_main": {"ngl": "auto", "use_sm11": True, "env": {"SM11_HVVVRAM": "0"}, "spec": False},
    "sm11_hvvram1_dflash2": {
        "ngl": "auto",
        "use_sm11": True,
        "env": {"SM11_HVVVRAM": "1", "SM11_HVVVRAM_MAP": "hybrid", "SM11_ARENA_MIB": "32"},
        "spec": True,
    },
}

SM11_SERVER_EXTRA = [
    "--no-kv-offload",
    "--no-op-offload",
    "--fit",
    "on",
    "--fit-target",
    "48",
    "-sm",
    "none",
    "-mg",
    "0",
]
SPEC_EXTRA = []  # filled from env at runtime

# Strip from spawned servers when --unprofiled (scored baselines must not poll fences per op).
SM11_PROFILER_ENV_KEYS = (
    "GGML_SM11_PROFILE",
    "GGML_SM11_PAGER_STATS",
    "SM11_PAGER_STATS",
    "GGML_SM11_DEBUG_FALLBACK",
)


def _strip_sm11_profiling(env: dict) -> None:
    for k in SM11_PROFILER_ENV_KEYS:
        env.pop(k, None)


def _chat(url: str, port: int, user: str, max_tokens: int) -> dict:
    body = {
        "messages": [{"role": "system", "content": SYS_CODER}, {"role": "user", "content": user}],
        "max_tokens": max_tokens,
        "temperature": 0,
        "seed": 0,
        "top_k": 1,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(
        url.rstrip("/") + "/v1/chat/completions",
        json.dumps(body).encode(),
        familia_auth.auth_headers(
            {"Content-Type": "application/json"},
            key=familia_auth.key_for_url(url),
            required=True,
        ),
    )
    t0 = time.time()
    data = json.loads(urllib.request.urlopen(req, timeout=3600).read().decode())
    wall = time.time() - t0
    if data.get("error"):
        raise RuntimeError(data["error"])
    tm = data.get("timings") or {}
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    text = msg.get("content") or ""
    return {
        "wall_s": round(wall, 3),
        "gen_tps": tm.get("predicted_per_second"),
        "prompt_tps": tm.get("prompt_per_second"),
        "predicted_n": tm.get("predicted_n"),
        "draft_n": tm.get("draft_n"),
        "draft_accepted": tm.get("draft_n_accepted"),
        "text": text,
    }


def _wait_health(port: int, proc: subprocess.Popen, log_path: Path, timeout: int) -> int:
    for i in range(0, timeout, 2):
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-15:]
            raise RuntimeError(f"server exited rc={proc.returncode}: " + " | ".join(tail))
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3)
            return i
        except Exception:
            time.sleep(2)
    raise RuntimeError("health timeout")


def _spawn_server(profile: str, port: int, a) -> subprocess.Popen:
    spec = PROFILE_ARGS[profile]
    model = os.path.expanduser(a.model)
    draft = os.path.expanduser(a.draft)
    bin_p = a.bin
    key_file = familia_auth.instance_key_file(port=port)
    familia_auth.ensure_instance_key(port=port)
    args = [
        bin_p,
        "-m",
        model,
        "-c",
        str(a.ctx),
        "-np",
        "1",
        "-t",
        str(a.threads),
        "-ctk",
        "f16",
        "-ctv",
        "f16",
        "-b",
        str(a.batch),
        "-ub",
        str(a.ubatch),
        "-lm",
        "mmap",
        "-fa",
        "off",
        "--no-repack",
        "--jinja",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "-ngl",
        spec["ngl"],
        "--api-key-file",
        key_file,
    ]
    if spec["use_sm11"]:
        args += SM11_SERVER_EXTRA
    if spec["spec"]:
        args += [
            "-md",
            draft,
            "--spec-type",
            "draft-dflash2",
            "--spec-draft-n-max",
            "15",
            "--spec-draft-n-min",
            "0",
            "--spec-draft-p-min",
            "0.0",
            "-ngld",
            "0",
            "--spec-draft-device",
            "none",
        ]
    env = os.environ.copy()
    libdir = str(Path(bin_p).parent)
    if spec["use_sm11"]:
        env["GGML_BACKEND_PATH"] = os.path.join(libdir, "libggml-sm11.so")
        env["LD_LIBRARY_PATH"] = libdir + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    for k, v in spec["env"].items():
        env[k] = str(v)
    if a.unprofiled:
        _strip_sm11_profiling(env)
    log_path = Path(a.run_dir) / f"server-{profile}.log"
    if spec["use_sm11"]:
        env_sh = str(ROOT / "gpu-legacy/scripts/nv-sglrun-env.sh")
        cmd = ["sh", "-c", '. "$1" && shift && nv_sglrun "$@"', "sh", env_sh] + args
    else:
        cmd = args
    proc = subprocess.Popen(
        cmd,
        stdout=log_path.open("w"),
        stderr=subprocess.STDOUT,
        env=env,
    )
    _wait_health(port, proc, log_path, a.health_wait)
    return proc


def _task_ids(tasks: dict, n: int, split: str) -> list[str]:
    ids = [tid for tid, t in tasks.items() if t.get("split") == split]
    ids.sort(key=lambda x: (tasks[x].get("id") or x))
    return ids[:n]


def run_profile(
    label: str,
    url: str,
    port: int,
    tasks: dict,
    task_ids: list[str],
    max_tokens: int,
    spawn_proc,
    root_pid=None,
) -> dict:
    rows = []
    pid = root_pid or (spawn_proc.pid if spawn_proc is not None else proc_cpu.listen_pid(port))
    for tid in task_ids:
        t = tasks[tid]
        try:
            with proc_cpu.CpuSpan(pid) as span:
                r = _chat(url, port, t["prompt"], max_tokens)
            proc_cpu.attach_cpu(r, span)
            ok, why = H2.check(t, r["text"])
            r["task"] = tid
            r["pass"] = ok
            r["check"] = why
            rows.append(r)
            host_note = ""
            if r.get("host_contended"):
                host_note = (
                    f" host_busy={r.get('host_nonidle_pct')}%"
                    f" load1={r.get('load_1m')} cpu%_adj={r.get('cpu_pct_adj')}"
                )
            print(
                f"  {label} {tid}: {r['gen_tps']} tok/s wall={r['wall_s']}s "
                f"cpu={r.get('cpu_pct')}% cpu_s/tok={r.get('cpu_s_per_tok')} pass={ok}{host_note}",
                flush=True,
            )
        except Exception as e:
            rows.append({"task": tid, "error": str(e)})
            print(f"  {label} {tid}: FAIL {e}", flush=True)
    gen = [r["gen_tps"] for r in rows if r.get("gen_tps")]
    walls = [r["wall_s"] for r in rows if r.get("wall_s")]
    cpu_pct = [r["cpu_pct"] for r in rows if r.get("cpu_pct") is not None]
    cpu_pct_adj = [r["cpu_pct_adj"] for r in rows if r.get("cpu_pct_adj") is not None]
    cpu_tok = [r["cpu_s_per_tok"] for r in rows if r.get("cpu_s_per_tok") is not None]
    cpu_s = [r["cpu_s"] for r in rows if r.get("cpu_s") is not None]
    host_busy = [r["host_nonidle_pct"] for r in rows if r.get("host_nonidle_pct") is not None]
    contended = sum(1 for r in rows if r.get("host_contended"))
    passed = sum(1 for r in rows if r.get("pass"))
    out = {
        "profile": label,
        "url": url,
        "tasks": len(task_ids),
        "pass": passed,
        "pass_rate": round(passed / len(task_ids), 3) if task_ids else 0,
        "median_gen_tps": round(statistics.median(gen), 2) if gen else None,
        "mean_gen_tps": round(statistics.mean(gen), 2) if gen else None,
        "total_wall_s": round(sum(walls), 2) if walls else None,
        "median_cpu_pct": round(statistics.median(cpu_pct), 1) if cpu_pct else None,
        "median_cpu_pct_adj": round(statistics.median(cpu_pct_adj), 1) if cpu_pct_adj else None,
        "median_cpu_s_per_tok": round(statistics.median(cpu_tok), 4) if cpu_tok else None,
        "median_host_nonidle_pct": round(statistics.median(host_busy), 1) if host_busy else None,
        "host_contended_tasks": contended,
        "total_cpu_s": round(sum(cpu_s), 2) if cpu_s else None,
        "rows": rows,
    }
    if spawn_proc is not None:
        spawn_proc.terminate()
        try:
            spawn_proc.wait(timeout=45)
        except subprocess.TimeoutExpired:
            spawn_proc.kill()
        time.sleep(2)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--spawn", help="Comma-separated profiles from PROFILE_ARGS")
    ap.add_argument("--url", help="Benchmark existing server base URL (no spawn)")
    ap.add_argument("--label", default="live", help="Label for --url mode")
    ap.add_argument("--tasks", type=int, default=6, help="Number of evolve tasks")
    ap.add_argument(
        "--max-tokens",
        type=int,
        default=int(os.environ.get("MAX_TOKENS", "768")),
        help="Decode cap per task (default 768, or MAX_TOKENS env)",
    )
    ap.add_argument(
        "--unprofiled",
        action="store_true",
        default=os.environ.get("UNPROFILED", "1").strip() not in ("0", "false", "False", "no"),
        help="Unset GGML_SM11_* profiler/pager stats on spawned servers (default on)",
    )
    ap.add_argument(
        "--profiled",
        action="store_true",
        help="Leave SM11 profiler env on spawned servers (overrides --unprofiled)",
    )
    ap.add_argument("--ctx", type=int, default=8192)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--batch", type=int, default=512)
    ap.add_argument("--ubatch", type=int, default=32)
    ap.add_argument("--port-base", type=int, default=18500)
    ap.add_argument("--health-wait", type=int, default=600)
    ap.add_argument("--bin", default=os.environ.get("LLAMA_SERVER_BIN", ""))
    ap.add_argument("--model", default="~/.local/share/gguf/models/general/LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf")
    ap.add_argument("--draft", default="~/.local/share/gguf/models/draft/LFM3-1.7B-DFlash2-Q4_K_M.gguf")
    ap.add_argument("--run-dir", default="")
    a = ap.parse_args(argv)
    if a.profiled:
        a.unprofiled = False
    familia = ROOT
    if not a.bin:
        a.bin = str(
            familia / "code-bootstraps-llama.cpp/build-freebsd-amd64-sm11-b12977/bin/llama-server"
        )
    if not a.run_dir:
        a.run_dir = f"/tmp/lfm3-coding/{time.strftime('%Y%m%dT%H%M%S')}"
    Path(a.run_dir).mkdir(parents=True, exist_ok=True)
    tasks = H2.load_tasks("coding-v1")
    task_ids = _task_ids(tasks, a.tasks, "evolve")
    if not task_ids:
        sys.exit("coding_bench: no evolve tasks")

    results = []
    if a.url:
        url = a.url if "://" in a.url else f"http://127.0.0.1:{a.url}"
        port = int(urllib.parse.urlparse(url).port or 80)
        results.append(run_profile(a.label, url, port, tasks, task_ids, a.max_tokens, None))
    elif a.spawn:
        profiles = [p.strip() for p in a.spawn.split(",") if p.strip()]
        for i, prof in enumerate(profiles):
            if prof not in PROFILE_ARGS:
                sys.exit(f"unknown profile {prof!r}")
            port = a.port_base + i
            url = f"http://127.0.0.1:{port}"
            print(f"\n=== spawn {prof} :{port} ===", flush=True)
            proc = _spawn_server(prof, port, a)
            try:
                results.append(
                    run_profile(prof, url, port, tasks, task_ids, a.max_tokens, proc, root_pid=proc.pid)
                )
            except Exception:
                proc.kill()
                raise
    else:
        ap.error("pass --spawn PROFILES or --url URL")

    baseline = results[0].get("median_gen_tps") or results[0].get("mean_gen_tps")
    base_cpu = results[0].get("median_cpu_s_per_tok")
    lines = [
        "# LFM3 coding bench (Harness² coding-v1 evolve)",
        "",
        f"Run: `{a.run_dir}`",
        f"Tasks: {', '.join(task_ids)} (max_tokens={a.max_tokens}, unprofiled={a.unprofiled})",
        "",
        "CPU+GPU scoring: latency win = median tok/s; CPU-offload win = lower CPU-seconds per generated token with tok/s held.",
        "",
        "Host load: each task records `host_nonidle_pct`, load averages, and `cpu_pct_adj` (tree CPU% scaled up for outside load such as Grok/agents). "
        "Compare paired profiles only when `median_host_nonidle_pct` is similar; a contended host depresses tok/s for **both** arms.",
        "",
        "| profile | pass | median gen tok/s | vs baseline | median CPU % | CPU-s/tok | vs CPU-s/tok | win | total wall s | host busy % | contended tasks |",
        "|---------|------|------------------|-------------|--------------|-----------|--------------|-----|--------------|-------------|-----------------|",
    ]
    for i, r in enumerate(results):
        med = r.get("median_gen_tps")
        vs = round(med / baseline, 2) if med and baseline else "-"
        cpu_tok = r.get("median_cpu_s_per_tok")
        vs_cpu = round(cpu_tok / base_cpu, 2) if cpu_tok and base_cpu else "-"
        if i == 0:
            win = "baseline"
        else:
            win = proc_cpu.score_hybrid(results[0], r)["win"]
        lines.append(
            f"| {r['profile']} | {r.get('pass')}/{r.get('tasks')} | {med} | {vs} | "
            f"{r.get('median_cpu_pct')} | {cpu_tok} | {vs_cpu} | {win} | {r.get('total_wall_s')} | "
            f"{r.get('median_host_nonidle_pct', '—')} | {r.get('host_contended_tasks', 0)} |"
        )
        if i > 0:
            r["score"] = proc_cpu.score_hybrid(results[0], r)
    summary = Path(a.run_dir) / "SUMMARY.md"
    summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out_json = Path(a.run_dir) / "results.json"
    out_json.write_text(json.dumps({"results": results, "task_ids": task_ids}, indent=2), encoding="utf-8")
    print("\n" + summary.read_text(encoding="utf-8"))
    print(out_json, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())