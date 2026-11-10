"""familia MCP server (scripts/mcp/familia_mcp_server.py, docs/familia-mcp.md): drive it over
stdio pipes the way an MCP client does. Offline; tmp graph, model DB and admission ledger."""
import json, os, subprocess, sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "scripts", "mcp", "familia_mcp_server.py")

GRAPH = """\
version: 2
hosts:
  alpha:
    kind: laptop
    os: linux
    threads: 4
    ram_mib: 8000
    addr: 192.0.2.10
    user: someone
    port: 22
    local_names: [alpha-box]
  beta:
    kind: phone
    os: android
models:
  tiny-q4:
    gguf: tiny.gguf
    role: general
nodes:
  alpha-general:
    model: tiny-q4
    role: general
    host: alpha
    port: 18200
    status: active
    api_key: NOT-A-REAL-SECRET
  beta-planned:
    model: tiny-q4
    role: general
    host: beta
    status: planned
options:
  tiny-opt:
    model: tiny-q4
aliases:
  general:
    node: alpha-general
"""


def entry(eid, repo, file, roles):
    return {"id": eid, "repo": repo, "file": file, "quant": "Q4_K_M", "arch": "llama", "bytes": 123,
            "roles": roles, "ctx": 4096, "license": "apache-2.0", "gguf": {"big": "x" * 50}}


@pytest.fixture
def env(tmp_path):
    (tmp_path / "graph.yaml").write_text(GRAPH, encoding="utf-8")
    db = tmp_path / "models"; db.mkdir()
    for e in (entry("org--Tiny--tiny-Q4_K_M", "org/Tiny", "tiny-Q4_K_M.gguf", ["general"]),
              entry("org--Coder--coder-Q4_K_M", "org/Coder", "coder-Q4_K_M.gguf", ["coder"])):
        (db / (e["id"] + ".json")).write_text(json.dumps(e), encoding="utf-8")
    (db / "broken.json").write_text("{not json", encoding="utf-8")
    ledger = tmp_path / "admission.json"
    ledger.write_text(json.dumps({str(os.getpid()): {"mib": 512, "tag": "t1"}, "999999999": {"mib": 1}}),
                      encoding="utf-8")
    e = dict(os.environ, FAMILIA_GRAPH=str(tmp_path / "graph.yaml"), FAMILIA_MODEL_DB_DIR=str(db),
             FAMILIA_HOST="alpha", FAMILIA_ADMISSION=str(ledger), PYTHONIOENCODING="utf-8")
    return e, ledger


def session(env, *msgs):
    """Send newline-delimited JSON-RPC over stdin; return parsed stdout lines keyed by id."""
    lines = [m if isinstance(m, str) else json.dumps(m) for m in msgs]
    r = subprocess.run([sys.executable, SERVER], input="\n".join(lines) + "\n", capture_output=True,
                       text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    out = [json.loads(l) for l in r.stdout.splitlines() if l.strip()]
    for o in out:
        assert o["jsonrpc"] == "2.0"
    return out, r.stderr


INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def call(i, name, args=None):
    return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": name, "arguments": args or {}}}


def payload(resp):
    res = resp["result"]
    assert res["isError"] is False, res
    data = json.loads(res["content"][0]["text"])
    assert data == res["structuredContent"]
    return data


def test_handshake_and_tools_list(env):
    out, _ = session(env[0], INIT, INITIALIZED, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                     {"jsonrpc": "2.0", "id": 3, "method": "ping"})
    assert [o["id"] for o in out] == [1, 2, 3]          # the notification gets no reply
    init = out[0]["result"]
    assert init["protocolVersion"] == "2025-06-18"
    assert init["serverInfo"]["name"] == "familia" and "tools" in init["capabilities"]
    tools = {t["name"]: t for t in out[1]["result"]["tools"]}
    assert set(tools) == {"familia_list_models", "familia_graph_lookup", "familia_host_status"}
    for t in tools.values():
        assert t["inputSchema"]["type"] == "object" and t["description"]
    assert out[2]["result"] == {}


def test_unknown_protocol_version_gets_latest(env):
    m = dict(INIT, params={"protocolVersion": "1999-01-01"})
    out, _ = session(env[0], m)
    assert out[0]["result"]["protocolVersion"] == "2025-06-18"


def test_list_models_filters_and_skips_broken(env):
    out, err = session(env[0], INIT, call(2, "familia_list_models"), call(3, "familia_list_models", {"role": "coder"}),
                       call(4, "familia_list_models", {"query": "TINY", "limit": 1}))
    all_, coder, tiny = (payload(o) for o in out[1:])
    assert all_["total"] == 2 and {m["id"] for m in all_["models"]} == {"org--Tiny--tiny-Q4_K_M", "org--Coder--coder-Q4_K_M"}
    assert "gguf" not in all_["models"][0]              # summary fields only
    assert [m["id"] for m in coder["models"]] == ["org--Coder--coder-Q4_K_M"]
    assert tiny["returned"] == 1 and tiny["models"][0]["repo"] == "org/Tiny"
    assert "broken.json" in err


def test_graph_lookup_lists_and_scrubs(env):
    out, _ = session(env[0], INIT, call(2, "familia_graph_lookup", {"section": "nodes"}),
                     call(3, "familia_graph_lookup", {"section": "nodes", "name": "alpha-general"}),
                     call(4, "familia_graph_lookup", {"section": "aliases", "name": "general"}))
    listing, node, alias = (payload(o) for o in out[1:])
    assert listing["count"] == 2
    assert {"name": "beta-planned", "status": "planned", "host": "beta", "role": "general", "model": "tiny-q4"} in listing["entries"]
    assert node["entry"]["port"] == 18200 and "api_key" not in node["entry"]
    assert alias["entry"] == {"node": "alpha-general"}


def test_host_status_hides_connection_details(env):
    e, _ = env
    out, _ = session(e, INIT, call(2, "familia_host_status"), call(3, "familia_host_status", {"host": "alpha"}),
                     call(4, "familia_host_status", {"host": "beta"}))
    listing, alpha, beta = (payload(o) for o in out[1:])
    assert listing["local_host"] == "alpha"
    assert {h["host"]: h["active_nodes"] for h in listing["hosts"]} == {"alpha": 1, "beta": 0}
    text = json.dumps([listing, alpha, beta])
    for private in ("192.0.2.10", "someone", "alpha-box", "NOT-A-REAL-SECRET"):
        assert private not in text
    assert alpha["local"] is True and alpha["active_nodes"] == ["alpha-general"]
    assert alpha["admission"] == {"available": True, "reservations": 1, "reserved_mib": 512, "tags": ["t1"]}
    if os.path.exists("/proc/meminfo"):
        assert alpha["memory"]["mem_total_mib"] > 0
    assert beta["local"] is False and "memory" not in beta and beta["active_nodes"] == []


def test_host_status_never_writes_the_ledger(env):
    e, ledger = env
    before = ledger.read_bytes(); mtime = ledger.stat().st_mtime_ns
    session(e, INIT, call(2, "familia_host_status", {"host": "alpha"}))
    assert ledger.read_bytes() == before and ledger.stat().st_mtime_ns == mtime
    assert not os.path.exists(str(ledger) + ".lock")


def test_tool_errors_are_results_not_protocol_errors(env):
    out, _ = session(env[0], INIT, call(2, "familia_graph_lookup", {"section": "hosts"}),
                     call(3, "familia_graph_lookup", {"section": "nodes", "name": "nope"}),
                     call(4, "familia_list_models", {"limit": 0}),
                     call(5, "familia_list_models", {"bogus": 1}),
                     call(6, "familia_host_status", {"host": "gamma"}))
    for o in out[1:]:
        assert o["result"]["isError"] is True and o["result"]["content"][0]["text"], o


def test_protocol_errors(env):
    out, _ = session(env[0], "{not json", INIT,
                     {"jsonrpc": "2.0", "id": 2, "method": "resources/read"},
                     call(3, "familia_shell", {"cmd": "id"}),
                     {"jsonrpc": "1.0", "id": 4, "method": "ping"},
                     {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": [1]})
    by_id = {o["id"]: o for o in out}
    assert by_id[None]["error"]["code"] == -32700
    assert by_id[2]["error"]["code"] == -32601
    assert by_id[3]["error"]["code"] == -32602
    assert by_id[4]["error"]["code"] == -32600
    assert by_id[5]["error"]["code"] == -32602
    assert by_id[1]["result"]["serverInfo"]["name"] == "familia"   # the bad line did not kill the server


def test_real_repo_graph_and_db_load():
    """The tracked graph.yaml and registry/models work through the server (read-only)."""
    e = {k: v for k, v in os.environ.items() if k not in ("FAMILIA_GRAPH", "FAMILIA_MODEL_DB_DIR")}
    out, _ = session(e, INIT, call(2, "familia_graph_lookup", {"section": "nodes"}),
                     call(3, "familia_list_models", {"limit": 1}), call(4, "familia_host_status"))
    nodes, models, hosts = (payload(o) for o in out[1:])
    assert nodes["count"] > 0 and models["total"] > 0 and hosts["count"] > 0
    for h in hosts["hosts"]:
        assert "addr" not in h and "user" not in h


def test_stdout_is_ascii_and_only_protocol(env):
    r = subprocess.run([sys.executable, SERVER], input=(json.dumps(INIT) + "\n").encode(), capture_output=True, env=env[0],
                       timeout=60)
    assert r.returncode == 0
    r.stdout.decode("ascii")
    assert all(json.loads(l)["jsonrpc"] == "2.0" for l in r.stdout.splitlines() if l.strip())


def test_cli_list_and_bad_args():
    r = subprocess.run([sys.executable, SERVER, "--list"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.split() == ["familia_list_models", "familia_graph_lookup", "familia_host_status"]
    r = subprocess.run([sys.executable, SERVER, "--bogus"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2


def test_example_config_points_at_the_server():
    with open(os.path.join(ROOT, "config", "mcp-servers.familia.example.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    srv = cfg["mcpServers"]["familia"]
    assert srv["args"] == ["@FAMILIA_ROOT@/scripts/mcp/familia_mcp_server.py"]
