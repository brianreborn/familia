#!/usr/bin/env python3
"""Inference optimisation: quick speed check of a running local server.

usage: python3 scripts/inference_opt.py [--port N] [--key-file FILE] [--prefill 128]
                                        [--gen 32] [--reps 2] [--label NAME] [--full]
       python3 scripts/inference_opt.py verify

Uses the vendored inference-optimisation skill (skills/inference-optimisation, MIT,
pinned in pins.txt and UPSTREAM). Default run: verify the vendored files against
UPSTREAM sha256, find the server on 127.0.0.1:PORT (default 9931), then measure
cold prefill tok/s (about --prefill prompt tokens) and decode tok/s (--gen tokens),
median of --reps. --full runs the skill's own bench.py (slow). The server is never
started or stopped here. Loopback only. The key is read from the instance key file
and is never printed. Results append to ledger.jsonl in the state directory
(~/.local/state/familia/inference-opt). Exit 0 ok, 3 no server, 4 pin mismatch.
Next step for an agent: read skills/inference-optimisation/SKILL.md (hill-climb loop).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import statistics
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.join(os.path.dirname(HERE), "skills", "inference-optimisation")
sys.path.insert(0, HERE)
import familia_auth  # noqa: E402
from loopback import is_loopback  # noqa: E402


def verify(skill=SKILL):
    """Return a list of problems; empty means every vendored file matches UPSTREAM."""
    bad = []
    try:
        lines = open(os.path.join(skill, "UPSTREAM"), encoding="utf-8").read().splitlines()
    except OSError:
        return ["UPSTREAM missing"]
    n = 0
    for ln in lines:
        if not ln.strip() or ln.startswith("#"):
            continue
        digest, _, rel = ln.partition("  ")
        n += 1
        try:
            got = hashlib.sha256(open(os.path.join(skill, rel), "rb").read()).hexdigest()
        except OSError:
            bad.append(rel + ": missing")
            continue
        if got != digest:
            bad.append(rel + ": sha256 mismatch")
    return bad or ([] if n else ["UPSTREAM lists no files"])


def load_bench(skill=SKILL):
    spec = importlib.util.spec_from_file_location("skill_bench", os.path.join(skill, "scripts", "bench.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    d = os.path.join(base, "familia", "inference-opt")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", nargs="?", default="run", choices=["run", "verify"])
    ap.add_argument("--port", type=int, default=familia_auth.DEFAULT_PORT)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--key-file", default="")
    ap.add_argument("--prefill", type=int, default=128)
    ap.add_argument("--gen", type=int, default=32)
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--label", default="baseline")
    ap.add_argument("--full", action="store_true")
    a = ap.parse_args(argv)
    problems = verify()
    if problems:
        print("inference_opt: vendored skill does not match UPSTREAM: " + "; ".join(problems), file=sys.stderr)
        return 4
    if a.cmd == "verify":
        print("inference_opt: vendored skill matches UPSTREAM")
        return 0
    if not is_loopback(a.host):
        print("inference_opt: loopback servers only", file=sys.stderr)
        return 2
    base = f"http://{a.host}:{a.port}"
    key = familia_auth._read_nofollow(a.key_file) if a.key_file else familia_auth.key_for_url(base)
    key = familia_auth._first_key_in(key) if key and "\n" in key else key
    op = urllib.request.build_opener()
    if key:
        op.addheaders = [("Authorization", "Bearer " + key)]
    urllib.request.install_opener(op)
    bench = load_bench()
    srv = bench.Server({"base_url": base, "model": "default"})
    try:
        ids = [m.get("id") for m in srv.get("/v1/models", timeout=10).get("data") or []]
    except Exception as e:  # noqa: BLE001
        print(f"inference_opt: nothing answers on {base} ({type(e).__name__}); start a server first", file=sys.stderr)
        return 3
    model = ids[0] if ids else "default"
    srv.cfg["model"] = model
    out = state_dir()
    if a.full:
        cfg = {"name": a.label, "base_url": base, "model": model, "concurrency": 2, "prefill_lengths": [1024]}
        p = os.path.join(out, "config-" + a.label + ".json")
        json.dump(cfg, open(p, "w"))
        os.chdir(out)
        bench.run(p, reps=3)
        return 0
    srv.chat("Say hello.", 8)  # warm-up, not measured
    pre, dec = [], []
    for i in range(a.reps):
        prompt, _ = bench.document(a.prefill, seed=1000 + i)
        r = srv.chat(prompt, 1, temperature=0.0)
        if r["prompt_tokens"]:
            pre.append(round(r["prompt_tokens"] / r["ttft"], 2))
        r = srv.chat(bench.PROMPTS[i % len(bench.PROMPTS)], a.gen)
        if r["decode"]:
            dec.append(round(r["decode"], 2))
    row = {"name": a.label, "time": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model,
           "pp_tok_s": round(statistics.median(pre), 2) if pre else None, "pp_all": pre,
           "gen_tok_s": round(statistics.median(dec), 2) if dec else None, "gen_all": dec,
           "prefill_tokens": a.prefill, "gen_tokens": a.gen}
    with open(os.path.join(out, "ledger.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps(row))
    return 0


if __name__ == "__main__":
    sys.exit(main())
