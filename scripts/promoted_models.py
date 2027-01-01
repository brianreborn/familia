#!/usr/bin/env python3
"""promoted_models.py: pick the promoted local model for a purpose and a host.

The list is registry/promoted-models.yaml (one file). This module is the only reader.

Usage:
  promoted_models.py select --purpose review|triage|chat [--kind phone|desktop|laptop]
                            [--total-mib N] [--budget-mib N] [--models-dir DIR ...] [--json]
  promoted_models.py picks  [same host flags]        # one line per purpose
  promoted_models.py check                           # registry sanity, exit 1 on a problem

Python API (installer, phone worker, proto chat):
  load(path=None) -> dict
  device_size(kind, total_mib, reg=None) -> "small"|"medium"|"large"
  need_mib(key_or_entry, ctx=None, reg=None) -> int
  select(purpose, budget_mib, total_mib, kind="desktop", model_dirs=None, reg=None) -> dict|None
  picks(budget_mib, total_mib, kind="desktop", model_dirs=None, reg=None) -> {purpose: dict|None}
  check(reg=None) -> [problem, ...]

A pick is {key, file, repo, revision, sha256, bytes, url, quant, need_mib, size, status,
catalog_key, thinking}; status is "present" (path set) or "downloadable".
Host memory defaults: FAMILIA_RAM_MIB (available) or /proc/meminfo; budget is available
minus 512 MiB headroom and the 256 MiB sidecar reserve (same numbers as install/lib/oneshot.py).
No network access. Output is ASCII.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REGISTRY = os.path.join(ROOT, "registry", "promoted-models.yaml")
PURPOSES = ("review", "triage", "chat")
SIZES = ("small", "medium", "large")
HEADROOM_MIB = 512
SIDECAR_BUDGET_MIB = 256

_CACHE = {}


def load(path=None):
    path = path or REGISTRY
    if path not in _CACHE:
        with open(path, encoding="ascii") as fh:
            _CACHE[path] = yaml.safe_load(fh)
    return _CACHE[path]


def device_size(kind, total_mib, reg=None):
    reg = reg or load()
    rows = reg["device_sizes"].get(kind) or reg["device_sizes"]["default"]
    for row in rows:
        cap = row.get("max_total_mib")
        if cap is None or int(total_mib) < int(cap):
            return row["size"]
    return rows[-1]["size"]


def _entry(key_or_entry, reg):
    if isinstance(key_or_entry, dict):
        return key_or_entry
    return reg["models"][key_or_entry]


def need_mib(key_or_entry, ctx=None, reg=None):
    reg = reg or load()
    e = _entry(key_or_entry, reg)
    ctx = int(ctx or reg.get("ctx", 16384))
    weights = (int(e["bytes"]) + 1048575) // 1048576
    kv = (int(e["kv_kib_per_token"]) * ctx + 1023) // 1024
    return weights + kv + int(reg.get("overhead_mib", 256))


def default_model_dirs(environ=None):
    env = os.environ if environ is None else environ
    out = []
    if env.get("FAMILIA_MODELS_DIR"):
        out.append(env["FAMILIA_MODELS_DIR"])
    home = env.get("HOME") or os.path.expanduser("~")
    out.append(os.path.join(home, ".local", "share", "gguf"))
    out.append(os.path.join(home, "models"))
    return out


def find_file(name, model_dirs, depth=4):
    for top in model_dirs or ():
        if not os.path.isdir(top):
            continue
        base = top.rstrip(os.sep).count(os.sep)
        for cur, dirs, files in os.walk(top):
            if name in files:
                return os.path.join(cur, name)
            if cur.count(os.sep) - base >= depth:
                dirs[:] = []
    return ""


def url_of(e):
    return "https://huggingface.co/%s/resolve/%s/%s" % (e["repo"], e["revision"], e["file"])


def _downloadable(e):
    sha = str(e.get("sha256") or "")
    return bool(e.get("repo") and e.get("revision") and e.get("file")) and len(sha) == 64


def select(purpose, budget_mib, total_mib, kind="desktop", model_dirs=None, reg=None, why=None):
    """Best promoted model for purpose that fits. why, if a list, gets one line per skip."""
    reg = reg or load()
    if purpose not in PURPOSES:
        raise ValueError("unknown purpose %s" % purpose)
    size = device_size(kind, total_mib, reg)
    note = why.append if isinstance(why, list) else (lambda _m: None)
    for key in reg["rank"][purpose]:
        e = reg["models"][key]
        if purpose not in e.get("purposes", ()) or purpose in (e.get("never_for") or ()):
            note("%s: not promoted for %s" % (key, purpose))
            continue
        if size not in e.get("sizes", ()):
            note("%s: not for %s devices" % (key, size))
            continue
        kinds = e.get("kinds") or ["any"]
        if "any" not in kinds and kind not in kinds:
            note("%s: not qualified on %s" % (key, kind))
            continue
        need = need_mib(e, reg=reg)
        if need > int(budget_mib):
            note("%s: needs %s MiB, budget %s" % (key, need, budget_mib))
            continue
        path = find_file(e["file"], model_dirs)
        if not path and not _downloadable(e):
            note("%s: not present and no pinned download" % key)
            continue
        return {
            "key": key, "purpose": purpose, "file": e["file"], "repo": e["repo"],
            "revision": e["revision"], "sha256": e["sha256"], "bytes": int(e["bytes"]),
            "url": url_of(e), "quant": e["quant"], "need_mib": need, "size": size,
            "status": "present" if path else "downloadable", "path": path,
            "catalog_key": e.get("catalog_key", ""), "thinking": e.get("thinking", ""),
        }
    return None


def picks(budget_mib, total_mib, kind="desktop", model_dirs=None, reg=None):
    return {p: select(p, budget_mib, total_mib, kind, model_dirs, reg) for p in PURPOSES}


def check(reg=None):
    reg = reg or load()
    bad = []
    models = reg.get("models") or {}
    for purpose in PURPOSES:
        for key in reg["rank"].get(purpose) or ():
            if key not in models:
                bad.append("rank %s names unknown model %s" % (purpose, key))
    for key, e in models.items():
        for f in ("repo", "revision", "file", "quant", "sha256", "bytes", "kv_kib_per_token", "purposes", "sizes"):
            if e.get(f) in (None, "", []):
                bad.append("%s: missing %s" % (key, f))
        sha = str(e.get("sha256") or "")
        if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
            bad.append("%s: sha256 is not 64 lowercase hex" % key)
        if set(e.get("purposes") or ()) & set(e.get("never_for") or ()):
            bad.append("%s: purpose and never_for overlap" % key)
        for s in e.get("sizes") or ():
            if s not in SIZES:
                bad.append("%s: unknown size %s" % (key, s))
        for p in e.get("purposes") or ():
            if key not in (reg["rank"].get(p) or ()):
                bad.append("%s: purpose %s but not ranked" % (key, p))
    for key, e in (reg.get("demoted") or {}).items():
        if key in models:
            bad.append("%s: both promoted and demoted" % key)
    return bad


def host_memory(environ=None):
    """(total_mib, budget_mib). FAMILIA_RAM_MIB is the available reading (tests, override)."""
    env = os.environ if environ is None else environ
    total = avail = None
    try:
        with open("/proc/meminfo", encoding="ascii", errors="replace") as fh:
            for line in fh:
                p = line.split()
                if p[0] == "MemTotal:":
                    total = int(p[1]) // 1024
                elif p[0] == "MemAvailable:":
                    avail = int(p[1]) // 1024
    except OSError:
        pass
    if env.get("FAMILIA_RAM_MIB", "").isdigit():
        avail = int(env["FAMILIA_RAM_MIB"])
        total = total or avail
    if env.get("FAMILIA_TOTAL_MIB", "").isdigit():
        total = int(env["FAMILIA_TOTAL_MIB"])
    if avail is None:
        avail = total or 0
    return int(total or 0), max(0, int(avail) - HEADROOM_MIB - SIDECAR_BUDGET_MIB)


def _host_args(p):
    p.add_argument("--kind", default=os.environ.get("FAMILIA_HOST_KIND", "desktop"))
    p.add_argument("--total-mib", type=int)
    p.add_argument("--budget-mib", type=int)
    p.add_argument("--models-dir", action="append")
    p.add_argument("--json", action="store_true")


def _fmt(purpose, pick):
    if not pick:
        return "%s=none" % purpose
    return "%s=%s file=%s need_mib=%s size=%s status=%s" % (
        purpose, pick["key"], pick["file"], pick["need_mib"], pick["size"], pick["status"])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="promoted_models")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--purpose", required=True, choices=PURPOSES)
    s.add_argument("--why", action="store_true")
    _host_args(s)
    _host_args(sub.add_parser("picks"))
    sub.add_parser("check")
    a = ap.parse_args(argv)
    if a.cmd == "check":
        bad = check()
        for b in bad:
            print("promoted-models: " + b, file=sys.stderr)
        print("promoted-models: %s" % ("OK" if not bad else "%d problem(s)" % len(bad)))
        return 1 if bad else 0
    total, budget = host_memory()
    total = a.total_mib if a.total_mib is not None else total
    budget = a.budget_mib if a.budget_mib is not None else budget
    dirs = a.models_dir or default_model_dirs()
    if a.cmd == "select":
        why = []
        pick = select(a.purpose, budget, total, a.kind, dirs, why=why)
        if a.why:
            for w in why:
                print("skip " + w, file=sys.stderr)
        print(json.dumps(pick) if a.json else _fmt(a.purpose, pick))
        return 0 if pick else 1
    out = picks(budget, total, a.kind, dirs)
    if a.json:
        print(json.dumps(out))
    else:
        for p in PURPOSES:
            print(_fmt(p, out[p]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
