"""Common path: a host profile with limits, and the gate identity behind a graph router."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "models"))
import qualify as q  # noqa: E402


def test_host_profile_limits_and_router_identity(tmp_path, monkeypatch):
    prof = tmp_path / "serving.json"
    base = {"server_args": ["-c", "8192"], "client": {}, "think_lead": False}
    prof.write_text(json.dumps({"version": 1, "profiles": {"code": base}, "hosts": {
        "slow": {"code": {"server_args": ["-c", "65536"], "client": {"x": 1},
                          "limits": {"max_latency_s": 900, "max_tokens": 2048}}}}}))
    got = q.serving_profile("code", "slow", str(prof))
    assert got["server_args"] == ["-c", "65536"] and got["limits"]["max_latency_s"] == 900
    assert q.serving_profile("code", "other", str(prof))["limits"] == {}
    # a host can get more room for the code task, never less
    seen = {}
    def fake_chat(url, prompt, max_tokens, key, timeout=0, client=None):
        seen["max_tokens"], seen["timeout"] = max_tokens, timeout
        return "", "length", 0, {}, 1.0, 0
    q.run_purpose("http://127.0.0.1:1", "code", chat_fn=fake_chat, limits={"max_latency_s": 900, "max_tokens": 1})
    assert seen["timeout"] == 960 and seen["max_tokens"] >= 1024
    # the router resolves to the node behind its route
    routes = tmp_path / "routes.json"
    routes.write_text(json.dumps({"nodes": {"coder--node": {"url": "http://127.0.0.1:18200"}},
                                  "routes": {"coder": "coder--node"}}))
    argv = {111: ["python3", "scripts/graph_router.py", str(routes), "--port", "18080"],
            222: ["llama-server", "-m", str(tmp_path / "m.gguf"), "-c", "65536"]}
    (tmp_path / "m.gguf").write_bytes(b"gguf")
    monkeypatch.setattr(q, "server_pid_for_port", lambda port: 111 if port == 18080 else 222)
    monkeypatch.setattr(q, "pid_argv", lambda pid: argv[pid])
    monkeypatch.setattr(q, "llama_env_overrides", lambda pid: [])
    ident = q.identity_for_url("http://127.0.0.1:18080", env={})
    assert ident["route"] == "coder"
    assert ident["args"] == ["-c", "65536"] and ident["pid"] == 222 and ident["via_router"].endswith(":18080")


def test_serve_passes_host_limits(tmp_path, monkeypatch):
    prof = tmp_path / "serving.json"
    prof.write_text(json.dumps({"version": 1, "profiles": {"code": {"server_args": ["-c", "8192"]}}, "hosts": {
        "h": {"code": {"server_args": ["-c", "8192"], "limits": {"max_tokens": 4096}}}}}))
    monkeypatch.setattr(q, "serving_path", lambda env=None: prof)
    seen = {}
    def fake(binary, model, port, args, purposes, host, **kw):
        seen.update(kw)
        return [{"verdict": "PASS"}]
    monkeypatch.setattr(q, "serve_and_qualify", fake)
    assert q.main(["serve", "--llama-server", "x", "--model", "m", "--port", "1", "--purpose", "code",
                   "--host", "h", "--client", "{}"]) == 0
    assert seen["limits"] == {"max_tokens": 4096}
