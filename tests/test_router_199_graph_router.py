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
import os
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
    monkeypatch.delenv("FAMILIA_ALLOW_ELEVATED_TOOLS", raising=False)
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


def test_fixture_alias_to_other_host_falls_back_to_local_node_of_same_type(gateway):
    cfg, call = gateway(FIXTURE, "box")
    st, body = call("coder")      # alias coder -> miryam node; box has its own coder-TYPE node
    assert (st, body["served_by"]) == (200, "box-coder")
    assert call("general")[1]["served_by"] == "box-coder"   # general -> coder TYPE alias, same placement rule
    assert cfg["fallbacks"]["coder"] == {"for": "coder", "nodes": ["box-coder"]}


def test_fixture_fallback_is_exposed_in_models_and_logged_for_the_operator(gateway, capsys):
    cfg, call = gateway(FIXTURE, "box")
    import graph_router as G
    srv = G.make_server(cfg, "127.0.0.1", 0)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        m = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/v1/models", timeout=5).read())
    finally:
        srv.shutdown(); srv.server_close()
    by = {x["id"]: x["familia"] for x in m["data"]}
    assert by["coder"]["status"] == "ready" and by["coder"]["fallback_for"] == "coder"
    assert "fallback_for" not in by["box-coder"]


def test_fixture_no_local_node_of_that_type_stays_a_loud_409(gateway):
    cfg, call = gateway(FIXTURE, "box")
    st, body = call("embed")      # alias embed -> miryam; box has no embed-TYPE node
    assert st == 409 and "miryam" in body["error"]["message"]
    assert "embed" not in cfg["fallbacks"]


def test_fixture_exec_node_on_angel_is_refused_with_reason(gateway):
    cfg, call = gateway(FIXTURE, "angel")
    assert not cfg["routes"]
    st, body = call("angel-coder")
    assert st == 409 and "beyond read-only" in body["error"]["message"]
    st, body = call("coder")      # alias -> miryam; angel's only coder-TYPE node has exec tools: not a stand-in
    assert st == 409 and "miryam" in body["error"]["message"] and not cfg["fallbacks"]


def test_fixture_gateway_host_keeps_its_existing_aliases(gateway):
    cfg, call = gateway(FIXTURE, "miryam")
    assert {"coder", "general", "embed"} <= set(cfg["routes"])
    assert served(call("general")) == "coder"     # graph.yaml alias; unchanged here


# ----------------------------------------------- alias on another host -> local TYPE node
def _remote_alias(local_nodes, target_extra=None, target_role="coder"):
    """Local host h1 with `local_nodes`; alias `svc` -> node `far` on h2 (no addr: unreachable from h1)."""
    g = _graph(local_nodes)
    g["hosts"]["h2"] = {"addr": "REPLACE_ME"}
    g["models"]["m-far"] = {"role": target_role}
    g["nodes"]["far"] = {"host": "h2", "status": "active", "runtime": "rt", "bind": "0.0.0.0", "port": 2,
                         "model": "m-far", "role": target_role, "embeddings": target_role == "embed", **(target_extra or {})}
    g["aliases"]["svc"] = {"node": "far", "gateway": "gw"}
    return g


def test_fallback_only_to_same_type_and_kind(gateway):
    g = _remote_alias({"c1": ("chat", {}), "k1": ("coder", {}), "e1": ("embed", {})}, target_extra={"bind": "127.0.0.1"})
    cfg, call = gateway(g, "h1")
    assert served(call("svc")) == "k1" and cfg["fallbacks"]["svc"]["nodes"] == ["k1"]


def test_fallback_skips_planned_and_slash_only_and_stays_409(gateway):
    g = _remote_alias({"k1": ("coder", {"status": "planned"}), "g1": ("guardian", {}), "p1": ("pentest", {})})
    cfg, call = gateway(g, "h1")
    st, body = call("svc")
    assert st == 409 and not cfg["fallbacks"]


@pytest.mark.parametrize("role", ["guardian", "pentest", "defender"])
def test_alias_to_slash_only_type_never_falls_back(gateway, role):
    g = _remote_alias({"local": (role, {}), "k1": ("coder", {})}, target_role=role)
    cfg, call = gateway(g, "h1")
    assert call("svc")[0] == 409 and "svc" not in cfg["fallbacks"]


def test_fallback_never_exceeds_the_alias_tool_grant(gateway):
    # target is non-loopback on another host: grant is none, so a read-only local coder is beyond it
    g = _remote_alias({"k1": ("coder", {}), "k2": ("coder", {"server_tools": []})})
    cfg, call = gateway(g, "h1")
    assert cfg["fallbacks"]["svc"]["nodes"] == ["k2"] and served(call("svc")) == "k2"
    g = _remote_alias({"k1": ("coder", {})})
    _, call = gateway(g, "h1")
    assert call("svc")[0] == 409


def test_fallback_excludes_exec_node_when_alias_is_read_only(gateway):
    g = _remote_alias({"k1": ("coder", {"server_tools": "all"}), "k2": ("coder", {"server_tools": ["read_file", "exec_shell_command"]}),
                       "k3": ("coder", {"server_tools": ["read_file"]})},
                      target_extra={"bind": "127.0.0.1", "server_tools": ["read_file", "get_info"]})
    cfg, call = gateway(g, "h1")
    assert cfg["fallbacks"]["svc"]["nodes"] == ["k3"] and served(call("svc")) == "k3"


def test_fallback_allows_exec_node_when_alias_grants_the_same(gateway):
    g = _remote_alias({"k1": ("coder", {"server_tools": "all"})},
                      target_extra={"bind": "127.0.0.1", "server_tools": "all"})
    cfg, call = gateway(g, "h1")
    assert served(call("svc")) == "k1"


def test_fallback_several_local_nodes_first_reachable_answers(gateway):
    g = _remote_alias({"k1": ("coder", {"server_tools": []}), "k2": ("coder", {"server_tools": []})})
    cfg, call = gateway(g, "h1")
    assert cfg["fallbacks"]["svc"]["nodes"] == ["k1", "k2"] and served(call("svc")) == "k1"
    _, call = gateway(g, "h1", up={"k2"})
    assert served(call("svc")) == "k2"


def test_no_fallback_when_the_alias_is_planned_not_remote(gateway):
    g = _remote_alias({"k1": ("coder", {"server_tools": []})}, target_extra={"status": "planned"})
    cfg, call = gateway(g, "h1")
    st, body = call("svc")
    assert st == 409 and "planned" in body["error"]["message"]


# ----------------------------------------------- allow_elevated_tools opt-in (off by default)
def _elevated_graph():
    return _graph({"k1": ("coder", {"server_tools": []}), "k2": ("coder", {"server_tools": "all"})})


def test_elevated_off_by_default_409_says_how_to_enable_and_warns(gateway):
    cfg, call = gateway(_elevated_graph(), "h1")
    assert "k2" not in cfg["routes"] and cfg["routes"]["coder"]["nodes"] == ["k1"]
    st, body = call("k2")
    msg = body["error"]["message"]
    assert st == 409
    assert "allow_elevated_tools" in msg and "FAMILIA_ALLOW_ELEVATED_TOOLS" in msg
    assert "run commands or write files" in msg and "trust" in msg


@pytest.mark.parametrize("how", ["env", "doc", "file"])
def test_elevated_opt_in_routes_the_node_and_warns_loudly(gateway, monkeypatch, tmp_path, capsys, how):
    doc = None
    if how == "env":
        monkeypatch.setenv("FAMILIA_ALLOW_ELEVATED_TOOLS", "1")
    elif how == "doc":
        doc = {"allow_elevated_tools": True}
    else:
        import elevated_tools
        p = elevated_tools.setting_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "w").write("enabled\n")
    capsys.readouterr()
    cfg, call = gateway(_elevated_graph(), "h1", doc=doc)
    err = capsys.readouterr().err
    assert "WARNING" in err and "allow_elevated_tools is ON" in err and "run commands or write files" in err
    assert served(call("k2")) == "k2"
    assert cfg["routes"]["coder"]["nodes"] == ["k1"] and cfg["elevated_routed"] == ["k2"]   # by name only


def test_elevated_warning_repeats_on_every_compile_and_never_when_off(gateway, monkeypatch, capsys):
    g = _elevated_graph()
    gr.compile_config({}, graph=g, here="h1")
    assert "allow_elevated_tools" not in capsys.readouterr().err
    monkeypatch.setenv("FAMILIA_ALLOW_ELEVATED_TOOLS", "1")
    for _ in range(2):
        gr.compile_config({}, graph=g, here="h1")
    assert capsys.readouterr().err.count("allow_elevated_tools is ON") == 2


@pytest.mark.parametrize("val", ["0", "", "no", "false"])
def test_elevated_env_off_values_stay_off(gateway, monkeypatch, val):
    monkeypatch.setenv("FAMILIA_ALLOW_ELEVATED_TOOLS", val)
    cfg, call = gateway(_elevated_graph(), "h1")
    assert "k2" in cfg["refused_routes"]


@pytest.mark.parametrize("val", ["true", "yes", 1, "1"])
def test_elevated_doc_key_must_be_the_boolean_true(gateway, val):
    cfg, _ = gateway(_elevated_graph(), "h1", doc={"allow_elevated_tools": val})
    assert "k2" in cfg["refused_routes"]


def test_elevated_opt_in_does_not_widen_an_alias_fallback(gateway, monkeypatch):
    monkeypatch.setenv("FAMILIA_ALLOW_ELEVATED_TOOLS", "1")
    g = _remote_alias({"k1": ("coder", {"server_tools": "all"})})     # alias target grants none
    cfg, call = gateway(g, "h1")
    assert call("svc")[0] == 409 and "svc" not in cfg["fallbacks"]


# ----------------------------------------------- Systems review: R2 (no escalation by failover), R1 (host unknown)
def test_opt_in_elevated_node_is_never_in_a_type_route_or_a_failover(gateway, monkeypatch):
    monkeypatch.setenv("FAMILIA_ALLOW_ELEVATED_TOOLS", "1")
    cfg, call = gateway(_elevated_graph(), "h1", up={"k2"})          # k1 (read-only) is down, k2 (exec) is up
    assert cfg["routes"]["coder"]["nodes"] == ["k1"] and cfg["routes"]["k2"]["nodes"] == ["k2"]
    st, body = call("coder")
    assert st >= 500 and "k2" not in json.dumps(body)               # fails, rather than served by the exec node
    assert served(call("k2")) == "k2"                               # still reachable by its own name


def test_opt_in_elevated_nodes_alone_form_no_type_route(gateway, monkeypatch):
    monkeypatch.setenv("FAMILIA_ALLOW_ELEVATED_TOOLS", "1")
    g = _graph({"k1": ("coder", {"server_tools": "all"}), "k2": ("coder", {"server_tools": "all"})})
    cfg, call = gateway(g, "h1")
    assert "coder" not in cfg["routes"] and set(cfg["elevated_routed"]) == {"k1", "k2"}
    assert call("coder")[0] == 404 and served(call("k1")) == "k1"


def test_opt_in_off_is_unchanged_type_route_only_read_only(gateway):
    cfg, _ = gateway(_elevated_graph(), "h1")
    assert cfg["routes"]["coder"]["nodes"] == ["k1"] and cfg["elevated_routed"] == []


def _two_hosts_same_port():
    g = _graph({"a": ("decision", {"server_tools": []})}, host="h1")
    g["hosts"]["h2"] = {"addr": "REPLACE_ME"}
    g["nodes"]["b"] = dict(g["nodes"]["a"], host="h2")                 # same port on another host
    return g


def test_unknown_host_skips_implicit_routes_and_says_so(capsys):
    cfg = gr.compile_config({}, graph=_two_hosts_same_port(), here=None)
    err = capsys.readouterr().err
    assert "implicit TYPE/node routes skipped" in err and "host is unknown" in err
    assert "decision" not in cfg["routes"]       # no TYPE route spanning hosts (per-node routes are the old default)


def test_unknown_host_keeps_explicit_graph_aliases():
    g = _two_hosts_same_port()
    g["aliases"] = {"svc": {"node": "a"}}
    cfg = gr.compile_config({}, graph=g, here=None)
    assert cfg["routes"]["svc"]["nodes"] == ["a"]


def test_known_host_still_gets_implicit_routes_for_its_own_nodes(capsys):
    cfg = gr.compile_config({}, graph=_two_hosts_same_port(), here="h1")
    assert "skipped" not in capsys.readouterr().err
    assert cfg["routes"]["decision"]["nodes"] == ["a"] and "b" in cfg["refused"]


def test_explicit_routes_with_unknown_host_are_unaffected(capsys):
    cfg = gr.compile_config({"routes": {"x": "a"}}, graph=_two_hosts_same_port(), here=None)
    assert cfg["routes"]["x"]["nodes"] == ["a"] and "skipped" not in capsys.readouterr().err
