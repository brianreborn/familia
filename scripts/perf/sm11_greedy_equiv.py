#!/usr/bin/env python3
"""Greedy CPU vs SM11 text comparison for human review and SM11-R020 gating.

SM11-R020 is **byte-identical** text vs CPU (-ngl 0, same seed/temperature/top_k)
before any hybrid **speed** claim. Divergence with two qualitatively fine answers
is not an automatic user-facing regression, but it blocks scored tok/s wins until
reviewed.

Writes run_dir/results.jsonl, SUMMARY.md, and HUMAN_EVAL.md (side-by-side prompts).
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import familia_auth  # noqa: E402

# Lean panel: matrix prompt + spec-style + one coding task opening.
PROMPTS = [
    {
        "id": "matrix-bullets",
        "system": "You are a helpful assistant.",
        "user": "Explain binary search in three short bullet points.",
    },
    {
        "id": "iso-date",
        "system": "You are a helpful assistant.",
        "user": (
            "Write a Python function that parses an ISO 8601 date string and returns "
            "(year, month, day). Include a docstring and two asserts."
        ),
    },
    {
        "id": "balanced-brackets-lead",
        "system": "You are a careful Python programmer. Reply with one python code block.",
        "user": (
            "Implement `is_balanced(s: str) -> bool` for strings of `()[]{}`. "
            "Return only the function in a python fenced block."
        ),
    },
]


def _chat(url: str, port: int, system: str, user: str, max_tokens: int, timeout: float) -> dict:
    body = {
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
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
    data = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode())
    wall = time.time() - t0
    if data.get("error"):
        raise RuntimeError(data["error"])
    tm = data.get("timings") or {}
    msg = (data.get("choices") or [{}])[0].get("message") or {}
    text = (msg.get("content") or "") + (msg.get("reasoning_content") or "")
    return {
        "wall_s": round(wall, 3),
        "text": text,
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "gen_tps": tm.get("predicted_per_second"),
        "prompt_tps": tm.get("prompt_per_second"),
        "predicted_n": tm.get("predicted_n"),
        "cache_n": tm.get("cache_n"),
        "prompt_n": tm.get("prompt_n"),
    }


def _wait_health(port: int, proc: subprocess.Popen, log_path: Path, timeout: int) -> int:
    for i in range(0, timeout, 2):
        if proc.poll() is not None:
            tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-20:]
            raise RuntimeError(f"server exited rc={proc.returncode}: " + " | ".join(tail))
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=3)
            return i
        except Exception:
            time.sleep(2)
    raise RuntimeError("health timeout")


def _spawn(cfg: str, port: int, a) -> tuple[subprocess.Popen, Path]:
    model = os.path.expanduser(a.model)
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
        "--temp",
        "0",
        "--top-k",
        "1",
        "--api-key-file",
        key_file,
    ]
    sm11_extra = [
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
    env = os.environ.copy()
    if cfg == "cpu_ngl0":
        args += ["-ngl", "0"]
    else:
        args += ["-ngl", "auto"] + sm11_extra
        libdir = str(Path(bin_p).parent)
        env["GGML_BACKEND_PATH"] = os.path.join(libdir, "libggml-sm11.so")
        env["LD_LIBRARY_PATH"] = libdir + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
        for k, v in a.sm11_env.items():
            env[k] = str(v)
    log_path = Path(a.run_dir) / f"server-{cfg}.log"
    if cfg == "sm11_hvvram1_main":
        env_sh = str(ROOT / "gpu-legacy/scripts/nv-sglrun-env.sh")
        cmd = ["sh", "-c", '. "$1" && shift && nv_sglrun "$@"', "sh", env_sh] + args
    else:
        cmd = args
    proc = subprocess.Popen(cmd, stdout=log_path.open("w"), stderr=subprocess.STDOUT, env=env)
    _wait_health(port, proc, log_path, a.health_wait)
    return proc, log_path


def _first_diff(a: str, b: str) -> str:
    for i, (ca, cb) in enumerate(zip(a, b)):
        if ca != cb:
            return f"char {i}: cpu={ca!r} sm11={cb!r}"
    if len(a) != len(b):
        return f"length cpu={len(a)} sm11={len(b)} (prefix matched {min(len(a), len(b))})"
    return "identical"


def _human_eval_md(rows: list[dict], r020_note: str) -> str:
    lines = [
        "# Greedy CPU vs SM11 — human evaluation",
        "",
        r020_note,
        "",
        "For each prompt, compare answers on: **correctness**, **format**, and whether the ",
        "difference would matter for your use case. SM11-R020 speed gating only cares about ",
        "**byte identity** vs CPU.",
        "",
    ]
    for row in rows:
        pid = row["prompt_id"]
        lines += [
            f"## {pid}",
            "",
            f"**User:** {row['user']}",
            "",
            f"**Byte-identical:** {'yes' if row['identical'] else 'no'} — {row['diff_note']}",
            "",
            "### CPU (`-ngl 0`)",
            "",
            "```",
            row["cpu_text"].rstrip(),
            "```",
            "",
            f"(sha256 `{row['cpu_sha'][:16]}…`, gen_tps={row.get('cpu_gen_tps')})",
            "",
            "### SM11 (`SSM_CONV` / partial `-ngl`)",
            "",
            "```",
            row["sm11_text"].rstrip(),
            "```",
            "",
            f"(sha256 `{row['sm11_sha'][:16]}…`, gen_tps={row.get('sm11_gen_tps')})",
            "",
        ]
        if not row["identical"]:
            ud = difflib.unified_diff(
                row["cpu_text"].splitlines(keepends=True),
                row["sm11_text"].splitlines(keepends=True),
                fromfile="cpu",
                tofile="sm11",
                lineterm="",
            )
            diff = "".join(ud)
            if diff:
                lines += ["### Unified diff", "", "```diff", diff.rstrip(), "```", ""]
        lines += [
            "### Human notes (fill in)",
            "",
            "- Factual / logic: ",
            "- Format / style: ",
            "- Accept SM11 answer for fleet? (yes / no / only if matched): ",
            "",
            "---",
            "",
        ]
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-dir", default="")
    ap.add_argument("--max-tokens", type=int, default=64)
    ap.add_argument("--ctx", type=int, default=2048)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--batch", type=int, default=512)
    ap.add_argument("--ubatch", type=int, default=32)
    ap.add_argument("--port-cpu", type=int, default=18400)
    ap.add_argument("--port-sm11", type=int, default=18401)
    ap.add_argument("--health-wait", type=int, default=600)
    ap.add_argument("--timeout", type=float, default=1800)
    ap.add_argument("--bin", default=os.environ.get("LLAMA_SERVER_BIN", ""))
    ap.add_argument("--model", default="~/.local/share/gguf/models/general/LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf")
    ap.add_argument(
        "--prompt-id",
        action="append",
        help="Subset of prompt ids (default: all panel prompts)",
    )
    a = ap.parse_args(argv)
    if not a.bin:
        a.bin = str(ROOT / "code-bootstraps-llama.cpp/build-freebsd-amd64-sm11-b12977/bin/llama-server")
    if not a.run_dir:
        a.run_dir = f"/tmp/sm11-greedy-equiv/{time.strftime('%Y%m%dT%H%M%S')}"
    Path(a.run_dir).mkdir(parents=True, exist_ok=True)
    a.sm11_env = {
        "SM11_HVVVRAM": "1",
        "SM11_HVVVRAM_MAP": "hybrid",
        "SM11_ARENA_MIB": "32",
        "SM11_GPU_OPS": os.environ.get("FAMILIA_SM11_GPU_OPS", os.environ.get("SM11_GPU_OPS", "SSM_CONV")),
    }

    prompts = [p for p in PROMPTS if not a.prompt_id or p["id"] in a.prompt_id]
    if not prompts:
        sys.exit("sm11_greedy_equiv: no prompts selected")

    results_path = Path(a.run_dir) / "results.jsonl"
    eval_rows: list[dict] = []

    for cfg, port in (("cpu_ngl0", a.port_cpu), ("sm11_hvvram1_main", a.port_sm11)):
        print(f"\n=== {cfg} :{port} (single-shot, no warmup) ===", flush=True)
        proc, _ = _spawn(cfg, port, a)
        url = f"http://127.0.0.1:{port}"
        cfg_rows = []
        try:
            for p in prompts:
                r = _chat(url, port, p["system"], p["user"], a.max_tokens, a.timeout)
                rec = {"config": cfg, "prompt_id": p["id"], **r}
                cfg_rows.append(rec)
                print(
                    f"  {p['id']}: gen_tps={r.get('gen_tps')} cache_n={r.get('cache_n')} "
                    f"sha={r['sha256'][:12]}",
                    flush=True,
                )
                with results_path.open("a") as f:
                    f.write(json.dumps(rec) + "\n")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
            time.sleep(2)

        if cfg == "cpu_ngl0":
            cpu_by_id = {r["prompt_id"]: r for r in cfg_rows}
        else:
            sm11_by_id = {r["prompt_id"]: r for r in cfg_rows}

    identical_n = 0
    for p in prompts:
        c = cpu_by_id[p["id"]]
        s = sm11_by_id[p["id"]]
        same = c["text"] == s["text"]
        if same:
            identical_n += 1
        eval_rows.append(
            {
                "prompt_id": p["id"],
                "user": p["user"],
                "identical": same,
                "diff_note": _first_diff(c["text"], s["text"]),
                "cpu_text": c["text"],
                "sm11_text": s["text"],
                "cpu_sha": c["sha256"],
                "sm11_sha": s["sha256"],
                "cpu_gen_tps": c.get("gen_tps"),
                "sm11_gen_tps": s.get("gen_tps"),
            }
        )

    r020_pass = identical_n == len(prompts)
    r020_note = (
        f"**SM11-R020 (speed gate):** {'PASS' if r020_pass else 'FAIL'} "
        f"— {identical_n}/{len(prompts)} prompts byte-identical to CPU "
        f"(temperature=0, seed=0, top_k=1, max_tokens={a.max_tokens})."
    )
    summary = [
        "# SM11 greedy equivalence",
        "",
        r020_note,
        "",
        f"Run: `{a.run_dir}`",
        "",
        "| prompt | identical | first diff | cpu sha | sm11 sha |",
        "|--------|-----------|------------|---------|----------|",
    ]
    for row in eval_rows:
        summary.append(
            f"| {row['prompt_id']} | {'yes' if row['identical'] else 'no'} | "
            f"{row['diff_note'][:40]} | `{row['cpu_sha'][:8]}` | `{row['sm11_sha'][:8]}` |"
        )
    summary.append("")
    summary.append("Human review: see `HUMAN_EVAL.md` in this directory.")
    (Path(a.run_dir) / "SUMMARY.md").write_text("\n".join(summary) + "\n", encoding="utf-8")
    (Path(a.run_dir) / "HUMAN_EVAL.md").write_text(_human_eval_md(eval_rows, r020_note), encoding="utf-8")
    print("\n" + r020_note, flush=True)
    print(f"Wrote {a.run_dir}/SUMMARY.md and HUMAN_EVAL.md", flush=True)
    return 0 if r020_pass else 2


if __name__ == "__main__":
    sys.exit(main())