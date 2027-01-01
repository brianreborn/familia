"""End-to-end: start familia from this checkout and get a real model answer.

Opt-in only (skipped unless FAMILIA_E2E=1), so normal CI stays green.

    FAMILIA_E2E=1 \
    FAMILIA_E2E_MODEL=/path/to/SmolLM2-135M-Instruct-Q4_0.gguf \
    FAMILIA_E2E_LLAMA_SERVER=/path/to/llama-server \
    python3 -m pytest -q tests/test_e2e_model_answers.py

What it does, with no mocks:
  1. Writes a one-node graph (one llama-server node plus the local gateway) in tmp_path, with
     loopback ports picked free at runtime. The model's db entry is looked up in
     registry/models by the GGUF's sha256, the same check the product's validator makes.
  2. Starts familia the way a user does: `python3 scripts/start_graph.py --graph G --host e2e
     --yes` as its own process group. That runs the license gate, validate_graph, serve.sh
     (auth guard, api-key file) and the gateway.
  3. Waits for the gateway's /health, then sends one chat completion through the gateway
     with the instance key the product wrote, and asserts a non-empty answer that did not
     stop on the token limit.
  4. Tears everything down by process group and checks that no port is left listening.

Optional: FAMILIA_E2E_TIMEOUT (seconds, default 180), FAMILIA_E2E_THREADS (default 2),
FAMILIA_E2E_STRICT_PONG=1 to also require the word PONG (tiny models may not obey).
Config, cache and keys go to tmp_path via XDG_* so the user's real instances are untouched.
"""

import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    os.environ.get("FAMILIA_E2E") != "1",
    reason="end-to-end model test is opt-in: set FAMILIA_E2E=1, FAMILIA_E2E_MODEL, FAMILIA_E2E_LLAMA_SERVER",
)


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _listening(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _db_entry_for(sha):
    for p in sorted((ROOT / "registry" / "models").glob("*.json")):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("sha256") == sha:
            return p.stem, data
    return None, None


def _write_graph(path, model, server, node_port, gw_port, threads):
    import yaml

    sha = _sha256(model)
    db, data = _db_entry_for(sha)
    if not db:
        pytest.fail(f"no registry/models entry has sha256 {sha} for {model}; pick a registered GGUF")
    arch = (data.get("arch") or data.get("gguf", {}).get("arch") if isinstance(data.get("gguf"), dict) else None) or "llama"
    trained = int(data.get("ctx") or data.get("trained_ctx") or data.get("native_ctx") or 8192)
    graph = {
        "version": 2,
        "hosts": {"e2e": {"kind": "laptop", "measured": True, "os": "linux", "cpu": "x86_64",
                           "threads": threads, "ram_mib": 24442, "reserve_ram_mib": 4096, "gpus": []}},
        "transports": {},
        "meshes": {},
        "runtimes": {"e2e-llama": {"kind": "llama-server", "build": "local e2e",
                                    "commit": "0" * 40, "bin": str(server), "hosts": ["e2e"],
                                    "supported_archs": [arch], "backends": ["cpu"], "spec_types": []}},
        "models": {"m": {"gguf": str(model), "sha256": sha, "arch": arch,
                         "trained_ctx": trained, "role": "chat", "db": db}},
        "nodes": {"chat": {"status": "active", "model": "m", "role": "chat", "host": "e2e",
                           "runtime": "e2e-llama", "ctx": 262144,
                           "override_reasons": {"ctx": "e2e test: card benchmark context"},
                           "parallel": 2, "kv_type": "q4_0", "flash_attn": True,
                           "offload": {"backend": "cpu", "ngl": 0, "split": "none", "main_gpu": 0},
                           "threads": threads, "cache_ram_mib": 4096, "load_mode": "mmap",
                           "bind": "127.0.0.1", "port": node_port}},
        "gateways": {"roomz": {"kind": "green-roomz", "host": "e2e", "port": gw_port}},
        "aliases": {"chat": {"node": "chat", "gateway": "roomz"}},
        "agents": {"e2e": {"kind": "hermes-agent", "host": "e2e", "min_ctx": 131072,
                           "context_length": 131072, "aliases": {"main": "chat", "auxiliary": "chat"}}},
    }
    path.write_text(yaml.safe_dump(graph, sort_keys=False), encoding="utf-8")
    return graph


def _instance_key(config_home, port):
    f = Path(config_home) / "familia" / "instances" / str(port) / "api-keys"
    if not f.is_file():
        return None
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            return line
    return None


def _kill_group(proc, timeout=20):
    if proc.poll() is not None:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=timeout)
            return
        except subprocess.TimeoutExpired:
            continue


def test_familia_main_returns_a_real_model_answer(tmp_path):
    model = Path(os.environ.get("FAMILIA_E2E_MODEL", ""))
    server = Path(os.environ.get("FAMILIA_E2E_LLAMA_SERVER", ""))
    if not model.is_file():
        pytest.fail(f"FAMILIA_E2E_MODEL is not a file: {model}")
    if not (server.is_file() and os.access(server, os.X_OK)):
        pytest.fail(f"FAMILIA_E2E_LLAMA_SERVER is not an executable file: {server}")
    timeout = float(os.environ.get("FAMILIA_E2E_TIMEOUT", "180"))
    threads = int(os.environ.get("FAMILIA_E2E_THREADS", "2"))

    os.umask(0o077)
    node_port, gw_port = _free_port(), _free_port()
    while gw_port == node_port:
        gw_port = _free_port()
    graph_file = tmp_path / "graph.yaml"
    _write_graph(graph_file, model, server, node_port, gw_port, threads)

    env = dict(os.environ)
    for k in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
        d = tmp_path / k.lower()
        d.mkdir(mode=0o700)
        env[k] = str(d)
    env["TMPDIR"] = str(tmp_path)
    env["FAMILIA_START_TIMEOUT"] = str(int(timeout))
    env.pop("FAMILIA_HOST", None)
    env.pop("FAMILIA_GRAPH_TYPE", None)
    log_path = tmp_path / "familia.log"
    t0 = time.monotonic()
    with open(log_path, "wb") as log:
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts" / "start_graph.py"),
             "--graph", str(graph_file), "--host", "e2e", "--yes"],
            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, start_new_session=True,
        )
    try:
        deadline = t0 + timeout
        healthy = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{gw_port}/health", timeout=2) as r:
                    if 200 <= r.status < 300:
                        healthy = True
                        break
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(0.5)
        startup_s = time.monotonic() - t0
        log_text = log_path.read_text(encoding="utf-8", errors="replace")
        assert healthy, (
            f"familia gateway not healthy after {startup_s:.0f}s (exit={proc.poll()}); log:\n{log_text[-4000:]}"
        )

        headers = {"Content-Type": "application/json"}
        key = _instance_key(env["XDG_CONFIG_HOME"], gw_port)
        if key:
            headers["Authorization"] = "Bearer " + key
        body = json.dumps({
            "model": "chat",
            "messages": [{"role": "system", "content": "Answer with exactly one word."},
                         {"role": "user", "content": "Reply with the word PONG"}],
            "max_tokens": 256,
            "temperature": 0,
        }).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{gw_port}/v1/chat/completions",
                                     data=body, headers=headers, method="POST")
        t1 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                status, raw = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        answer_s = time.monotonic() - t1
        assert status == 200, f"gateway answered HTTP {status}: {raw[:1000]!r}"
        reply = json.loads(raw)
        choice = reply["choices"][0]
        text = (choice.get("message") or {}).get("content") or ""
        print(f"e2e: startup {startup_s:.1f}s, answer {answer_s:.1f}s, finish_reason="
              f"{choice.get('finish_reason')}, model={reply.get('model')}, reply={text!r}")
        assert text.strip(), f"empty completion: {reply!r}"
        assert choice.get("finish_reason") != "length", f"completion truncated at max_tokens: {text!r}"
        if os.environ.get("FAMILIA_E2E_STRICT_PONG") == "1":
            assert "pong" in text.lower(), f"reply lacks PONG: {text!r}"
    finally:
        _kill_group(proc)
        # serve.sh and the gateway run in their own sessions under start_graph; it stops them on
        # SIGTERM. Check no port is left behind.
        end = time.monotonic() + 20
        while time.monotonic() < end and (_listening(node_port) or _listening(gw_port)):
            time.sleep(0.5)
        leftovers = [p for p in (node_port, gw_port) if _listening(p)]
        print("e2e: familia log tail:\n" + log_path.read_text(encoding="utf-8", errors="replace")[-3000:])
        assert not leftovers, f"ports still listening after teardown: {leftovers}"
