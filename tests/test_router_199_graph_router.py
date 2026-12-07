"""#199 router layer: what graph_router (the gateway behind `familia router`) does with a graph.

Offline: fake loopback llama-server stand-ins, the real graph_router compiled from a graph.
Expected routing per node TYPE, host = placement only (docs/testing/router-199-findings.md):
  * a request for a TYPE (or a node name) lands on an active node of that TYPE, never a default;
  * an unknown name is a loud 404, a declared-but-unreachable one a loud 409;
  * explicit aliases/routes always beat the implicit TYPE/node routes;
  * a node whose tool grant exceeds read-only is never exposed implicitly.
"""
import copy
import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import graph_router as gr  # noqa: E402

FIXTURE = yaml.safe_load((ROOT / "tests/fixtures/router_199/graph.yaml").read_text(encoding="utf-8"))


class _Node(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        data = json.dumps({"served_by": self.server.node_name, "choices": [{"message": {"content": "ok"}}],
                           "data": [{"embedding": [0.0]}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)


def _serve(handler, **attrs):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    for k, v in attrs.items():
        setattr(s, k, v)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def _graph(spec, host="h1"):
    """spec: {node: (role, extra)}; every node active, loopback, llama-server, on `host`."""
    g = {"hosts": {host: {}}, "runtimes": {"rt": {"kind": "llama-server"}}, "models": {}, "nodes": {}, "aliases": {}}
    for name, (role, extra) in spec.items():
        g["models"][f"m-{name}"] = {"role": role}
        g["nodes"][name] = {"host": host, "status": "active", "runtime": "rt", "bind": "127.0.0.1", "port": 1,
                            "model": f"m-{name}", "role": role, "embeddings": role == "embed", **extra}
    return g


@pytest.fixture
def gateway(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))     # per-instance keys never touch $HOME
    import familia_auth
    servers = []

    def boot(graph, here, doc=None, up=None):
        """Fake nodes for every active node on `here` (port rewritten); returns (cfg, call)."""
        g = copy.deepcopy(graph)
        for name, n in g["nodes"].items():
            if n.get("host") == here and n.get("status") == "active":
                if up is not None and name not in up:
                    n["port"] = 9      # nothing listens: connection refused
                    familia_auth.load_or_create_key_file(familia_auth.instance_key_file(port=9))
                    continue
                s = _serve(_Node, node_name=name)
                servers.append(s)
                n["port"] = s.server_address[1]
                familia_auth.load_or_create_key_file(familia_auth.instance_key_file(port=n["port"]))
        cfg = gr.compile_config(doc or {}, graph=g, here=here)
        srv = gr.make_server(cfg, "127.0.0.1", 0)
        srv.daemon_threads = True
        servers.append(srv)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def call(model, path="/v1/chat/completions"):
            req = urllib.request.Request(base + path, json.dumps({"model": model, "messages": []}).encode(),
                                         {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())
        return cfg, call

    yield boot
    for s in servers:
        s.shutdown()
        s.server_close()


def served(res):
    return res[1].get("served_by")


# ------------------------------------------------ TYPE -> node, no aliases at all
def test_every_type_routes_to_its_own_node_without_aliases(gateway):
    g = _graph({"c1": ("chat", {}), "k1": ("coder", {}), "d1": ("decision", {}), "e1": ("embed", {}), "g1": ("general", {})})
    cfg, call = gateway(g, "h1")
    for typ, node in (("chat", "c1"), ("coder", "k1"), ("decision", "d1"), ("general", "g1")):
        st, body = call(typ)
        assert (st, served((st, body))) == (200, node), typ
    st, body = call("embed", "/v1/embeddings")
    assert (st, body["served_by"]) == (200, "e1")


def test_node_name_is_a_route_even_when_no_alias_points_at_it(gateway):
    g = _graph({"k1": ("coder", {}), "k2": ("coder", {})})
    _, call = gateway(g, "h1")
    assert served(call("k1")) == "k1" and served(call("k2")) == "k2"


def test_unknown_type_is_404_never_a_default(gateway):
    g = _graph({"k1": ("coder", {})})
    cfg, call = gateway(g, "h1")
    for name in ("reasoning", "chat", ""):
        st, body = call(name)
        assert st == 404 and "served_by" not in body, name


def test_type_route_kind_mismatch_is_400_not_cross_served(gateway):
    g = _graph({"c1": ("chat", {}), "e1": ("embed", {})})
    _, call = gateway(g, "h1")
    st, _ = call("embed")            # chat endpoint, embedding route
    assert st == 400
    st, _ = call("chat", "/v1/embeddings")
    assert st == 400


# --------------------------------------------------------- #150 same-role engines
def test_150_two_coder_nodes_both_reachable_by_role(gateway):
    g = _graph({"k1": ("coder", {}), "k2": ("coder", {})})
    cfg, call = gateway(g, "h1")
    assert cfg["routes"]["coder"]["nodes"] == ["k1", "k2"]
    assert served(call("coder")) == "k1"
    _, call = gateway(g, "h1", up={"k2"})          # first engine down -> second answers by role
    assert served(call("coder")) == "k2"


def test_150_all_same_role_nodes_down_is_503_not_another_type(gateway):
    g = _graph({"k1": ("coder", {}), "c1": ("chat", {})})
    _, call = gateway(g, "h1", up={"c1"})
    st, body = call("coder")
    assert st == 503 and "served_by" not in body


def test_same_name_different_kinds_get_no_type_route(gateway):
    g = _graph({"a": ("coder", {}), "b": ("coder", {"embeddings": True})})
    cfg, _ = gateway(g, "h1")
    assert "coder" not in cfg["routes"] and {"a", "b"} <= set(cfg["routes"])


# ------------------------------------------------------------ explicit config wins
def test_explicit_alias_wins_the_type_name(gateway):
    g = _graph({"k1": ("coder", {}), "k2": ("coder", {})})
    g["aliases"]["coder"] = {"node": "k2", "gateway": "gw"}
    cfg, call = gateway(g, "h1")
    assert cfg["routes"]["coder"]["nodes"] == ["k2"] and served(call("coder")) == "k2"
    assert served(call("k1")) == "k1"            # unaliased node still reachable by name


def test_declared_routes_disable_implicit_routes(gateway):
    g = _graph({"k1": ("coder", {}), "c1": ("chat", {})})
    cfg, call = gateway(g, "h1", doc={"routes": {"code": "k1"}})
    assert set(cfg["routes"]) == {"code"}
    assert call("chat")[0] == 404 and call("c1")[0] == 404


def test_graph_without_gateway_aliases_still_routes_other_host_loudly(gateway):
    """host = placement: a node on another host is not silently served here."""
    g = _graph({"k1": ("coder", {})}, host="h1")
    g["hosts"]["h2"] = {"addr": "REPLACE_ME"}
    g["nodes"]["far"] = dict(g["nodes"]["k1"], host="h2", bind="0.0.0.0")
    cfg, call = gateway(g, "h1")
    assert "far" not in cfg["routes"] and "far" in cfg["refused"]


# ------------------------------------------------------------- never exposed implicitly
@pytest.mark.parametrize("tools", ["all", ["read_file", "exec_shell_command"]])
def test_exec_tool_node_is_refused_not_exposed_implicitly(gateway, tools):
    g = _graph({"k1": ("coder", {}), "k2": ("coder", {"server_tools": tools})})
    cfg, call = gateway(g, "h1")
    assert "k2" not in cfg["routes"] and cfg["routes"]["coder"]["nodes"] == ["k1"]
    st, body = call("k2")
    assert st == 409 and "beyond read-only" in body["error"]["message"]


def test_read_only_tool_node_is_routed(gateway):
    g = _graph({"k1": ("coder", {"server_tools": ["read_file", "get_info"]})})
    cfg, call = gateway(g, "h1")
    assert served(call("coder")) == "k1" and cfg["nodes"]["k1"]["tools"]


def test_exec_node_explicitly_aliased_stays_routable(gateway):
    g = _graph({"k1": ("coder", {"server_tools": "all"})})
    g["aliases"]["coder"] = {"node": "k1", "gateway": "gw"}
    _, call = gateway(g, "h1")
    assert served(call("coder")) == "k1"          # an operator declared it


@pytest.mark.parametrize("role", ["guardian", "pentest", "defender"])
def test_slash_only_types_are_never_routed_by_type(gateway, role):
    g = _graph({"s1": (role, {}), "c1": ("chat", {})})
    cfg, call = gateway(g, "h1")
    assert role not in cfg["routes"] and "s1" not in cfg["routes"]
    assert call(role)[0] in (404, 409) and call("s1")[0] in (404, 409)


def test_planned_node_is_not_routed_by_type(gateway):
    g = _graph({"c1": ("chat", {}), "c2": ("chat", {"status": "planned"})})
    cfg, call = gateway(g, "h1")
    assert cfg["routes"]["chat"]["nodes"] == ["c1"] and call("c2")[0] in (404, 409)


# ------------------------------------------------------------- the real graph fixture
def test_fixture_decision_host_routes_decision_by_type(gateway):
    cfg, call = gateway(FIXTURE, "box")
    assert served(call("decision")) == "box-decision"
    assert served(call("box-coder")) == "box-coder"


def test_fixture_alias_to_other_host_is_a_loud_409_not_a_silent_default(gateway):
    cfg, call = gateway(FIXTURE, "box")
    st, body = call("coder")      # alias coder -> miryam node
    assert st == 409 and "miryam" in body["error"]["message"]


def test_fixture_exec_node_on_angel_is_refused_with_reason(gateway):
    cfg, call = gateway(FIXTURE, "angel")
    assert not cfg["routes"]
    st, body = call("angel-coder")
    assert st == 409 and "beyond read-only" in body["error"]["message"]


def test_fixture_gateway_host_keeps_its_existing_aliases(gateway):
    cfg, call = gateway(FIXTURE, "miryam")
    assert {"coder", "general", "embed"} <= set(cfg["routes"])
    assert served(call("general")) == "coder"     # graph.yaml alias; unchanged here
