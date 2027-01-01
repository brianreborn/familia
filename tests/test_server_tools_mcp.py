"""Server Tools -> Hermes MCP bridge (scripts/server_tools_mcp.py) and its render wiring.

The bridge is run as a real stdio subprocess against a fake loopback /tools server that
requires a Bearer key. Render tests cover opt-in, loopback/route gating, port-aware keys and
the gateway idle-exit carry-over. No model, no network beyond loopback, no real key."""
import copy, http.server, json, os, subprocess, sys, threading
import pytest, yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import hermes_harness as hh
from graph_types import validate_types

BRIDGE = os.path.join(ROOT, "scripts", "server_tools_mcp.py")
GRAPH = yaml.safe_load(open(os.path.join(ROOT, "graph.yaml")))
KEY = "test-key-for-fake-tools-server"


def _defn(name, desc):
    return {"tool": name, "display_name": name, "type": "server", "permissions": {"write": name == "write_file"},
            "definition": {"type": "function", "function": {
                "name": name, "description": desc,
                "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}}


class Fake(http.server.BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def _auth(self):
        if self.headers.get("Authorization") != "Bearer " + KEY:
            self._send(401, {"error": {"message": "bad key"}}); return False
        return True

    def do_GET(self):
        if self.path != "/tools" or not self._auth():
            return
        self._send(200, [_defn("read_file", "Read a file"), _defn("write_file", "Write a file"),
                         _defn("exec_shell_command", "Run a command"),
                         dict(_defn("remote_mcp_tool", "from an mcp"), type="mcp")])

    def do_POST(self):
        if self.path != "/tools" or not self._auth():
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.calls.append(body)
        if body["tool"] == "read_file":
            self._send(200, {"plain_text_response": "contents of " + body["params"].get("path", "?")})
        else:
            self._send(200, {"error": "boom"})


@pytest.fixture()
def server():
    Fake.calls = []
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown(); s.server_close()


def keyfile(tmp_path, key=KEY):
    p = tmp_path / "api-keys"
    p.write_text("# header, with a comma\n" + key + "\n")
    return str(p)


class Session:
    def __init__(self, args):
        self.p = subprocess.Popen([sys.executable, BRIDGE] + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True)
        self.n = 0

    def rpc(self, method, params=None):
        self.n += 1
        self.p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params or {}}) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def close(self):
        self.p.stdin.close(); self.p.wait(timeout=10)
        return self.p.stdout.read(), self.p.stderr.read()


def test_bridge_lists_and_calls_through_mcp(server, tmp_path):
    s = Session(["--port", str(server), "--allow", "read_file,exec_shell_command", "--key-file", keyfile(tmp_path)])
    init = s.rpc("initialize", {"protocolVersion": "2025-03-26"})
    assert init["result"]["protocolVersion"] == "2025-03-26" and "tools" in init["result"]["capabilities"]
    s.p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
    tools = s.rpc("tools/list")["result"]["tools"]
    # allow list filters; the mcp-typed entry is never forwarded
    assert [t["name"] for t in tools] == ["read_file", "exec_shell_command"]
    assert tools[0]["inputSchema"]["properties"]["path"]["type"] == "string" and tools[0]["description"] == "Read a file"
    r = s.rpc("tools/call", {"name": "read_file", "arguments": {"path": "/x", "resp_type": "base64", "cwd": "/"}})["result"]
    assert r == {"content": [{"type": "text", "text": "contents of /x"}], "isError": False}
    assert Fake.calls[-1] == {"tool": "read_file", "params": {"path": "/x"}}   # runtime-only params dropped
    assert s.rpc("tools/call", {"name": "exec_shell_command", "arguments": {}})["result"]["isError"] is True
    nope = s.rpc("tools/call", {"name": "write_file", "arguments": {"path": "/x"}})["result"]
    assert nope["isError"] is True and all(c["tool"] != "write_file" for c in Fake.calls)   # not in --allow
    assert s.rpc("ping")["result"] == {}
    assert s.rpc("bogus/method")["error"]["code"] == -32601
    out, err = s.close()
    assert KEY not in out and KEY not in err


def test_bridge_allow_all_and_default_none(server, tmp_path):
    kf = keyfile(tmp_path)
    s = Session(["--port", str(server), "--allow", "all", "--key-file", kf])
    assert [t["name"] for t in s.rpc("tools/list")["result"]["tools"]] == ["read_file", "write_file", "exec_shell_command"]
    s.close()
    s = Session(["--port", str(server), "--key-file", kf])      # no --allow: nothing exposed
    assert s.rpc("tools/list")["result"]["tools"] == []
    s.close()


def test_bridge_wrong_key_is_an_error_without_leaking(server, tmp_path):
    s = Session(["--port", str(server), "--allow", "all", "--key-file", keyfile(tmp_path, "some-other-key")])
    r = s.rpc("tools/list")
    assert r["error"]["code"] == -32000 and "401" in r["error"]["message"]
    assert "some-other-key" not in json.dumps(r) and "bad key" not in json.dumps(r)
    out, err = s.close()
    assert "some-other-key" not in out + err


def test_bridge_reads_key_file_at_call_time(server, tmp_path):
    kf = keyfile(tmp_path, "stale-key")
    s = Session(["--port", str(server), "--allow", "all", "--key-file", kf])
    assert "error" in s.rpc("tools/list")
    open(kf, "w").write(KEY + "\n")                              # rotated without restarting the bridge
    assert "result" in s.rpc("tools/list")
    s.close()


def test_bridge_unreachable_port_is_an_error_not_a_crash(tmp_path):
    s = Session(["--port", "1", "--allow", "all", "--key-file", keyfile(tmp_path)])
    assert "unavailable" in s.rpc("tools/list")["error"]["message"]
    assert s.rpc("ping")["result"] == {}
    s.close()


@pytest.mark.parametrize("host", ["0.0.0.0", "10.1.2.3", "example.com", "::", "127.0.0.1.evil"])
def test_bridge_refuses_non_loopback_host(host, tmp_path):
    r = subprocess.run([sys.executable, BRIDGE, "--host", host, "--port", "9", "--allow", "all"],
                       capture_output=True, text=True, input="", timeout=20)
    assert r.returncode != 0 and "non-loopback" in r.stderr


# ---- render wiring -----------------------------------------------------------------------

def g_opt(**agent_over):
    g = copy.deepcopy(GRAPH)
    g["agents"]["hermes"].update(agent_over)
    return g


def render_cfg(g, tmp_path, monkeypatch, user=None, agent="hermes"):
    monkeypatch.setenv("HOME", str(tmp_path))
    for n in ("FAMILIA_API_KEY", "LLAMA_API_KEY", "API_KEY_FILE", "FAMILIA_API_KEY_FILE", "FAMILIA_PORT", "PORT", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(n, raising=False)
    up = tmp_path / "user.yaml"
    if user is not None:
        up.write_text(yaml.safe_dump(user))
    home, *_ = hh.render(g, agent, user_cfg_path=str(up))
    return home, yaml.safe_load(open(os.path.join(home, "config.yaml")))


def set_port_key(tmp_path, port, key):
    d = tmp_path / ".config" / "familia" / "instances" / str(port)
    d.mkdir(parents=True, exist_ok=True)
    (d / "api-keys").write_text(key + "\n")


def test_schema_accepts_bool_only():
    assert not [e for e in validate_types(g_opt(server_tools_mcp=True)) if "server_tools_mcp" in e]
    assert any("server_tools_mcp" in e for e in validate_types(g_opt(server_tools_mcp="yes")))


def test_off_by_default_no_bridge(tmp_path, monkeypatch):
    _, cfg = render_cfg(copy.deepcopy(GRAPH), tmp_path, monkeypatch)
    assert "mcp_servers" not in cfg


def test_opt_in_renders_bridge_with_key_path_not_value(tmp_path, monkeypatch):
    g = g_opt(server_tools_mcp=True)
    port = g["nodes"]["coder"]["port"]
    set_port_key(tmp_path, port, "NODE-OWN-KEY-VALUE")
    set_port_key(tmp_path, 9931, "DEFAULT-INSTANCE-KEY")
    home, cfg = render_cfg(g, tmp_path, monkeypatch)
    raw = open(os.path.join(home, "config.yaml")).read()
    e = cfg["mcp_servers"]["server_tools"]
    assert e["command"] == sys.executable
    a = e["args"]
    assert a[0] == hh.SERVER_TOOLS_MCP_SCRIPT and os.path.isfile(a[0])
    assert a[a.index("--host") + 1] == "127.0.0.1" and a[a.index("--port") + 1] == str(port)
    assert a[a.index("--key-file") + 1] == str(tmp_path / ".config" / "familia" / "instances" / str(port) / "api-keys")
    pol = hh.vg.tool_policy(g, "coder")
    assert a[a.index("--allow") + 1] == ("all" if pol == "all" else ",".join(pol))
    assert "env" not in e
    # the bridge's own key never lands in the rendered bridge entry; no key value in any arg
    assert "NODE-OWN-KEY-VALUE" not in json.dumps(e) and "DEFAULT-INSTANCE-KEY" not in json.dumps(e)
    # lean profile keeps the bridge toolset
    assert "mcp-server_tools" in cfg["platform_toolsets"]["cli"]


def test_grant_follows_server_tools_policy(tmp_path, monkeypatch):
    g = g_opt(server_tools_mcp=True)
    g["nodes"]["coder"]["server_tools"] = ["read_file", "grep_search"]
    _, cfg = render_cfg(g, tmp_path, monkeypatch)
    a = cfg["mcp_servers"]["server_tools"]["args"]
    assert a[a.index("--allow") + 1] == "read_file,grep_search"
    g["nodes"]["coder"]["server_tools"] = "all"
    _, cfg = render_cfg(g, tmp_path, monkeypatch)
    a = cfg["mcp_servers"]["server_tools"]["args"]
    assert a[a.index("--allow") + 1] == "all"


def test_server_tools_opt_out_renders_no_bridge(tmp_path, monkeypatch):
    g = g_opt(server_tools_mcp=True)
    g["nodes"]["coder"]["server_tools"] = "none"
    _, cfg = render_cfg(g, tmp_path, monkeypatch)
    assert "mcp_servers" not in cfg and cfg["platform_toolsets"]["cli"] == []


def test_off_loopback_node_renders_no_bridge(tmp_path, monkeypatch, capsys):
    g = g_opt(server_tools_mcp=True)
    g["nodes"]["coder"]["bind"] = "0.0.0.0"
    g["nodes"]["coder"]["server_tools"] = "all"      # explicit grant still must not be bridged off-loopback
    _, cfg = render_cfg(g, tmp_path, monkeypatch)
    assert "server_tools" not in (cfg.get("mcp_servers") or {})
    assert "server_tools_mcp ignored" in capsys.readouterr().err


def test_tool_free_node_renders_no_bridge(tmp_path, monkeypatch):
    g = g_opt(server_tools_mcp=True)
    g["agents"]["hermes"]["aliases"] = {"main": "fleet-guardian", "auxiliary": "fleet-guardian"}
    _, cfg = render_cfg(g, tmp_path, monkeypatch)
    assert "mcp_servers" not in cfg and cfg["platform_toolsets"]["cli"] == []


def test_graph_mcp_entry_of_same_name_wins(tmp_path, monkeypatch):
    g = g_opt(server_tools_mcp=True, mcp={"server_tools": {"command": "mine", "args": []}})
    _, cfg = render_cfg(g, tmp_path, monkeypatch)
    assert cfg["mcp_servers"]["server_tools"] == {"command": "mine", "args": []}


def test_render_uses_the_nodes_own_port_key(tmp_path, monkeypatch):
    g = copy.deepcopy(GRAPH)
    port = g["nodes"]["coder"]["port"]
    set_port_key(tmp_path, port, "KEY-OF-NODE-PORT")
    set_port_key(tmp_path, 9931, "KEY-OF-DEFAULT-PORT")
    _, cfg = render_cfg(g, tmp_path, monkeypatch)
    assert cfg["model"]["api_key"] == "KEY-OF-NODE-PORT"
    aux = cfg["auxiliary"]
    keys = {v["api_key"] for k, v in aux.items() if isinstance(v, dict) and "api_key" in v}
    assert keys == {"KEY-OF-NODE-PORT"}


def test_explicit_env_key_still_wins(tmp_path, monkeypatch):
    set_port_key(tmp_path, GRAPH["nodes"]["coder"]["port"], "KEY-OF-NODE-PORT")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    monkeypatch.setenv("FAMILIA_API_KEY", "ENV-KEY")
    home, *_ = hh.render(copy.deepcopy(GRAPH), "hermes", user_cfg_path=str(tmp_path / "none.yaml"))
    assert yaml.safe_load(open(os.path.join(home, "config.yaml")))["model"]["api_key"] == "ENV-KEY"


def test_nexus_route_uses_target_nodes_key(tmp_path, monkeypatch):
    g = copy.deepcopy(GRAPH)
    g["models"]["fixture-decision"] = dict(g["models"]["minicpm5-1b-q4km"], role="decision")
    g["nodes"]["fixture-decision"] = dict(g["nodes"]["coder"], model="fixture-decision", role="decision",
                                          port=19941, server_tools=[], status="active")
    g["nodes"]["fixture-decision"].pop("card_set", None)
    g["nodes"]["fixture-decision"].pop("sampling", None)
    g["agents"]["hermes"]["aliases"] = {"main": "fixture-decision", "auxiliary": "fixture-decision"}
    r = hh.route_tools(g, "hermes")
    assert r["mode"] == "nexus"
    tport = g["nodes"][r["node"]]["port"]
    set_port_key(tmp_path, tport, "KEY-OF-TARGET"); set_port_key(tmp_path, g["nodes"]["fixture-decision"]["port"], "KEY-OF-OWN")
    _, cfg = render_cfg(g, tmp_path, monkeypatch)
    assert cfg["model"]["default"] == r["node"] and cfg["model"]["api_key"] == "KEY-OF-TARGET"
    assert cfg["auxiliary"]["compression"]["api_key"] == "KEY-OF-OWN"


@pytest.mark.parametrize("val", [0, 0.0, 900])
def test_gateway_idle_exit_is_preserved_across_renders(tmp_path, monkeypatch, val):
    g = copy.deepcopy(GRAPH)
    home, cfg = render_cfg(g, tmp_path, monkeypatch)
    assert "gateway" not in cfg                       # nothing to preserve yet: nothing invented
    c = yaml.safe_load(open(os.path.join(home, "config.yaml")))
    c["gateway"] = {"unmanaged_idle_exit_seconds": val}
    open(os.path.join(home, "config.yaml"), "w").write(yaml.safe_dump(c))
    _, cfg2 = render_cfg(g, tmp_path, monkeypatch)
    assert cfg2["gateway"] == {"unmanaged_idle_exit_seconds": val}
    assert cfg2["gateway"]["unmanaged_idle_exit_seconds"] is not True


def test_gateway_idle_exit_user_value_wins_and_junk_ignored(tmp_path, monkeypatch):
    g = copy.deepcopy(GRAPH)
    home, _ = render_cfg(g, tmp_path, monkeypatch)
    p = os.path.join(home, "config.yaml")
    def put(v):
        c = yaml.safe_load(open(p)); c["gateway"] = {"unmanaged_idle_exit_seconds": v, "keep": 1}; open(p, "w").write(yaml.safe_dump(c))
    put(0)
    _, cfg = render_cfg(g, tmp_path, monkeypatch, user={"gateway": {"unmanaged_idle_exit_seconds": 30}})
    assert cfg["gateway"]["unmanaged_idle_exit_seconds"] == 30
    for junk in (True, -5, "never", None):
        put(junk)
        _, cfg = render_cfg(g, tmp_path, monkeypatch, user={})
        assert "unmanaged_idle_exit_seconds" not in (cfg.get("gateway") or {})
    open(p, "w").write("- not a map\n")                # corrupt previous render does not break the next one
    _, cfg = render_cfg(g, tmp_path, monkeypatch, user={})
    assert "gateway" not in cfg
