#!/usr/bin/env python3
"""Agent loop: a local tool-enabled model runs the inference-optimisation steps on a remote host.

usage: python3 scripts/inference_opt_agent.py --target SSHALIAS [--port 18200] [--key-file FILE]
                                              [--task-file FILE] [--max-steps 12] [--log FILE]

The model (llama-server on 127.0.0.1:PORT, started with tools, OpenAI chat API) gets the
skill's rules and the task, and one tool, run_on_target(command). Each call runs on the
target as `ssh -o BatchMode=yes TARGET nice -n 19 sh -c COMMAND` with a timeout and
truncated output. Commands with sudo, reboot, shutdown, passwd or rm -rf are refused.
Every tool call and result is appended to the log (jsonl). No keys are printed or logged.
The default task is skills/inference-optimisation's quick speed check (scripts/inference_opt.py).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import familia_auth  # noqa: E402

RULES = (
    "You drive a remote Linux host through the tool run_on_target(command). Follow the "
    "inference-optimisation method: measure first, change one thing at a time, compare medians. "
    "Keep runs short and low priority. Never use sudo, never reboot, never touch passwords. "
    "Call the tool for every step; when done, reply with a short table of the numbers you measured."
)
REFUSE = re.compile(r"\b(sudo|reboot|shutdown|halt|poweroff|passwd|su)\b|rm\s+-rf|mkfs|dd\s+if=")


def run_remote(target, command, timeout=180):
    if REFUSE.search(command):
        return "refused: command not allowed"
    try:
        p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", target,
                            "nice -n 19 sh -c " + shlex.quote(command)],
                           capture_output=True, text=True, timeout=timeout)
        out = (p.stdout + p.stderr).strip()
        return f"exit {p.returncode}\n" + out[-3000:]
    except subprocess.TimeoutExpired:
        return "timeout after %ss" % timeout


def chat(base, key, messages, tools):
    body = {"model": "default", "messages": messages, "tools": tools, "temperature": 0.3, "max_tokens": 700}
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read())["choices"][0]["message"]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--target", required=True)
    ap.add_argument("--port", type=int, default=18200)
    ap.add_argument("--key-file", default="")
    ap.add_argument("--task-file", default="")
    ap.add_argument("--max-steps", type=int, default=12)
    ap.add_argument("--log", default="inference-opt-agent.jsonl")
    a = ap.parse_args(argv)
    base = f"http://127.0.0.1:{a.port}"
    key = (familia_auth._read_nofollow(a.key_file) if a.key_file else familia_auth.key_for_url(base)) or ""
    task = open(a.task_file, encoding="utf-8").read() if a.task_file else \
        "On the target, run: python3 ~/familia/scripts/inference_opt.py --port 18300 and report pp_tok_s and gen_tok_s."
    tools = [{"type": "function", "function": {
        "name": "run_on_target", "description": "Run one shell command on the target host; returns exit code and output.",
        "parameters": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}}}]
    msgs = [{"role": "system", "content": RULES}, {"role": "user", "content": task}]
    log = open(a.log, "a", encoding="utf-8")
    final = ""
    for step in range(a.max_steps):
        m = chat(base, key, msgs, tools)
        msgs.append({k: v for k, v in m.items() if k in ("role", "content", "tool_calls") and v is not None})
        calls = m.get("tool_calls") or []
        if not calls:
            final = m.get("content") or ""
            break
        for c in calls:
            try:
                cmd = json.loads(c["function"]["arguments"]).get("command", "")
            except Exception:  # noqa: BLE001
                cmd = ""
            res = run_remote(a.target, cmd) if cmd else "error: no command"
            log.write(json.dumps({"t": time.strftime("%H:%M:%S"), "step": step, "command": cmd, "result": res}) + "\n")
            log.flush()
            msgs.append({"role": "tool", "tool_call_id": c.get("id", ""), "content": res})
    log.write(json.dumps({"final": final}) + "\n")
    print(final)
    return 0 if final else 1


if __name__ == "__main__":
    sys.exit(main())
