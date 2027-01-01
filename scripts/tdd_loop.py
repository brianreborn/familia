#!/usr/bin/env python3
"""TDD loop: a local tool-enabled coder model fixes a failing existing test on another host.

usage: python3 scripts/tdd_loop.py --target SSHALIAS [--port 18200] [--key-file FILE]
         [--test tests/test_loopback_tr6.py] [--file scripts/loopback.py]
         [--seed-bug 'OLD=>NEW'] [--max-iter 3] [--log tdd-loop.jsonl]

Runs where the model server is reachable (loopback PORT) and drives TARGET over ssh
(BatchMode, nice 19). Works in a private scratch copy of the target's familia checkout
(mktemp -d under umask 077, removed at the end); the real checkout is never edited.
Loop: run the existing test (red/green target) -> if red, send the failure and the file
to the model, which answers one line fix as JSON {"line": N, "new": "..."} ->
apply it in the scratch copy -> rerun. Stops at green or after --max-iter attempts.
--seed-bug first plants a known bug in FILE so the run starts red. Every iteration is
appended to --log. Exit 0 green, 1 still red. No keys are printed or logged.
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

DEFAULT_BUG = "return (mapped or ip).is_loopback=>return ip.is_loopback"


def ssh(target, script, timeout=300, stdin=None):
    p = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", target,
                        "nice -n 19 sh -c " + shlex.quote(script)],
                       input=stdin, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout + p.stderr)


def ask(base, key, prompt):
    body = {"model": "default", "temperature": 0.2, "max_tokens": 160, "chat_template_kwargs": {"enable_thinking": False}, "messages": [
        {"role": "system", "content": "You fix bugs. Answer with ONLY a JSON object {\"line\": line number, \"new\": the full corrected line, with its indentation}. No prose."},
        {"role": "user", "content": prompt}]}
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())["choices"][0]["message"].get("content") or ""


def parse_edit(text):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except ValueError:
        return None
    return (int(d["line"]), d["new"]) if isinstance(d.get("new"), str) and str(d.get("line", "")).isdigit() else None


def apply_edit(target, scratch, path, old, new):
    """Replace one line (old = line number) or one exact unique snippet (old = text) in the scratch copy."""
    code = ("import sys,json;p=sys.argv[1];o,n=json.load(sys.stdin);s=open(p).read()\n"
            "if isinstance(o,int):\n L=s.split('\\n')\n if not 1<=o<=len(L): sys.exit(3)\n L[o-1]=n; open(p,'w').write('\\n'.join(L))\n"
            "else:\n sys.exit(3) if s.count(o)!=1 else open(p,'w').write(s.replace(o,n))")
    rc, out = ssh(target, f"cd {scratch} && python3 -c {shlex.quote(code)} {shlex.quote(path)}",
                  stdin=json.dumps([old, new]))
    return rc == 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--target", required=True)
    ap.add_argument("--port", type=int, default=18200)
    ap.add_argument("--key-file", default="")
    ap.add_argument("--test", default="tests/test_loopback_tr6.py")
    ap.add_argument("--file", default="scripts/loopback.py")
    ap.add_argument("--seed-bug", default=DEFAULT_BUG)
    ap.add_argument("--max-iter", type=int, default=3)
    ap.add_argument("--log", default="tdd-loop.jsonl")
    a = ap.parse_args(argv)
    base = f"http://127.0.0.1:{a.port}"
    key = (familia_auth._read_nofollow(a.key_file) if a.key_file else familia_auth.key_for_url(base)) or ""
    log = open(a.log, "a", encoding="utf-8")

    def note(**kw):
        kw["t"] = time.strftime("%H:%M:%S")
        log.write(json.dumps(kw) + "\n")
        log.flush()
        print(json.dumps(kw)[:300], file=sys.stderr)

    rc, out = ssh(a.target, "umask 077; d=$(mktemp -d) && cp -R ~/familia/scripts \"$d\"/ && mkdir \"$d\"/tests && "
                  f"cp ~/familia/{a.test} \"$d\"/tests/ && echo \"$d\"")
    scratch = out.strip().splitlines()[-1] if rc == 0 and out.strip() else ""
    if not scratch.startswith("/"):
        note(event="scratch_failed", out=out[-300:])
        return 1
    green = False
    try:
        if a.seed_bug:
            old, new = a.seed_bug.split("=>", 1)
            note(event="seed_bug", ok=apply_edit(a.target, scratch, a.file, old, new))
        for i in range(a.max_iter + 1):
            rc, out = ssh(a.target, f"cd {scratch} && python3 -m pytest -q -x -p no:cacheprovider {a.test} 2>&1 | tail -25")
            red = "failed" in out or "error" in out.lower()
            note(event="test", iter=i, green=not red, tail=out[-600:])
            if not red and "passed" in out:
                green = True
                break
            if i == a.max_iter:
                break
            _, src = ssh(a.target, f"cd {scratch} && awk '{{printf \"%d: %s\\n\", NR, $0}}' {a.file} | tail -n 24")
            reply = ask(base, key, f"A test fails.\n--- test output ---\n{out[-900:]}\n--- {a.file} (numbered lines) ---\n{src[-1800:]}\n"
                        "Fix the bug. Reply only with JSON {\"line\": N, \"new\": \"...\"}. "
                        "line is the number of the one line that is wrong; new is that whole line, fixed.")
            edit = parse_edit(reply)
            ok = bool(edit) and apply_edit(a.target, scratch, a.file, *edit)
            note(event="edit", iter=i, parsed=bool(edit), applied=ok, old=edit[0] if edit else "",
                 new=edit[1][:200] if edit else "", reply=reply[:300] if not edit else "")
    finally:
        ssh(a.target, f"rm -rf {scratch}")
    note(event="result", green=green)
    print("GREEN" if green else "RED")
    return 0 if green else 1


if __name__ == "__main__":
    sys.exit(main())
