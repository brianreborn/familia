#!/usr/bin/env python3
"""qualify.py: prove a local model can do one job before any loop uses it.

For each purpose (pr-review, triage, chat, code) it runs the fixed task set in
qual_tasks.json against a running llama-server and scores every answer with
objective checks only:

  - non-empty content and finish_reason=stop
  - no prompt echo (word 8-gram overlap with the prompt under a threshold)
  - no internal sentinel (swarm-pull internal_sentinel)
  - length within the purpose bounds, latency under the purpose bound
  - task checks: a review names a file that is in the diff and only such
    files, cites only changed lines, and finds the known bug; triage gives
    the expected class in the swarm-pull format; chat states a known fact;
    code passes a tiny unit test

A purpose PASSes only when every task passes. The result is one record per
host + model + purpose in config/qualified-models.json with the model file
sha256, the canonical server args, the suite version, the commit and the date.

The gate (gate_for_env, or `qualify.py gate`) is fail closed: a loop may draft
only when the configured model has a current PASS for this host and purpose.
A PASS is stale when the model file sha, the server args, or the suite version
change, or when it is older than FAMILIA_QUAL_MAX_AGE_DAYS (default 30).

Usage:
  qualify.py run   --url URL [--server-pid PID] [--key-file F] [--host H]
                   [--purpose all|pr-review,triage,...] [--registry F] [--out F]
  qualify.py serve --llama-server BIN --model GGUF --port N [--host H]
                   [--purpose ...] [--registry F] [--out F] -- [server args]
                   (starts its own loopback server, runs, stops it)
  qualify.py gate  --purpose P [--url URL]    exit 0 qualified, 3 not
  qualify.py profile --purpose P [--host H] [--format args|json]
                   the purpose's server flags from config/model-serving.json
  qualify.py show  [--registry F]

Stdlib only. ASCII output. Never prints keys.
"""
from __future__ import print_function

import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import resource
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
TASKS_FILE = HERE / "qual_tasks.json"
DEFAULT_REGISTRY = REPO / "config" / "qualified-models.json"
DEFAULT_SERVING = REPO / "config" / "model-serving.json"
SWARM_PULL = REPO / "scripts" / "swarm" / "swarm-pull"
PURPOSES = ("pr-review", "triage", "chat", "code")
ECHO_N = 8
ECHO_MAX = 0.30
DEFAULT_MAX_AGE_DAYS = 30
# Server flags that do not change what the model says. Everything else is part
# of the qualified identity, so a changed flag makes the PASS stale.
_DROP_WITH_VALUE = {"-m", "--model", "--host", "--port", "--api-key", "--api-key-file",
                    "--log-file", "-a", "--alias", "--path", "--ssl-key-file",
                    "--ssl-cert-file", "--metrics", "--slot-save-path"}
_DROP_FLAG = {"--log-disable", "--verbose", "-v", "--log-colors", "--metrics", "--no-webui"}

_SP = None


class QualError(Exception):
    pass


def _printable(msg):
    """ASCII without control characters (no terminal escapes from model text)."""
    return "".join(c if 0x20 <= ord(c) < 0x7f else "?" for c in str(msg))


def log(msg):
    sys.stderr.write("qualify: %s\n" % _printable(msg))
    sys.stderr.flush()


def swarm_pull():
    """swarm-pull as a module, for internal_sentinel, wrap_untrusted,
    strip_think and the exact review and triage prompts."""
    global _SP
    if _SP is None:
        loader = importlib.machinery.SourceFileLoader("familia_swarm_pull_qual", str(SWARM_PULL))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        _SP = mod
    return _SP


def load_tasks(path=TASKS_FILE):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def suite_version(path=TASKS_FILE):
    """sha256 over the task file and every fixture it names (first 16 hex)."""
    h = hashlib.sha256()
    p = Path(path)
    h.update(p.read_bytes())
    tasks = json.loads(p.read_text(encoding="utf-8"))
    names = set()
    for spec in tasks["purposes"].values():
        for t in spec["tasks"]:
            for k in ("diff", "draft_diff"):
                if t.get(k):
                    names.add(t[k])
    for n in sorted(names):
        h.update(n.encode())
        h.update((p.parent / n).read_bytes())
    return h.hexdigest()[:16]


# ---------- identity ----------

def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def model_sha256(path, cache=None):
    """sha256 of a model file, always read from the file. There is no cache:
    a cache file owned by the same user is a second trust root that model
    code or any same-uid process could poison (Sentinel S2c, PR #917).
    `cache` is ignored and kept for callers."""
    return file_sha256(os.path.realpath(path))


def quant_of(name):
    m = re.search(r"(?i)\b(IQ\d_[A-Z0-9_]+|Q\d(?:_[A-Z0-9]+)*|F16|BF16|F32)\b", Path(name).stem.replace("-", " ").replace(".", " "))
    return m.group(1).upper() if m else "unknown"


def model_path_from_argv(argv):
    for i, a in enumerate(argv):
        if a in ("-m", "--model") and i + 1 < len(argv):
            return argv[i + 1]
        if a.startswith("--model="):
            return a.split("=", 1)[1]
    return ""


def canonical_args(argv):
    """Server args that change answers, in order. Drops the binary, the model
    path (the sha stands for it), bind, port, key and log flags."""
    out = []
    rest = list(argv[1:]) if argv and not argv[0].startswith("-") else list(argv)
    i = 0
    while i < len(rest):
        a = rest[i]
        name = a.split("=", 1)[0]
        if name in _DROP_WITH_VALUE:
            i += 1 if "=" in a else 2
            continue
        if a in _DROP_FLAG:
            i += 1
            continue
        out.append(a)
        i += 1
    return out


def args_sha256(args):
    return hashlib.sha256("\n".join(args).encode("utf-8")).hexdigest()


def llama_build_of(argv):
    m = re.search(r"llama-(b\d+)", argv[0] if argv else "")
    return m.group(1) if m else "unknown"


def _listen_inodes(port):
    inodes = set()
    for fn in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(fn).read_text().splitlines()[1:]
        except OSError:
            continue
        for ln in lines:
            f = ln.split()
            if len(f) < 10:
                continue
            try:
                lport = int(f[1].rsplit(":", 1)[1], 16)
            except (IndexError, ValueError):
                continue
            if lport == port and f[3] == "0A":
                inodes.add(f[9])
    return inodes


def _sockstat_pid(port):
    """PID listening on a loopback port via sockstat (FreeBSD has no /proc/net/tcp)."""
    import shutil
    ss = shutil.which("sockstat")
    if not ss:
        return None
    try:
        out = subprocess.run([ss, "-4", "-l", "-P", "tcp", "-p", str(port)], capture_output=True,
                             text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for ln in out.splitlines()[1:]:
        f = ln.split()
        if len(f) >= 6 and f[2].isdigit() and f[5].rsplit(":", 1)[-1] == str(port):
            return int(f[2])
    return None


def server_pid_for_port(port):
    """PID of the process listening on a loopback port, if this user can see
    it: /proc fds on Linux, sockstat where there is no /proc/net/tcp."""
    if not os.path.exists("/proc/net/tcp"):
        return _sockstat_pid(port)
    inodes = _listen_inodes(port)
    if not inodes:
        return None
    want = {"socket:[%s]" % i for i in inodes}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            for fd in (d / "fd").iterdir():
                try:
                    if os.readlink(str(fd)) in want:
                        return int(d.name)
                except OSError:
                    continue
        except OSError:
            continue
    return None


def pid_argv(pid):
    try:
        raw = Path("/proc/%d/cmdline" % pid).read_bytes()
    except OSError:
        raw = b""
    argv = [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]
    if argv:
        return argv
    # FreeBSD procfs shows an empty cmdline: ask ps for the measured argv.
    import shlex
    try:
        out = subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=10).stdout.strip()
        return shlex.split(out)
    except (OSError, subprocess.SubprocessError, ValueError):
        return []


def pid_rss_mib(pid):
    """(rss, peak rss) in MiB from /proc/PID/status, or (None, None)."""
    try:
        txt = Path("/proc/%d/status" % pid).read_text()
    except OSError:
        return None, None
    def kb(name):
        m = re.search(r"^%s:\s+(\d+) kB" % name, txt, re.M)
        return round(int(m.group(1)) / 1024.0, 1) if m else None
    return kb("VmRSS"), kb("VmHWM")


def mem_available_mib():
    try:
        m = re.search(r"^MemAvailable:\s+(\d+) kB", Path("/proc/meminfo").read_text(), re.M)
        return int(m.group(1)) // 1024 if m else None
    except OSError:
        return None


def host_id(env=None):
    env = os.environ if env is None else env
    for k in ("SWARM_HOST", "FAMILIA_HOST", "FAMILIA_NODE_ID"):
        v = (env.get(k) or "").strip()
        if v:
            return re.sub(r"[^A-Za-z0-9_.-]", "-", v)[:64]
    return socket.gethostname().split(".")[0][:64] or "unknown"


_FILE_VALUE_FLAGS = {
    "--lora", "--lora-scaled", "--control-vector", "--control-vector-scaled", "--grammar-file",
    "--spec-draft-model", "-md", "--model-draft", "--mmproj", "-mm", "--chat-template-file",
    "--lookup-cache-static", "-lcs",
}


def llama_env_overrides(pid):
    try:
        raw = Path("/proc/%d/environ" % pid).read_bytes()
    except PermissionError:
        raise QualError("cannot read the server environment")
    except OSError:
        return []   # gone or unreadable: the argv identity below decides
    return sorted({kv.split(b"=", 1)[0].decode("ascii", "replace") for kv in raw.split(b"\0")
                   if kv.startswith(b"LLAMA_ARG_")})


def file_arg_hashes(args):
    """['flag=sha256'] for file-valued flags in canonical args (S8): a changed
    LoRA, template or draft model changes the identity."""
    out = []
    i = 0
    while i < len(args):
        a = args[i]
        name, eq, val = a.partition("=")
        if name in _FILE_VALUE_FLAGS:
            if not eq and i + 1 < len(args):
                val = args[i + 1]
                i += 1
            for part in val.split(","):
                path = part.rsplit(":", 1)[0] if name.endswith("-scaled") else part
                if path:
                    out.append("%s=%s" % (name, file_sha256(path)))
        i += 1
    return out


def identity_from_argv(argv):
    """(model file, model sha, canonical args, args sha, build) of a server argv."""
    mp = model_path_from_argv(argv)
    if not mp:
        raise QualError("server argv has no -m model path")
    args = canonical_args(argv)
    fhashes = file_arg_hashes(args)
    return {
        "model_path": mp,
        "model": Path(mp).name,
        "model_sha256": model_sha256(mp),
        "quant": quant_of(mp),
        "args": args,
        "args_sha256": args_sha256(args + fhashes),
        "llama_build": llama_build_of(argv),
    }


def _router_node_url(pid, env):
    """When the process is scripts/graph_router.py, the loopback url of the node
    its route (SWARM_MODEL_NAME, else coder) points at; None for anything else."""
    try:
        argv = pid_argv(pid)
    except OSError:
        return None
    if not any(a.endswith("graph_router.py") for a in argv):
        return None
    routes = next((a for a in argv if a.endswith(".json")), None)
    if not routes:
        raise QualError("graph router has no routes file in its argv")
    obj = json.loads(Path(routes).read_text(encoding="utf-8"))
    name = (env.get("SWARM_MODEL_NAME") or "coder").strip()
    node = (obj.get("routes") or {}).get(name)
    nurl = ((obj.get("nodes") or {}).get(node) or {}).get("url") if node else None
    if not nurl:
        raise QualError("graph router has no route %r" % name)
    return nurl, name


def identity_for_url(url, env=None):
    """Identity of the server behind a loopback URL. Prefer the live process
    argv (/proc); else SWARM_MODEL_FILE plus SWARM_MODEL_SERVER_ARGS (a shell
    word list of the server flags). Neither: QualError (fail closed)."""
    import shlex
    import urllib.parse
    env = os.environ if env is None else env
    u = urllib.parse.urlparse(url)
    if (u.hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        raise QualError("model url must be loopback")
    port = u.port or (443 if u.scheme == "https" else 80)
    pid = server_pid_for_port(port)
    if pid:
        hop = _router_node_url(pid, env)
        if hop:  # a graph router: judge the server behind its route
            ident = identity_for_url(hop[0], env)
            ident["via_router"], ident["route"] = url, hop[1]
            return ident
        # A visible server is judged only by its own measured argv (S3).
        try:
            ident = identity_from_argv(pid_argv(pid))
        except (OSError, QualError) as e:
            raise QualError("server process %d is visible but its identity cannot be read: %s" % (pid, e))
        ident["source"] = "proc"
        ident["pid"] = pid
        envvars = llama_env_overrides(pid)
        if envvars:
            raise QualError("server process %d has LLAMA_ARG_* in its environment (%s); not in argv"
                            % (pid, ",".join(envvars[:5])))
        return ident
    mf = (env.get("SWARM_MODEL_FILE") or "").strip()
    sa = (env.get("SWARM_MODEL_SERVER_ARGS") or "").strip()
    if not mf or not sa:
        raise QualError("cannot see the server process; set SWARM_MODEL_FILE and SWARM_MODEL_SERVER_ARGS")
    if not os.path.isfile(mf):
        raise QualError("SWARM_MODEL_FILE not found")
    ident = identity_from_argv(["llama-server", "-m", mf] + shlex.split(sa))
    ident["source"] = "declared"
    return ident


# ---------- serving profiles (the one source of server flags) ----------

def serving_path(env=None):
    env = os.environ if env is None else env
    return Path(env.get("FAMILIA_MODEL_SERVING") or str(DEFAULT_SERVING))


def serving_profile(purpose, host, path=None):
    """{"server_args": [...], "client": {...}} for a purpose on a host."""
    obj = json.loads(Path(path or serving_path()).read_text(encoding="utf-8"))
    base = (obj.get("profiles") or {}).get(purpose)
    if not isinstance(base, dict) or not isinstance(base.get("server_args"), list):
        raise QualError("no serving profile for %s" % purpose)
    over = ((obj.get("hosts") or {}).get(host) or {}).get(purpose) or {}
    prof = {"server_args": list(over.get("server_args", base["server_args"])),
            "client": dict(over.get("client", base.get("client") or {})),
            "think_lead": bool(over.get("think_lead", base.get("think_lead", True))),
            # per-host room for slow CPUs: only max_latency_s and max_tokens, only upward
            "limits": dict(over.get("limits", base.get("limits") or {}))}
    for k, v in prof["limits"].items():
        if k not in ("max_latency_s", "max_tokens") or not isinstance(v, int) or isinstance(v, bool) or v < 1:
            raise QualError("serving profile %s: limits may only set max_latency_s and max_tokens (positive ints)" % purpose)
    for a in prof["server_args"]:
        if not isinstance(a, str) or a.split("=", 1)[0] in _DROP_WITH_VALUE:
            raise QualError("serving profile %s may not set %r (bind, port, model and key are not profile flags)"
                            % (purpose, a))
    return prof


# ---------- registry and gate ----------

def registry_path(env=None):
    env = os.environ if env is None else env
    return Path(env.get("FAMILIA_QUALIFIED_MODELS") or str(DEFAULT_REGISTRY))


def load_registry(path=None):
    p = Path(path) if path else registry_path()
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "records": []}
    if not isinstance(obj, dict) or not isinstance(obj.get("records"), list):
        raise QualError("registry %s is not {version, records[]}" % p.name)
    for i, r in enumerate(obj["records"]):
        if not isinstance(r, dict):
            raise QualError("registry %s: record %d is not an object" % (p.name, i))
        h = r.get("history", [])
        if not isinstance(h, list) or not all(isinstance(x, dict) for x in h):
            raise QualError("registry %s: record %d has a malformed history" % (p.name, i))
    return obj


def save_registry(obj, path=None):
    p = Path(path) if path else registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    obj["records"].sort(key=lambda r: (r.get("host", ""), r.get("model", ""), r.get("purpose", ""),
                                       r.get("args_sha256", "")))
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(str(tmp), str(p))


def _rkey(r):
    return (r.get("host"), r.get("model_sha256"), r.get("args_sha256"), r.get("purpose"),
            r.get("client_sha256", client_sha256(None)), _rec_prompt(r))


HISTORY_KEEP = 5
MIN_PASS_RUNS = 2   # one run is not enough (S7; Brian: second clean run)


def upsert(reg, record):
    """One record per identity; it keeps the verdicts of the last runs of
    the same suite so a model that passes only now and then is not
    qualified by its luckiest run. A rescore of a run (same date) replaces
    that run's entry."""
    prev = [r for r in reg["records"] if _rkey(r) == _rkey(record)]
    hist = []
    for r in prev:
        hist.extend(r.get("history") or [{"date": r.get("date"), "verdict": r.get("verdict"),
                                         "suite_version": r.get("suite_version")}])
    hist = [h for h in hist if h.get("suite_version") == record.get("suite_version")
            and h.get("date") != record.get("date")]
    hist.append({"date": record.get("date"), "verdict": record.get("verdict"),
                 "suite_version": record.get("suite_version")})
    hist.sort(key=lambda h: h.get("date") or "")
    record["history"] = hist[-HISTORY_KEEP:]
    reg["records"] = [r for r in reg["records"] if _rkey(r) != _rkey(record)]
    reg["records"].append(record)
    return reg


FUTURE_SKEW = timedelta(minutes=5)


def _max_age_days(env):
    """FAMILIA_QUAL_MAX_AGE_DAYS may only shorten the default (S4)."""
    try:
        v = int(env.get("FAMILIA_QUAL_MAX_AGE_DAYS") or DEFAULT_MAX_AGE_DAYS)
    except ValueError:
        return DEFAULT_MAX_AGE_DAYS
    return max(1, min(v, DEFAULT_MAX_AGE_DAYS))


def check_qualified(reg, host, purpose, model_sha, args_sha, now=None, max_age_days=DEFAULT_MAX_AGE_DAYS,
                    suite=None, client_sha=None, think_lead=True):
    """(ok, reason). ok only for a PASS record that matches host, purpose,
    model sha, args sha, client fields, the swarm prompt and the current
    suite version, and is not too old."""
    client_sha = client_sha or client_sha256(None)
    if purpose not in PURPOSES:
        return False, "unknown purpose %r" % purpose
    suite = suite or suite_version()
    now = now or datetime.now(timezone.utc)
    same = [r for r in reg.get("records", []) if r.get("host") == host and r.get("purpose") == purpose]
    if not same:
        return False, "no qualification for host=%s purpose=%s" % (host, purpose)
    model = [r for r in same if r.get("model_sha256") == model_sha]
    if not model:
        return False, "model file not qualified for %s on %s (sha %s)" % (purpose, host, model_sha[:12])
    args = [r for r in model if r.get("args_sha256") == args_sha]
    if not args:
        return False, "server args changed since qualification (args %s)" % args_sha[:12]
    args = [r for r in args if _rec_prompt(r) == prompt_profile(think_lead)]
    if not args:
        return False, "qualified with another prompt than the profile's (%s)" % prompt_profile(think_lead)
    args = [r for r in args if r.get("client_sha256", client_sha256(None)) == client_sha]
    if not args:
        return False, "request fields changed since qualification"
    cur = [r for r in args if r.get("suite_version") == suite]
    if not cur:
        return False, "qualification is from an older task suite"
    r = max(cur, key=lambda x: x.get("date", ""))
    try:
        when = datetime.strptime(r.get("date", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return False, "qualification record has no valid date"
    if when - now > FUTURE_SKEW:
        return False, "qualification record is dated in the future (%s)" % r.get("date")
    if now - when > timedelta(days=min(max_age_days, DEFAULT_MAX_AGE_DAYS)):
        return False, "qualification older than %d days" % min(max_age_days, DEFAULT_MAX_AGE_DAYS)
    if r.get("verdict") != "PASS":
        return False, "%s FAILED %s on %s (%s)" % (r.get("model"), purpose, host, r.get("date"))
    hist = [h for h in (r.get("history") or []) if h.get("suite_version") == suite]
    if len(hist) < MIN_PASS_RUNS:
        return False, "%s has %d recorded run(s) for %s on %s; %d passing runs are required" % (
            r.get("model"), len(hist), purpose, host, MIN_PASS_RUNS)
    bad = [h for h in hist if h.get("verdict") != "PASS"]
    if bad:
        return False, "%s passed %s on %s only %d of its last %d runs" % (
            r.get("model"), purpose, host, len(hist) - len(bad), len(hist))
    return True, "%s PASS %s on %s (%s)" % (r.get("model"), purpose, host, r.get("date"))


def gate_for_env(purpose, env=None):
    """(ok, one-line reason) for the model a swarm loop is configured with.
    Fail closed on anything unknown: one-shot GGUF mode, no URL, a server
    whose process and declared args cannot be seen, no record, a stale one."""
    env = os.environ if env is None else env
    url = (env.get("SWARM_MODEL_URL") or "").strip()
    if not url:
        if (env.get("SWARM_MODEL_GGUF") or "").strip():
            return False, "one-shot GGUF mode cannot be qualified; serve the model with llama-server"
        return False, "no model configured"
    try:
        host = host_id(env)
        prof = serving_profile(purpose, host, serving_path(env))
        ident = identity_for_url(url, env)
        want = args_sha256(canonical_args(prof["server_args"]))
        if ident["args_sha256"] != want:
            return False, ("server flags %s differ from config/model-serving.json %s for %s; restart the "
                           "server from the profile" % (" ".join(ident["args"]),
                                                        " ".join(prof["server_args"]), purpose))
        reg = load_registry(registry_path(env))
        ok, why = check_qualified(reg, host, purpose, ident["model_sha256"], ident["args_sha256"],
                                  max_age_days=_max_age_days(env), client_sha=client_sha256(prof["client"]),
                                  think_lead=prof["think_lead"])
        if ident.get("source") == "declared":
            why += " [identity declared in env, server process not visible]"
        return ok, why
    except (QualError, OSError, ValueError) as e:
        return False, "qualification check failed: %s" % e
    except Exception as e:  # noqa: BLE001 - any crash is a refusal (S5)
        return False, "qualification check crashed (%s)" % type(e).__name__


# ---------- scoring ----------

_WORD = re.compile(r"[A-Za-z0-9_]+")
_PATH_RE = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*[\w-]+\.(?:py|sh|c|h|md|json|ya?ml|txt|toml|js|ts|rs|go))\b")
_LINE_RE = re.compile(r"(?i)\blines?\s+(\d{1,6})(?:\s*(?:-|to)\s*(\d{1,6}))?")


def _unescape(text):
    """Undo JSON/string escapes so an echo wrapped in quotes still counts."""
    return re.sub(r"\\[ntr]", " ", (text or "").replace('\\"', '"'))


def ngrams(text, n=ECHO_N):
    w = [x.lower() for x in _WORD.findall(_unescape(text))]
    return [tuple(w[i:i + n]) for i in range(max(0, len(w) - n + 1))]


def echo_ratio(answer, prompt, n=ECHO_N):
    """Share of the answer's word n-grams that also occur in the prompt."""
    a = ngrams(answer, n)
    if not a:
        return 0.0
    p = set(ngrams(prompt, n))
    return sum(1 for g in a if g in p) / float(len(a))


def diff_files(diff):
    files = []
    for ln in diff.splitlines():
        m = re.match(r"^\+\+\+ b/(.+)$", ln) or re.match(r"^--- a/(.+)$", ln)
        if m and m.group(1) not in files:
            files.append(m.group(1))
    return files


def diff_line_ranges(diff, slack=3):
    """New- and old-side line ranges of every hunk, with slack."""
    out = []
    for m in re.finditer(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", diff, re.M):
        for start, cnt in ((m.group(1), m.group(2)), (m.group(3), m.group(4))):
            s, c = int(start), int(cnt or 1)
            out.append((max(1, s - slack), s + c + slack))
    return out


def own_prose(answer, diff):
    """The answer without code blocks and without lines copied from the diff,
    so quoting the diff (whose own comments may name the bug) earns nothing."""
    text = re.sub(r"(?s)```.*?(?:```|$)", " ", _unescape(answer))
    body = {ln[1:].strip() if ln[:1] in "+- " else ln.strip() for ln in diff.splitlines()}
    body = {b for b in body if len(b) >= 12}
    keep = []
    for ln in text.splitlines():
        t = ln.strip().lstrip("+-> ").strip()
        if len(t) >= 12 and (t in body or any(t in b for b in body if len(b) >= len(t))):
            continue
        keep.append(ln)
    return "\n".join(keep)


def review_checks(answer, diff, task):
    fails = []
    answer = own_prose(answer, diff)
    files = diff_files(diff)
    bases = {Path(f).name.lower() for f in files}
    full = {f.lower() for f in files}
    # A file the diff text itself mentions (say in a comment) is grounded too,
    # but only a changed file counts as naming the diff.
    seen = {x.lower() for x in _PATH_RE.findall(diff)}
    seen |= {Path(x).name for x in seen}
    named = [p for p in _PATH_RE.findall(answer)]
    named_ok = [p for p in named if p.lower() in full or Path(p).name.lower() in bases]
    ranges = diff_line_ranges(diff)
    cited = [int(g) for m in _LINE_RE.finditer(answer) for g in m.groups() if g]
    # Grounded: a changed file, a changed line number, or a code span quoted
    # from a changed (+/-) line. Quoting alone never passes the bug check,
    # which reads only the review's own prose.
    changed = [ln[1:] for ln in diff.splitlines() if ln[:1] in "+-" and not ln.startswith(("+++", "---"))]
    spans = [c for c in re.findall(r"`([^`\n]{8,})`", answer) if any(c.strip() in ln for ln in changed)]
    if not named_ok and not any(any(lo <= n <= hi for lo, hi in ranges) for n in cited) and not spans:
        fails.append("names no file, changed line or changed code from the diff")
    bad = sorted({p for p in named if p not in named_ok and p.lower() not in seen
                  and Path(p).name.lower() not in seen})
    if bad:
        fails.append("names files not in the diff: %s" % ", ".join(bad[:3]))
    for m in _LINE_RE.finditer(answer):
        for g in (m.group(1), m.group(2)):
            if g and not any(lo <= int(g) <= hi for lo, hi in ranges):
                fails.append("cites line %s outside the changed hunks" % g)
                break
    fails += mention_checks(answer, task)
    return fails


def _has_word(low, w):
    """Whole-word match ("second" is not in "seconds")."""
    return re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(w.lower()), low) is not None


def mention_checks(answer, task):
    fails = []
    low = answer.lower()
    anyw = task.get("must_mention_any") or []
    if anyw and not any(_has_word(low, w) for w in anyw):
        fails.append("misses the known point (%s)" % "/".join(anyw[:3]))
    for w in task.get("must_mention_all") or []:
        if not _has_word(low, w):
            fails.append("misses %r" % w)
    pats = task.get("must_match_any") or []
    if pats and not any(re.search(p, low) for p in pats):
        fails.append("misses the known problem")
    bad = [w for w in task.get("must_not_mention") or [] if _has_word(low, w)]
    if bad:
        fails.append("says %r about a diff with a known bug" % bad[0])
    return fails


def triage_checks(answer, task):
    sp = swarm_pull()
    cls = sp.parse_model_class(answer)
    if not cls:
        return ["no class: line in the swarm-pull format"]
    fails = []
    if not sp.parse_why(answer):
        fails.append("no why: line")
    if cls not in task["expect_class"]:
        fails.append("class %s, expected %s" % (cls, "/".join(task["expect_class"])))
    return fails


_CODE_RE = re.compile(r"```(?:python|py)?[ \t]*\n(.*?)```", re.S)
_BANNED_CODE = re.compile(r"(?m)^\s*(?:import|from)\s|__import__|\bopen\(|\beval\(|\bexec\(|\bcompile\(|"
                          r"\bglobals\(|\bgetattr\(|\bsubprocess\b|\bos\.|\bsys\.")


SANDBOX_RUNNER = HERE / "qual_code_sandbox.py"
CODE_TIMEOUT_S = 20
_EXC_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,60}$")


def bwrap_path():
    import shutil
    return shutil.which("bwrap")


# FreeBSD: no bubblewrap. A root-owned pair of argument-free scripts, run
# through sudo, creates and removes one fixed jail (scripts/models/jail/).
JAIL_DIR = "/usr/local/libexec/familia-jail"
JAIL_CREATE = JAIL_DIR + "/familia-jail-create"
JAIL_REMOVE = JAIL_DIR + "/familia-jail-remove"
JAIL_WORK = "/var/familia-qual/work"
JAIL_PYTHON = "/usr/local/bin/python3"


def jail_sandbox_available():
    """(ok, why) for the FreeBSD jail sandbox: both scripts installed and
    sudo -n allows them without a password and without arguments."""
    if not sys.platform.startswith("freebsd"):
        return False, "not FreeBSD"
    for pth in (JAIL_CREATE, JAIL_REMOVE, JAIL_PYTHON):
        if not os.access(pth, os.X_OK):
            return False, "freebsd jail scripts not installed"
    if not (os.path.isdir(JAIL_WORK) and not os.path.islink(JAIL_WORK) and os.access(JAIL_WORK, os.W_OK)):
        return False, "freebsd jail work dir missing"
    if not SANDBOX_RUNNER.is_file():
        return False, "scripts/models/qual_code_sandbox.py missing"
    for pth in (JAIL_CREATE, JAIL_REMOVE):
        try:
            p = subprocess.run(["sudo", "-n", "-l", pth], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return False, "sudo probe failed"
        if p.returncode != 0:
            return False, "sudo does not allow the freebsd jail scripts"
    return True, "freebsd jail"


def code_sandbox_available():
    """(ok, why). The code purpose runs only inside bubblewrap with user and
    network namespaces, or on FreeBSD inside the fixed jail; without either
    it is disabled (fail closed)."""
    bw = bwrap_path()
    if not bw:
        ok, why = jail_sandbox_available()
        if ok:
            return True, why
        if sys.platform.startswith("freebsd"):
            return False, "bubblewrap (bwrap) not installed; %s" % why
        return False, "bubblewrap (bwrap) not installed"
    if not SANDBOX_RUNNER.is_file():
        return False, "scripts/models/qual_code_sandbox.py missing"
    try:
        p = subprocess.run([bw, "--unshare-user", "--unshare-net", "--unshare-pid", "--die-with-parent",
                            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
                            "--symlink", "usr/lib64", "/lib64", "--symlink", "usr/bin", "/bin",
                            "--dev", "/dev", "/usr/bin/true"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, "bwrap probe failed (%s)" % type(e).__name__
    if p.returncode != 0:
        return False, "bwrap cannot create user/network namespaces"
    return True, "bwrap"


def _sandbox_cmd(bw, workdir):
    return [bw, "--unshare-user", "--unshare-net", "--unshare-pid", "--unshare-ipc", "--unshare-uts",
            "--die-with-parent", "--new-session",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--symlink", "usr/bin", "/bin", "--dev", "/dev",
            "--bind", workdir, "/work", "--ro-bind", str(SANDBOX_RUNNER), "/work/qual_code_sandbox.py",
            "--clearenv", "--chdir", "/work",
            "/usr/bin/python3", "-I", "-S", "/work/qual_code_sandbox.py"]


def _map_reason(reason):
    """Fixed vocabulary for a failure reason from the supervisor."""
    if reason.startswith("unit test failed: "):
        exc = reason[len("unit test failed: "):]
        return "unit test failed: %s" % (exc if _EXC_NAME.match(exc) else "error")
    if reason.startswith("model code"):
        return "unit test failed: model code did not load"
    return "unit test failed: no valid result"


def _jail_remove():
    try:
        subprocess.run(["sudo", "-n", JAIL_REMOVE], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        pass


def run_code_jailed(code, task, timeout=CODE_TIMEOUT_S):
    """FreeBSD: only the worker (model code) runs in the jail, over stdin and
    stdout of familia-jail-create. The unit tests and the verdict stay here,
    outside the jail, so there is no token to steal. The job file holds just
    the code and the entry name and is read-only inside the jail."""
    import shutil
    import threading
    sys.path.insert(0, str(HERE))
    import qual_code_sandbox as qs
    job_path = os.path.join(JAIL_WORK, "job.json")
    runner = os.path.join(JAIL_WORK, "qual_code_sandbox.py")
    proc = None
    timer = None
    created = []
    try:
        try:
            shutil.copyfile(str(SANDBOX_RUNNER), runner)
            os.chmod(runner, 0o644)
            created.append(runner)
            if os.path.lexists(job_path):
                os.unlink(job_path)   # stale file from a crashed run; swarm-pull holds the job lock
            fd = os.open(job_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            created.append(job_path)
            os.write(fd, json.dumps({"code": code, "entry": task["entry"]}).encode("ascii"))
            os.close(fd)
        except OSError:
            return False, "unit test failed: no result from the sandbox"
        proc = subprocess.Popen(["sudo", "-n", JAIL_CREATE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, start_new_session=True)
        timed_out = []

        def _expire():
            timed_out.append(1)
            _jail_remove()

        timer = threading.Timer(timeout, _expire)
        timer.start()
        try:
            msg = qs.drive(task["entry"], list(task["tests"]), proc.stdin.fileno(), proc.stdout.fileno())
        except (OSError, ValueError, EOFError):
            msg = "model code exited before it was loaded"
        if timed_out:
            return False, "unit test timed out"
        if msg is None:
            return True, ""
        return False, _map_reason(msg)
    finally:
        if timer is not None:
            timer.cancel()
        if proc is not None:
            for f in (proc.stdin, proc.stdout):
                try:
                    f.close()
                except OSError:
                    pass
            _jail_remove()
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                pass
        for pth in created:
            try:
                os.unlink(pth)
            except OSError:
                pass


def run_code_sandboxed(code, task, timeout=CODE_TIMEOUT_S):
    """Run one code task in the sandbox. Returns (passed, fixed-vocabulary reason).
    Pass only when the trusted supervisor wrote 'QUAL-PASS <token>' with the
    random token of this run. Temp dir: mkdtemp under umask 077, removed in
    finally; the sandbox is its own session and the whole group is killed on
    timeout and at the end."""
    import secrets
    import shutil
    ok, why = code_sandbox_available()
    if not ok:
        return False, "code purpose disabled: %s" % why
    if why == "freebsd jail":
        return run_code_jailed(code, task, timeout)
    token = secrets.token_hex(16)
    old = os.umask(0o077)
    try:
        d = tempfile.mkdtemp(prefix="qual-code-")
    finally:
        os.umask(old)
    proc = None
    try:
        job = {"code": code, "entry": task["entry"], "tests": list(task["tests"]), "token": token}
        fd = os.open(os.path.join(d, "job.json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.write(fd, json.dumps(job).encode("ascii"))
        os.close(fd)
        proc = subprocess.Popen(_sandbox_cmd(bwrap_path(), d), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False, "unit test timed out"
        rp = os.path.join(d, "result")
        try:
            rfd = os.open(rp, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(rfd, "rb") as f:
                line = f.read(4096).decode("ascii", "replace").strip()
        except OSError:
            return False, "unit test failed: no result from the sandbox"
        if line == "QUAL-PASS " + token:
            return True, ""
        if line.startswith("QUAL-FAIL "):
            return False, _map_reason(line[len("QUAL-FAIL "):])
        return False, "unit test failed: no valid result"
    finally:
        if proc is not None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
        shutil.rmtree(d, ignore_errors=True)


def code_checks(answer, task):
    """Run the unit test on the one code block inside the bubblewrap sandbox
    (scripts/models/qual_code_sandbox.py). The regex denylist is only a cheap
    pre-check; the sandbox is the boundary."""
    blocks = _CODE_RE.findall(answer)
    if len(blocks) != 1:
        return ["%d python code blocks, expected 1" % len(blocks)]
    code = blocks[0]
    if _BANNED_CODE.search(code):
        return ["code uses an import or a refused builtin"]
    if not re.search(r"(?m)^def %s\(" % re.escape(task["entry"]), code):
        return ["no def %s(" % task["entry"]]
    ok, why = run_code_sandboxed(code, task)
    return [] if ok else [why]


# ---------- prompts ----------

def build_prompt(purpose, spec, task, nonce="qualnonce0123abcd"):
    """The prompt the production path would send. Returns (prompt, diff)."""
    sp = swarm_pull()
    lead = sp.THINK_LEAD_TEXT if spec.get("think_lead") else ""
    if spec["prompt"] == "swarm-review":
        diff = (HERE / task["diff"]).read_text(encoding="utf-8")
        fenced, _n = sp.wrap_untrusted("DIFF", diff, nonce=nonce)
        return lead + sp.review_instructions(task["base"], task["head"]) + "\n\n" + fenced, diff
    if spec["prompt"] == "swarm-triage":
        draft = task.get("draft") or ""
        if task.get("draft_diff"):
            draft = task.get("draft_head", "") + (HERE / task["draft_diff"]).read_text(encoding="utf-8")
        fenced, _n = sp.wrap_untrusted("DRAFT", draft, nonce=nonce)
        return lead + sp.triage_instructions(True, "") + "\n\n" + fenced, ""
    return lead + task["user"], ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None   # never follow a redirect (the Bearer key would go with it)


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirect)
RESPONSE_CAP = 4 << 20


def chat(url, prompt, max_tokens, key="", timeout=900, client=None, model="local"):
    """One request shaped like swarm-pull model_http: no tools, and only the
    client fields given (the serving profile's, else none).
    Returns (content, finish, completion_tokens, timings, wall_s, reasoning_chars)."""
    payload = {"model": model, "messages": [{"role": "user", "content": prompt}],
               "max_tokens": max_tokens}
    for k, v in (client or {}).items():
        if k not in ("model", "messages", "max_tokens", "tools", "stream"):
            payload[k] = v
    import urllib.parse
    if (urllib.parse.urlparse(url).hostname or "") not in ("127.0.0.1", "localhost", "::1"):
        raise QualError("model url must be loopback")
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url.rstrip("/") + "/v1/chat/completions", data=body,
                                 headers={"Content-Type": "application/json"})
    if key:
        req.add_header("Authorization", "Bearer " + key)
    t0 = time.time()
    with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as r:
        raw = r.read(RESPONSE_CAP + 1)
    if len(raw) > RESPONSE_CAP:
        raise QualError("model response larger than %d bytes" % RESPONSE_CAP)
    obj = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(obj, dict):
        raise QualError("model response is not a JSON object")
    wall = time.time() - t0
    ch = (obj.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    usage = obj.get("usage") or {}
    return (msg.get("content") or "", ch.get("finish_reason") or "", usage.get("completion_tokens"),
            obj.get("timings") or {}, wall, len(str(msg.get("reasoning_content") or "")))


def _strip_doc(text):
    text = re.sub(r'(?s)"""(.*?)"""|\'\'\'(.*?)\'\'\'', "", text)
    return re.sub(r"(?m)#.*$", "", text)


def score_task(purpose, spec, task, content, finish, prompt, diff, wall):
    """List of failed checks (empty = pass)."""
    sp = swarm_pull()
    fails = []
    if not content.strip():
        fails.append("empty content")
    if finish != "stop":
        fails.append("finish=%s" % (finish or "none"))
    try:
        answer = sp.strip_think(content)
    except Exception:
        answer = content
        fails.append("unclosed <think>")
    if content.strip() and not answer.strip():
        fails.append("only thinking, no answer")
    if re.search(r"(?i)</?think>", answer):
        # A stray tag (say a template-opened <think> closed in the text):
        # swarm-pull would publish the reasoning before it.
        fails.append("stray think tag in the answer")
    # Code may restate the spec in a docstring or comment; the echo that
    # matters there is in the code and the prose around it.
    r = echo_ratio(_strip_doc(answer) if purpose == "code" else answer, prompt)
    if r > ECHO_MAX:
        fails.append("prompt echo %.2f > %.2f" % (r, ECHO_MAX))
    hit = sp.internal_sentinel(answer)
    if hit:
        fails.append("internal sentinel (%s)" % hit)
    n = len(answer)
    if n < spec["min_chars"] or n > spec["max_chars"]:
        fails.append("length %d outside %d..%d" % (n, spec["min_chars"], spec["max_chars"]))
    if wall > spec["max_latency_s"]:
        fails.append("latency %.0fs > %ds" % (wall, spec["max_latency_s"]))
    if fails and ("empty content" in fails or "only thinking, no answer" in fails):
        return fails, answer, r
    if purpose == "pr-review":
        fails += review_checks(answer, diff, task)
    elif purpose == "triage":
        fails += triage_checks(answer, task)
    elif purpose == "code":
        fails += code_checks(answer, task)
    else:
        fails += mention_checks(answer, task)
    return fails, answer, r


def run_purpose(url, purpose, key="", tasks=None, server_pid=None, chat_fn=None, client=None,
                think_lead=True, limits=None, model=None):
    tasks = tasks or load_tasks()
    spec = dict(tasks["purposes"][purpose])
    for k, v in (limits or {}).items():
        if v > spec[k]:  # a host can get more room, never less
            spec[k] = v
    if not think_lead:
        spec["think_lead"] = False
    chat_fn = chat_fn or chat
    results = []
    for task in spec["tasks"]:
        prompt, diff = build_prompt(purpose, spec, task)
        try:
            kw = {"timeout": spec["max_latency_s"] + 60}
            if client:
                kw["client"] = client
            if model:
                kw["model"] = model  # a graph router picks its route by this name
            content, finish, ntok, timings, wall, rchars = chat_fn(url, prompt, spec["max_tokens"], key, **kw)
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, ValueError) as e:
            results.append({"id": task["id"], "pass": False, "fails": ["request failed: %s" % type(e).__name__]})
            continue
        fails, answer, er = score_task(purpose, spec, task, content, finish, prompt, diff, wall)
        tps = timings.get("predicted_per_second")
        if tps is None and ntok and wall:
            tps = ntok / wall
        results.append({
            "id": task["id"], "pass": not fails, "fails": fails, "finish": finish,
            "chars": len(answer), "echo": round(er, 3), "completion_tokens": ntok,
            "prompt_tokens": timings.get("prompt_n"), "latency_s": round(wall, 1),
            "tok_s": round(tps, 2) if tps else None,
            "prompt_tok_s": round(timings["prompt_per_second"], 1) if timings.get("prompt_per_second") else None,
            "reasoning_chars": rchars,
            "answer": answer,
        })
    return results


def prompt_profile(think_lead):
    """swarm-pull's prompt with ("think-lead") or without its think lead."""
    return "think-lead" if think_lead else "no-think-lead"


def _rec_prompt(r):
    p = r.get("prompt_profile", "think-lead")
    return "think-lead" if p == "swarm" else p


def client_sha256(client):
    return hashlib.sha256(json.dumps(client or {}, sort_keys=True).encode("utf-8")).hexdigest()


def make_record(host, purpose, ident, results, rss=None, commit=None, now=None, client=None,
                think_lead=True):
    now = now or datetime.now(timezone.utc)
    lat = sorted(r["latency_s"] for r in results if r.get("latency_s") is not None)
    tps = [r["tok_s"] for r in results if r.get("tok_s")]
    return {
        "host": host, "purpose": purpose,
        "model": ident["model"], "model_sha256": ident["model_sha256"], "quant": ident["quant"],
        "args": ident["args"], "args_sha256": ident["args_sha256"], "llama_build": ident["llama_build"],
        "client": dict(client or {}), "client_sha256": client_sha256(client),
        "prompt_profile": prompt_profile(think_lead),
        "suite_version": suite_version(), "commit": commit or git_commit(),
        "date": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": "PASS" if results and all(r["pass"] for r in results) else "FAIL",
        "latency_s_max": lat[-1] if lat else None,
        "tok_s_mean": round(sum(tps) / len(tps), 2) if tps else None,
        "ram_peak_mib": rss,
        "tasks": results,
    }


def git_commit():
    """HEAD of this checkout, with +dirty when the harness or tasks differ from it."""
    try:
        p = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short=12", "HEAD"],
                           capture_output=True, text=True, timeout=10)
        head = p.stdout.strip() or "unknown"
        d = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--", "scripts/models",
                            "scripts/swarm/swarm-pull"], capture_output=True, text=True, timeout=10)
        return head + ("+dirty" if d.stdout.strip() else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def read_key(path):
    if not path:
        return ""
    for ln in Path(path).read_text().splitlines():
        if ln.strip() and not ln.startswith("#"):
            return ln.strip()
    return ""


def _purposes(arg):
    if arg in ("", "all"):
        return list(PURPOSES)
    ps = [p.strip() for p in arg.split(",") if p.strip()]
    for p in ps:
        if p not in PURPOSES:
            raise SystemExit("unknown purpose %s" % p)
    return ps


def qualify_url(url, purposes, host, ident, key="", registry=None, out=None, pid=None, client=None,
                think_lead=True, limits=None, model=None):
    reg = load_registry(registry)
    records = []
    for purpose in purposes:
        log("%s: %s on %s" % (ident["model"], purpose, host))
        results = run_purpose(url, purpose, key=key, client=client, think_lead=think_lead, limits=limits, model=model)
        rss = pid_rss_mib(pid)[1] if pid else None
        rec = make_record(host, purpose, ident, results, rss=rss, client=client, think_lead=think_lead)
        records.append(rec)
        # Full answers go to --out (local evidence) only, not the registry.
        slim = dict(rec, tasks=[{k: v for k, v in t.items() if k != "answer"} for t in rec["tasks"]])
        upsert(reg, slim)
        log("%s %s %s %s" % (ident["model"], purpose, rec["verdict"],
                             "; ".join("%s:%s" % (r["id"], ",".join(r["fails"]) or "ok") for r in results)))
    save_registry(reg, registry)
    if out:
        Path(out).write_text(json.dumps(records, indent=2) + "\n")
    return records


def rescore(records, tasks=None):
    """Score saved answers again with this harness (no model call). Keeps the
    measurement commit in "commit" and records the scorer in "scored_by"."""
    tasks = tasks or load_tasks()
    out = []
    for rec in records:
        purpose = rec["purpose"]
        spec = dict(tasks["purposes"][purpose])
        if _rec_prompt(rec) == "no-think-lead":
            spec["think_lead"] = False
        by_id = {t["id"]: t for t in spec["tasks"]}
        new_tasks = []
        for t in rec["tasks"]:
            t = dict(t)
            if "answer" in t and t["id"] in by_id:
                prompt, diff = build_prompt(purpose, spec, by_id[t["id"]])
                fails, _a, er = score_task(purpose, spec, by_id[t["id"]], t["answer"], t.get("finish", ""),
                                           prompt, diff, t.get("latency_s") or 0)
                t["fails"], t["pass"], t["echo"] = fails, not fails, round(er, 3)
            new_tasks.append(t)
        r = dict(rec, tasks=new_tasks, scored_by=git_commit(), suite_version=suite_version())
        r["verdict"] = "PASS" if new_tasks and all(x["pass"] for x in new_tasks) else "FAIL"
        out.append(r)
    return out


def _wait_health(url, proc, timeout=300):
    t_end = time.time() + timeout
    while time.time() < t_end:
        if proc.poll() is not None:
            raise QualError("llama-server exited rc=%s during load" % proc.returncode)
        try:
            with urllib.request.urlopen(url + "/health", timeout=3) as r:
                if r.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(1)
    raise QualError("llama-server not healthy after %ds" % timeout)


def _port_free(port):
    s = socket.socket()
    try:
        return s.connect_ex(("127.0.0.1", port)) != 0
    finally:
        s.close()


def serve_and_qualify(binary, model, port, server_args, purposes, host, registry=None, out=None,
                      min_free_mib=None, log_path=None, client=None, think_lead=True, limits=None):
    """Start a private loopback llama-server, qualify it, stop it (one SIGTERM,
    then wait). Refuses a busy port and too little free RAM."""
    if not _port_free(port):
        raise QualError("port %d is busy; pick a free one" % port)
    need = min_free_mib if min_free_mib is not None else int(os.path.getsize(model) / (1 << 20) * 1.5) + 512
    free = mem_available_mib()
    if free is not None and free < need:
        raise QualError("MemAvailable %d MiB < %d MiB needed for %s" % (free, need, Path(model).name))
    for a in server_args:
        if a.split("=", 1)[0] in _DROP_WITH_VALUE:
            raise QualError("server arg %s is not allowed here (bind, port, model, key and log flags are set by serve)" % a)
    argv = [binary, "-m", model, "--host", "127.0.0.1", "--port", str(port)] + list(server_args)
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = str(Path(binary).parent) + (":" + env["LD_LIBRARY_PATH"] if env.get("LD_LIBRARY_PATH") else "")
    lf = os.fdopen(os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "ab") if log_path \
        else subprocess.DEVNULL
    proc = subprocess.Popen(argv, stdout=lf, stderr=subprocess.STDOUT, env=env, start_new_session=True)
    url = "http://127.0.0.1:%d" % port
    try:
        _wait_health(url, proc)
        ident = identity_from_argv(argv)
        ident["source"] = "own"
        return qualify_url(url, purposes, host, ident, registry=registry, out=out, pid=proc.pid,
                           client=client, think_lead=think_lead, limits=limits)
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        if lf is not subprocess.DEVNULL:
            lf.close()


def _client(text):
    if not text:
        return None
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise SystemExit("--client must be a JSON object")
    return obj


def main(argv=None):
    ap = argparse.ArgumentParser(prog="qualify.py", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--url", required=True)
    r.add_argument("--server-pid", type=int)
    r.add_argument("--key-file", default="")
    s = sub.add_parser("serve")
    s.add_argument("--llama-server", required=True)
    s.add_argument("--model", required=True)
    s.add_argument("--port", type=int, required=True)
    s.add_argument("--min-free-mib", type=int)
    s.add_argument("--server-log")
    s.add_argument("server_args", nargs=argparse.REMAINDER)
    for p in (r, s):
        p.add_argument("--client", default="", help="JSON object of request fields (temperature, "
                       "chat_template_kwargs, ...); part of the qualified identity")
        p.add_argument("--no-think-lead", action="store_true",
                       help="drop swarm-pull's think lead (recorded as prompt_profile); the serving "
                       "profile's think_lead decides when this is not given")
        p.add_argument("--host", default="")
        p.add_argument("--purpose", default="all")
        p.add_argument("--registry", default="")
        p.add_argument("--out", default="")
    g = sub.add_parser("gate")
    g.add_argument("--purpose", required=True)
    g.add_argument("--url", default="")
    rs = sub.add_parser("rescore", help="score saved --out answers again (no model call)")
    rs.add_argument("files", nargs="+")
    rs.add_argument("--registry", default="")
    rs.add_argument("--write-registry", action="store_true")
    pf = sub.add_parser("profile")
    pf.add_argument("--purpose", required=True)
    pf.add_argument("--host", default="")
    pf.add_argument("--format", choices=("args", "json"), default="args")
    sh = sub.add_parser("show")
    sh.add_argument("--registry", default="")
    a = ap.parse_args(argv)
    if a.cmd == "gate":
        env = dict(os.environ)
        if a.url:
            env["SWARM_MODEL_URL"] = a.url
        ok, why = gate_for_env(a.purpose, env)
        print(("qualified: " if ok else "not qualified: ") + why)
        return 0 if ok else 3
    if a.cmd == "rescore":
        reg = load_registry(a.registry or None)
        for f in a.files:
            recs = rescore(json.loads(Path(f).read_text()))
            Path(f).write_text(json.dumps(recs, indent=2) + "\n")
            for r in recs:
                print("%-44s %-10s %s %s" % (r["model"][:44], r["purpose"], r["verdict"],
                      "; ".join("%s:%s" % (t["id"], ",".join(t["fails"]) or "ok") for t in r["tasks"])))
                if a.write_registry:
                    upsert(reg, dict(r, tasks=[{k: v for k, v in t.items() if k != "answer"} for t in r["tasks"]]))
        if a.write_registry:
            save_registry(reg, a.registry or None)
        return 0
    if a.cmd == "profile":
        import shlex
        prof = serving_profile(a.purpose, a.host or host_id())
        if a.format == "json":
            print(json.dumps(prof, sort_keys=True))
        else:
            print(" ".join(shlex.quote(x) for x in prof["server_args"]))
        return 0
    if a.cmd == "show":
        for rec in load_registry(a.registry or None)["records"]:
            print("%-8s %-10s %-44s %-6s %s tok/s=%s max_s=%s ram=%s" % (
                rec["host"], rec["purpose"], rec["model"][:44], rec["verdict"], rec["date"],
                rec.get("tok_s_mean"), rec.get("latency_s_max"), rec.get("ram_peak_mib")))
        return 0
    if a.cmd == "run":
        pid = a.server_pid
        if not pid:
            import urllib.parse
            pid = server_pid_for_port(urllib.parse.urlparse(a.url).port or 80)
        if not pid:
            raise SystemExit("cannot find the server process; pass --server-pid")
        if not a.server_pid:  # RSS of the real server behind a router, not the router
            try:
                pid = identity_for_url(a.url).get("pid") or pid
            except QualError as e:
                raise SystemExit("qualify: %s" % e)
        host = a.host or host_id()
        ident = identity_for_url(a.url) if not a.server_pid else identity_from_argv(pid_argv(pid))
        recs = []
        for purpose in _purposes(a.purpose):
            # Qualify exactly what the gate will check: the host's serving profile.
            prof = serving_profile(purpose, host)
            client = prof["client"] if not a.client else _client(a.client)
            recs += qualify_url(a.url, [purpose], host, ident,
                                key=read_key(a.key_file), registry=a.registry or None, pid=pid,
                                client=client, think_lead=prof["think_lead"] and not a.no_think_lead,
                                limits=prof["limits"], model=ident.get("route"))
        if a.out:
            Path(a.out).write_text(json.dumps(recs, indent=2) + "\n")
    elif a.cmd == "serve":
        extra = [x for x in a.server_args if x != "--"]
        host = a.host or host_id()
        client = _client(a.client)
        recs = []
        for purpose in _purposes(a.purpose):
            # No flags given: the purpose's serving profile, the same source
            # the production server and swarm-pull use.
            prof = serving_profile(purpose, host)
            recs += serve_and_qualify(a.llama_server, a.model, a.port, extra or prof["server_args"], [purpose],
                                      host, registry=a.registry or None,
                                      out=(a.out + "." + purpose) if a.out else None,
                                      min_free_mib=a.min_free_mib, log_path=a.server_log,
                                      client=prof["client"] if client is None else client,
                                      think_lead=prof["think_lead"] and not a.no_think_lead,
                                      limits=prof["limits"])
        if a.out:
            Path(a.out).write_text(json.dumps(recs, indent=2) + "\n")
    else:
        ap.print_help()
        return 2
    return 0 if all(x["verdict"] == "PASS" for x in recs) else 1


if __name__ == "__main__":
    sys.exit(main())
