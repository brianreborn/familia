#!/usr/bin/env python3
"""Bisect SM11 performance: enable one ggml op at a time on the GPU backend.

Uses a short LFM3 decode (lean server args, no tools) with partial weight offload.
Compares each single-op SM11_GPU_OPS=name run against cpu-all-ops and all-sm11 baselines.

  python3 scripts/perf/sm11_op_bisect.py [--ops OP,...] [--profile-only]

Requires angel nv-sglrun + libggml-sm11 with SM11_GPU_OPS whitelist (comma names).
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import familia_auth  # noqa: E402

sys.path.insert(0, str(HERE))
import proc_cpu  # noqa: E402

# Ops ggml-sm11 may execute (see sm11_supports_op_impl). MUL_MAT needs SM11_GPU_MULMAT=1.
SM11_CANDIDATE_OPS = [
    "GET_ROWS",
    "ROPE",
    "RMS_NORM",
    "NORM",
    "SOFT_MAX",
    "SSM_CONV",
    "FLASH_ATTN_EXT",
    "ADD",
    "MUL",
    "SUB",
    "SCALE",
    "UNARY",
    "CPY",
    "CONT",
    "DUP",
    "SET_ROWS",
    "FILL",
    "CONCAT",
    "PAD",
    "REPEAT",
    "TOP_K",
    "MUL_MAT",
]

SM11_EXTRA = [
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

USER = "Write a Python function merge_intervals(intervals) with a docstring."
SYS = "You are a careful Python programmer. Reply with one python code block."


def chat(port: int, key: str, max_tokens: int, root_pid=None) -> dict:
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
        data = json.loads(urllib.request.urlopen(req, timeout=1800).read().decode())
    wall = time.time() - t0
    tm = data.get("timings") or {}
    row = {
        "wall_s": round(wall, 3),
        "gen_tps": tm.get("predicted_per_second"),
        "predicted_n": tm.get("predicted_n"),
    }
    return proc_cpu.attach_cpu(row, span)


def wait_health(port: int, proc: subprocess.Popen, log: Path, timeout: int) -> None:
    for _ in range(0, timeout, 2):
        if proc.poll() is not None:
            raise RuntimeError(log.read_text(errors="replace").splitlines()[-10:])
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3)
            return
        except Exception:
            time.sleep(2)
    raise RuntimeError("health timeout")


def run_case(
    label: str,
    port: int,
    bin_p: str,
    model: str,
    a,
    env_extra: dict,
    key: str,
    nv: str,
    use_sm11: bool = True,
    ngl: str = "auto",
) -> dict:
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
        ngl,
        "--api-key-file",
        key_file,
    ]
    if use_sm11:
        args += SM11_EXTRA
    env = os.environ.copy()
    libdir = str(Path(bin_p).parent)
    if use_sm11:
        env["GGML_BACKEND_PATH"] = os.path.join(libdir, "libggml-sm11.so")
        env["LD_LIBRARY_PATH"] = libdir + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
        env.update(env_extra)
    else:
        env.pop("GGML_BACKEND_PATH", None)
    log = Path(a.run_dir) / f"{label}.log"
    if use_sm11:
        env_sh = str(ROOT / "gpu-legacy/scripts/nv-sglrun-env.sh")
        cmd = ["sh", "-c", '. "$1" && shift && nv_sglrun "$@"', "sh", env_sh] + args
    else:
        cmd = args
    proc = subprocess.Popen(cmd, stdout=log.open("w"), stderr=subprocess.STDOUT, env=env)
    rec = {"label": label, "env": dict(env_extra), "log": str(log)}
    try:
        wait_health(port, proc, log, a.health_wait)
        warm = []
        for _ in range(a.warmup_reps):
            warm.append(chat(port, key, a.warmup_tokens, root_pid=proc.pid))
        rec["warmup_median_tps"] = statistics.median(
            [x["gen_tps"] for x in warm if x.get("gen_tps")]
        )
        meas = []
        for _ in range(a.measure_reps):
            meas.append(chat(port, key, a.gen_tokens, root_pid=proc.pid))
        tps = [x["gen_tps"] for x in meas if x.get("gen_tps")]
        cpu_tok = [x["cpu_s_per_tok"] for x in meas if x.get("cpu_s_per_tok") is not None]
        cpu_pct = [x["cpu_pct"] for x in meas if x.get("cpu_pct") is not None]
        rec["median_gen_tps"] = round(statistics.median(tps), 3) if tps else None
        rec["mean_gen_tps"] = round(statistics.mean(tps), 3) if tps else None
        rec["median_cpu_s_per_tok"] = round(statistics.median(cpu_tok), 4) if cpu_tok else None
        rec["median_cpu_pct"] = round(statistics.median(cpu_pct), 1) if cpu_pct else None
        rec["walls"] = [x["wall_s"] for x in meas]
    except Exception as e:
        rec["error"] = str(e)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=40)
        except subprocess.TimeoutExpired:
            proc.kill()
        time.sleep(2)
    return rec


def profile_ops(log_path: Path) -> list[tuple[str, float]]:
    """Parse GGML_SM11_PROFILE lines from a server log."""
    if not log_path.is_file():
        return []
    rows = []
    for line in log_path.read_text(errors="replace").splitlines():
        if "ggml-sm11 profile " not in line or "graphs=" in line:
            continue
        # ggml-sm11 profile GET_ROWS       n=... host=... ms=...
        parts = line.split()
        if len(parts) < 4:
            continue
        name = parts[2]
        ms = 0.0
        for p in parts[3:]:
            if p.startswith("ms="):
                try:
                    ms = float(p[3:])
                except ValueError:
                    pass
        if name and ms > 0:
            rows.append((name, ms))
    rows.sort(key=lambda x: -x[1])
    return rows


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--ops", default=",".join(SM11_CANDIDATE_OPS))
    ap.add_argument("--skip-ops", default="SET_ROWS,FILL", help="Always-on host fallbacks; skip bisect")
    ap.add_argument("--port-base", type=int, default=18600)
    ap.add_argument("--ctx", type=int, default=4096)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--batch", type=int, default=512)
    ap.add_argument("--ubatch", type=int, default=32)
    ap.add_argument("--warmup-tokens", type=int, default=16)
    ap.add_argument("--gen-tokens", type=int, default=32)
    ap.add_argument("--warmup-reps", type=int, default=1)
    ap.add_argument("--measure-reps", type=int, default=3)
    ap.add_argument("--health-wait", type=int, default=600)
    ap.add_argument("--run-dir", default="")
    ap.add_argument("--profile-only", action="store_true")
    ap.add_argument("--bin", default="")
    ap.add_argument("--model", default="~/.local/share/gguf/models/general/LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf")
    a = ap.parse_args(argv)
    if not a.bin:
        a.bin = str(
            ROOT / "code-bootstraps-llama.cpp/build-freebsd-amd64-sm11-b12977/bin/llama-server"
        )
    if not a.run_dir:
        a.run_dir = f"/tmp/sm11-op-bisect/{time.strftime('%Y%m%dT%H%M%S')}"
    Path(a.run_dir).mkdir(parents=True, exist_ok=True)
    model = os.path.expanduser(a.model)
    nv = os.environ.get("NV_SGLRUN", "nv-sglrun")
    skip = {x.strip() for x in a.skip_ops.split(",") if x.strip()}
    ops = [x.strip() for x in a.ops.split(",") if x.strip() and x.strip() not in skip]

    # Minimum SM11 ops for partial -ngl offload (GET_ROWS on device weights; SET_ROWS/FILL on cache).
    _hv = {"SM11_HVVVRAM": "1", "SM11_ARENA_MIB": "32"}
    cases = [
        ("baseline_cpu_ops", dict(_hv)),
        ("baseline_sm11_all", {**_hv, "SM11_GPU_OPS": "1"}),
        ("baseline_ngl0", {}),  # pure CPU, filled in run_case when label matches
    ]
    for op in ops:
        extra = {"SM11_HVVVRAM": "1", "SM11_ARENA_MIB": "32", "SM11_GPU_OPS": op}
        if op == "MUL_MAT":
            extra["SM11_GPU_MULMAT"] = "1"
        cases.append((f"only_{op.lower()}", extra))

    if a.profile_only:
        cases = [
            (
                "profile_trace",
                {
                    "SM11_HVVVRAM": "1",
                    "SM11_ARENA_MIB": "32",
                    "SM11_GPU_OPS": "1",
                    "GGML_SM11_PROFILE": "1",
                },
            )
        ]

    results = []
    for i, (label, env_extra) in enumerate(cases):
        port = a.port_base + i
        familia_auth.ensure_instance_key(port=port)
        key = familia_auth._read(familia_auth.instance_key_file(port=port))
        use_sm11 = label != "baseline_ngl0"
        ngl = "0" if label == "baseline_ngl0" else "auto"
        print(
            f"\n=== {label} :{port} ngl={ngl} SM11_GPU_OPS={env_extra.get('SM11_GPU_OPS', '(default)')} ===",
            flush=True,
        )
        results.append(
            run_case(label, port, a.bin, model, a, env_extra, key, nv, use_sm11=use_sm11, ngl=ngl)
        )

    prof_ops = profile_ops(Path(results[0]["log"]) if results else Path())
    if a.profile_only and results:
        prof_ops = profile_ops(Path(results[0]["log"]))

    base_ngl0 = next((r.get("median_gen_tps") for r in results if r["label"] == "baseline_ngl0"), None)
    base_cpu = next((r.get("median_gen_tps") for r in results if r["label"] == "baseline_cpu_ops"), None)
    base_all = next((r.get("median_gen_tps") for r in results if r["label"] == "baseline_sm11_all"), None)
    ngl0_row = next((r for r in results if r["label"] == "baseline_ngl0"), {})
    base_cpu_tok = ngl0_row.get("median_cpu_s_per_tok")

    lines = [
        "# SM11 per-op bisect (short coding prompt)",
        "",
        f"Run: `{a.run_dir}`",
        f"Baselines: ngl0={base_ngl0} tok/s; partial-GPU cpu_ops default={base_cpu}; SM11_GPU_OPS=1={base_all} tok/s",
        f"CPU-only median CPU-s/tok={base_cpu_tok}. CPU-offload is a win when tok/s holds and CPU-s/tok drops.",
        "",
    ]
    if prof_ops:
        lines += ["## Profile op time (first case log)", "", "| op | ms (sample) |", "|----|-------------|"]
        for name, ms in prof_ops[:20]:
            lines.append(f"| {name} | {ms:.1f} |")
        lines.append("")

    lines += [
        "| case | SM11_GPU_OPS | median tok/s | vs ngl0 | vs partial_cpu | vs all_sm11 | CPU % | CPU-s/tok | win | note |",
        "|------|--------------|--------------|---------|----------------|-------------|-------|-----------|-----|------|",
    ]
    for r in results:
        med = r.get("median_gen_tps")
        gpu = r.get("env", {}).get("SM11_GPU_OPS", "—")
        vs0 = round(med / base_ngl0, 3) if med and base_ngl0 else "—"
        vs_cpu = round(med / base_cpu, 3) if med and base_cpu else "—"
        vs_all = round(med / base_all, 3) if med and base_all else "—"
        note = r.get("error", "")[:40]
        flag = ""
        win = "—"
        if r["label"] != "baseline_ngl0" and ngl0_row:
            scored = proc_cpu.score_hybrid(
                {
                    "pass": 1,
                    "median_gen_tps": ngl0_row.get("median_gen_tps"),
                    "median_cpu_s_per_tok": ngl0_row.get("median_cpu_s_per_tok"),
                },
                {
                    "pass": 1,
                    "median_gen_tps": r.get("median_gen_tps"),
                    "median_cpu_s_per_tok": r.get("median_cpu_s_per_tok"),
                },
            )
            win = scored["win"]
            r["score"] = scored
        if med and base_cpu and r["label"].startswith("only_"):
            if med < base_cpu * 0.9 and win == "neither":
                flag = " **slow**"
            elif win in ("latency", "both"):
                flag = " **faster**"
            elif win == "cpu":
                flag = " **cpu**"
        lines.append(
            f"| {r['label']} | {gpu} | {med} | {vs0} | {vs_cpu} | {vs_all} | "
            f"{r.get('median_cpu_pct')} | {r.get('median_cpu_s_per_tok')} | {win} | {note}{flag} |"
        )

    summary = Path(a.run_dir) / "SUMMARY.md"
    summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    out = Path(a.run_dir) / "results.json"
    out.write_text(
        json.dumps(
            {
                "results": results,
                "profile_ops": prof_ops,
                "baselines": {"ngl0": base_ngl0, "cpu_ops": base_cpu, "all_sm11": base_all},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print("\n" + summary.read_text())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())