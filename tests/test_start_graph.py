import copy
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import start_graph  # noqa: E402
import validate_graph  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
GRAPH = validate_graph.load(os.path.join(ROOT, "graph.yaml"))


def graph():
    return copy.deepcopy(GRAPH)


def test_host_selection_requires_an_exact_declared_graph_host(tmp_path):
    g = graph()
    env = {"XDG_STATE_HOME": str(tmp_path)}  # isolate from this machine's hostname pin
    assert start_graph.select_host(g, environ=dict(env), hostname="miryam.example") == "miryam"
    assert start_graph.select_host(g, requested="angel", environ={**env, "FAMILIA_HOST": "miryam"}) == "angel"
    with pytest.raises(start_graph.StartupError, match="not declared"):
        start_graph.select_host(g, environ=dict(env), hostname="codespace")
    # OS hostname can differ from the graph key via hosts.*.local_names
    assert start_graph.select_host(g, environ=dict(env), hostname="grok-bot-vm-414232872") == "box"


def test_local_topology_starts_only_local_active_nodes_and_routes():
    nodes, remote, gateways, omitted, remote_gateways = start_graph.local_topology(graph(), "miryam")
    # Small LFM3 install: coder, chat/general, VL, and Omni. Decision and embed nodes are gone.
    assert nodes == ["coder", "laptop-chat", "laptop-omni", "laptop-vision"]
    assert {name for name, _ in remote} >= {"freebsd-coder"}  # formerly angel-coder (#848)
    assert len(gateways) == 1
    name, gateway, aliases = gateways[0]
    assert name == "roomz"
    assert gateway["port"] == 9931
    assert set(aliases) == {"coder", "chat", "general", "vision", "vl", "omni"}
    assert aliases["coder"]["url"] == "http://127.0.0.1:9941"
    assert aliases["chat"]["url"] == "http://127.0.0.1:9942"
    assert aliases["general"]["url"] == "http://127.0.0.1:9942"
    assert aliases["vision"]["url"] == "http://127.0.0.1:9943"
    assert aliases["omni"]["url"] == "http://127.0.0.1:9944"
    # planned guardian seats are listed, not routed
    assert {role for role, _node, host in omitted} == {"defender", "guardian", "pentest"}
    assert all(host == "miryam" for _r, _n, host in omitted)
    assert remote_gateways == []


def test_router_models_list_includes_omitted_greenroom_aliases():
    """GET /v1/models must list planned/omitted Green-Roomz aliases, not only ready routes."""
    import json, threading, urllib.request, graph_router
    nodes, remote, gateways, omitted, remote_gateways = start_graph.local_topology(graph(), "miryam")
    name, gateway, aliases = gateways[0]
    cfg = start_graph.router_routes(aliases, omitted)
    compiled = graph_router.compile_config(cfg)
    assert set(compiled["routes"]) == {"coder", "chat", "general", "vision", "vl", "omni"}
    assert set(compiled["refused_routes"]) == {"defender", "guardian", "pentest"}
    srv = graph_router.make_server(compiled, "127.0.0.1", 0)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        models = json.loads(urllib.request.urlopen(
            f"http://127.0.0.1:{srv.server_address[1]}/v1/models", timeout=5).read())
    finally:
        srv.shutdown()
    by_id = {m["id"]: m for m in models["data"]}
    assert set(by_id) == {"coder", "chat", "general", "vision", "vl", "omni", "defender", "guardian", "pentest"}
    for name in ("coder", "chat", "general", "vision", "vl", "omni"):
        assert by_id[name]["familia"]["status"] == "ready"
    for name in ("defender", "guardian", "pentest"):
        assert by_id[name]["familia"]["status"] == "unavailable"
        assert "omitted" in by_id[name]["familia"]["reason"]
    argv = start_graph.gateway_command("miryam", name, gateway, aliases, "/gr", omitted_aliases=omitted)
    assert any(str(a).endswith("graph_router.py") for a in argv)
    routes_path = [a for a in argv if str(a).endswith(".json")][0]
    written = json.loads(open(routes_path, encoding="utf-8").read())
    assert set(written["refused_routes"]) == {"defender", "guardian", "pentest"}


def test_local_node_auth_does_not_depend_on_server_tools(tmp_path, monkeypatch):
    import familia_auth, graph_router
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    g = _two_host()
    g["nodes"]["chat"]["server_tools"] = "none"
    aliases = start_graph.local_topology(g, "h1")[2][0][2]
    cfg = start_graph.router_routes(aliases)
    node = next(iter(cfg["nodes"].values()))
    assert node["tools"] is False
    assert node["key_file"] == familia_auth.instance_key_file(port=9001)
    key = familia_auth.load_or_create_key_file(node["key_file"])
    compiled = graph_router.compile_config(cfg)
    route = next(iter(compiled["nodes"].values()))
    assert graph_router._key_headers(route) == {"Authorization": "Bearer " + key}


def test_freebsd_host_runs_its_nodes_without_starting_a_gateway():
    # Angel carries the small LFM3 install; the gateway stays local.
    nodes, remote, gateways, omitted, remote_gateways = start_graph.local_topology(graph(), "angel")
    assert sorted(nodes) == ["freebsd-chat", "freebsd-coder", "freebsd-omni", "freebsd-vision"]
    assert remote
    assert gateways == []
    assert omitted == []
    assert remote_gateways == [("roomz", "miryam")]


@pytest.mark.parametrize(("host", "node"), [
    ("galaxy1", "lfm3-vision-chat-1"),
    ("galaxy2", "lfm3-vision-chat-2"),
])
def test_phone_vision_requires_explicit_graph_activation(host, node, tmp_path, monkeypatch, capsys):
    import yaml

    def unexpected_gate(*args):
        pytest.fail("an inactive phone topology must not gate or fetch models")

    monkeypatch.setattr(start_graph, "_run_gate_and_sync", unexpected_gate)
    selected = graph()
    selected["nodes"][node]["status"] = "active"
    path = tmp_path / "vision.yaml"
    path.write_text(yaml.safe_dump(selected), encoding="utf-8")
    assert start_graph.run(["--host", host, "--graph", str(path), "--dry-run"]) == 0
    output = capsys.readouterr().out
    assert f"node {node}:" in output
    assert "--mmproj" in output


def test_local_active_node_with_unimplemented_runtime_fails_closed():
    from retired_hosts import with_retired  # cuda-sm11-decision now lives only in a test fixture
    g = with_retired(graph())
    g["nodes"]["cuda-sm11-decision"]["host"] = "miryam"
    with pytest.raises(start_graph.StartupError, match="unsupported runtime kind"):
        start_graph.validate_local_nodes(g, "miryam", ["cuda-sm11-decision"], check_files=False)


def test_phone_memory_usage_safety(tmp_path, monkeypatch, capsys):
    g = graph()
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemAvailable: 3072000 kB\n")
    real_open = open

    def fake_open(path, *args, **kwargs):
        return real_open(meminfo if path == "/proc/meminfo" else path, *args, **kwargs)

    monkeypatch.setattr("builtins.open", fake_open)
    with pytest.raises(start_graph.StartupError, match="--memory-usage-safety"):
        start_graph.check_phone_memory_headroom(g, "galaxy1", ["lfm3-vision-chat-1"], {"galaxy1": 1754}, "on")
    start_graph.check_phone_memory_headroom(g, "galaxy1", ["lfm3-vision-chat-1"], {"galaxy1": 1754}, "warn")
    assert "WARNING" in capsys.readouterr().err
    start_graph.check_phone_memory_headroom(g, "galaxy1", ["lfm3-vision-chat-1"], {"galaxy1": 1754}, "off")
    assert not capsys.readouterr().err
    meminfo.write_text("MemAvailable: 4096000 kB\n")
    start_graph.check_phone_memory_headroom(g, "galaxy1", ["lfm3-vision-chat-1"], {"galaxy1": 1754}, "on")
    meminfo.unlink()
    with pytest.raises(start_graph.StartupError, match="cannot determine"):
        start_graph.check_phone_memory_headroom(g, "galaxy1", ["lfm3-vision-chat-1"], {"galaxy1": 1754}, "on")
    start_graph.check_phone_memory_headroom(g, "galaxy1", ["lfm3-vision-chat-1"], {"galaxy1": 1754}, "warn")
    assert "cannot determine" in capsys.readouterr().err
    start_graph.check_phone_memory_headroom(g, "miryam", ["coder"], {}, "on")


@pytest.mark.parametrize(("model_name", "pick"), [
    ("lfm3-vl-2b-q4km", "lfm3-vl"),
    ("lfm3-omni-2b-q4km", "lfm3-omni"),
    ("lfm3-audio-2b-q4km", "lfm3-audio"),
])
def test_missing_model_projector_fetches_once_and_existing_files_are_preserved(
        tmp_path, monkeypatch, model_name, pick):
    fetcher = tmp_path / "code-bootstraps-llama.cpp" / "scripts" / "fetch-models.sh"
    fetcher.parent.mkdir(parents=True)
    fetcher.touch()
    weights = tmp_path / "model.gguf"
    projector = tmp_path / "mmproj.gguf"
    g = graph()
    g["models"][model_name].update(gguf=str(weights), mmproj=str(projector))
    g["nodes"]["lfm3-vision-chat-1"]["model"] = model_name
    calls = []

    def fake_run(argv, *, cwd, env):
        calls.append((argv, cwd, env))
        wrapper_dir = env["PATH"].split(os.pathsep)[0]
        wrapper = os.path.join(wrapper_dir, "curl")
        assert env["FAMILIA_CURL_HTTP"] == "1.1"
        assert os.access(wrapper, os.X_OK)
        wrapper_text = open(wrapper, encoding="utf-8").read()
        assert "--http1.1" in wrapper_text
        assert "--retry-all-errors" in wrapper_text
        assert "--retry-max-time 3600" in wrapper_text
        weights.write_bytes(b"existing model")
        projector.write_bytes(b"downloaded projector")
        return type("Result", (), {"returncode": 0})()

    monkeypatch.setattr(start_graph.subprocess, "run", fake_run)
    start_graph.ensure_local_models(tmp_path, g, ["lfm3-vision-chat-1"], {})
    assert len(calls) == 1
    assert calls[0][0] == ["sh", str(fetcher), "--pick", pick]
    assert projector.read_bytes() == b"downloaded projector"

    weights.write_bytes(b"preserve model")
    start_graph.ensure_local_models(tmp_path, g, ["lfm3-vision-chat-1"], {})
    assert len(calls) == 1
    assert weights.read_bytes() == b"preserve model"


def test_missing_lfm3_and_dflash2_are_auto_fetched_for_active_graph_node(tmp_path, monkeypatch):
    fetcher = tmp_path / "code-bootstraps-llama.cpp" / "scripts" / "fetch-models.sh"
    fetcher.parent.mkdir(parents=True)
    fetcher.touch()
    main = tmp_path / "LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf"
    draft = tmp_path / "LFM3-1.7B-DFlash2-Q4_K_M.gguf"
    g = graph()
    g["models"]["lfm3-17b-uncensored-q4km"].update(gguf=str(main), fetch_pick="default")
    g["models"]["lfm3-dflash2-q4km"]["gguf"] = str(draft)
    calls = []

    def fake_run(argv, *, cwd, env):
        pick = argv[-1]
        calls.append(pick)
        if pick == "default":
            main.write_bytes(b"LFM3")
        elif pick == "lfm3-dflash2":
            draft.write_bytes(b"DFlash2")
        return type("Result", (), {"returncode": 0})()

    monkeypatch.setattr(start_graph.subprocess, "run", fake_run)
    start_graph.ensure_local_models(tmp_path, g, ["freebsd-coder"], {})
    assert calls == ["default", "lfm3-dflash2"]
    assert main.read_bytes() == b"LFM3"
    assert draft.read_bytes() == b"DFlash2"


def test_graph_proxy_manifest_preserves_graph_routes_without_remote_aliases():
    g = graph()
    _, _, gateways, _, _ = start_graph.local_topology(g, "miryam")
    name, gateway, aliases = gateways[0]
    manifest = start_graph.graph_proxy_manifest("miryam", gateway, aliases)
    assert manifest == {
        "schema_version": 1,
        "graph_host": "miryam",
        "gateway": {"host": "127.0.0.1", "port": 9931},
        "aliases": {n: {k: v for k, v in a.items() if k != "tools"} for n, a in aliases.items()},
    }


def _two_host():
    return validate_graph.load(os.path.join(ROOT, "examples", "graphs", "two-host.yaml"))


def test_single_node_aliases_keep_graph_proxy_shape():
    _n, _r, gws, omitted, _rg = start_graph.local_topology(_two_host(), "h1")
    (_name, _gw, aliases), = gws
    assert aliases == {"chat": {"kind": "chat", "url": "http://127.0.0.1:9001", "tools": True}}
    assert ("far", "far", "h2") in omitted


def test_fallback_list_alias_launches_graph_router(tmp_path, monkeypatch):
    g = _two_host()
    g["nodes"]["chat2"] = dict(g["nodes"]["chat"], port=9003)
    g["aliases"]["chat"]["node"] = ["chat", "chat2"]
    assert validate_graph.validate(g, check_files=False)[0] == []
    _n, _r, gws, _o, _rg = start_graph.local_topology(g, "h1")
    (name, gw, aliases), = gws
    assert [m["url"] for m in aliases["chat"]["members"]] == ["http://127.0.0.1:9001", "http://127.0.0.1:9003"]
    assert start_graph.needs_router(aliases)
    cfg = start_graph.router_routes(aliases)
    assert cfg["routes"] == {"chat": ["chat-node", "chat2"]}
    monkeypatch.setattr(start_graph, "CACHE", tmp_path)
    argv = start_graph.gateway_command("h1", name, gw, aliases, "/gr")
    assert argv[1].endswith("graph_router.py") and argv[-2:] == ["--port", "8080"]
    import json, graph_router
    compiled = graph_router.compile_config(json.loads(open(argv[2]).read()))
    assert compiled["routes"]["chat"]


def test_remote_member_needs_explicit_opt_in_and_reachable_bind():
    g = _two_host()
    g["aliases"]["far"]["remote"] = True                    # node bound to loopback: still omitted
    assert "far" not in start_graph.local_topology(g, "h1")[2][0][2]
    g["nodes"]["far"]["bind"] = "0.0.0.0"; g["hosts"]["h2"]["addr"] = "10.0.0.2"
    aliases = start_graph.local_topology(g, "h1")[2][0][2]
    assert aliases["far"]["members"][0]["url"] == "http://10.0.0.2:9002" and start_graph.needs_router(aliases)
    del g["aliases"]["far"]["remote"]                       # no consent: omitted again
    assert "far" not in start_graph.local_topology(g, "h1")[2][0][2]


def test_default_gateway_is_graph_router(tmp_path, monkeypatch):
    g = _two_host()
    (name, gw, aliases), = start_graph.local_topology(g, "h1")[2]
    assert start_graph.needs_router(aliases, gw)
    monkeypatch.setattr(start_graph, "CACHE", tmp_path)
    argv = start_graph.gateway_command("h1", name, gw, aliases, "/gr")
    assert argv[1].endswith("graph_router.py") and argv[-2:] == ["--port", "8080"]
    assert "--no-auth" not in argv  # caller auth on by default (per-port instance key)


def test_router_false_opts_out_to_graph_proxy(tmp_path, monkeypatch):
    g = _two_host(); g["gateways"]["gw"]["router"] = False
    assert validate_graph.validate(g, check_files=False)[0] == []
    (name, gw, aliases), = start_graph.local_topology(g, "h1")[2]
    assert not start_graph.needs_router(aliases, gw)
    monkeypatch.setattr(start_graph, "CACHE", tmp_path)
    assert start_graph.gateway_command("h1", name, gw, aliases, "/gr")[:3] == ["node", "/gr", "graph-proxy"]
    g["gateways"]["gw"]["router"] = "yes"
    assert validate_graph.validate(g, check_files=False)[0]


def test_router_false_still_routes_lists_via_graph_router():
    g = _two_host(); g["gateways"]["gw"]["router"] = False
    g["nodes"]["chat2"] = dict(g["nodes"]["chat"], port=9003); g["aliases"]["chat"]["node"] = ["chat", "chat2"]
    (_n, gw, aliases), = start_graph.local_topology(g, "h1")[2]
    assert start_graph.needs_router(aliases, gw)


def test_dry_run_reports_gateway_process(tmp_path):
    import subprocess, yaml
    for flag, via in ((None, "via graph_router (caller auth"), (False, "via graph-proxy")):
        g = _two_host()
        if flag is not None:
            g["gateways"]["gw"]["router"] = flag
        p = tmp_path / "g.yaml"; p.write_text(yaml.safe_dump(g))
        r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "start_graph.py"), "--graph", str(p),
                            "--host", "h1", "--dry-run", "--fleet"], capture_output=True, text=True, cwd=ROOT)
        assert r.returncode == 0, r.stderr
        assert via in r.stdout, r.stdout


def test_dry_run_reports_configured_gateway_bind(tmp_path):
    import subprocess, yaml
    g = _two_host()
    g["gateways"]["gw"]["bind"] = "0.0.0.0"
    p = tmp_path / "g.yaml"; p.write_text(yaml.safe_dump(g))
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "start_graph.py"), "--graph", str(p),
                        "--host", "h1", "--dry-run", "--fleet"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert "gateway gw on 0.0.0.0:8080" in r.stdout, r.stdout
    assert start_graph.gateway_probe_url(g["gateways"]["gw"]) == "http://127.0.0.1:8080/health"
    g["gateways"]["gw"]["bind"] = "10.0.0.8"
    assert start_graph.gateway_probe_url(g["gateways"]["gw"]) == "http://10.0.0.8:8080/health"


def _cascade_graph():
    g = _two_host()
    g["nodes"]["critic"] = dict(g["nodes"]["chat"], port=9003)
    g["aliases"]["critic"] = {"node": "critic", "gateway": "gw"}
    g["agents"]["crit"] = dict(g["agents"]["ag"], aliases={"main": "critic", "auxiliary": "critic"})
    g["councils"] = {"review": {"experimental": True, "mode": "cascade", "agents": ["ag", "crit"]}}
    return g


def test_cascade_council_becomes_a_chain_route():
    """Regression: councils mode cascade validated but start_graph never compiled it into a route."""
    g = _cascade_graph()
    assert validate_graph.validate(g, check_files=False)[0] == []
    (_n, gw, aliases), = start_graph.local_topology(g, "h1")[2]
    assert "review" in aliases, "cascade council has no route on its gateway"
    assert [m["url"] for m in aliases["review"]["chain"]] == ["http://127.0.0.1:9001", "http://127.0.0.1:9003"]
    cfg = start_graph.router_routes(aliases)
    import graph_router
    route = graph_router.compile_config(cfg)["routes"]["review"]
    assert route["type"] == "chain" and [s["node"] for s in route["steps"]] == ["chat-node", "critic-node"]


def test_cascade_council_runs_agents_in_order(tmp_path, monkeypatch):
    """End to end through graph_router: ag's node answers first, its reply feeds crit's node."""
    import json, threading, urllib.request, graph_router
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    def stub(name):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                d = json.dumps({"choices": [{"message": {"role": "assistant",
                               "content": f"{name}({b['messages'][-1]['content']})"}}]}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(d))); self.end_headers(); self.wfile.write(d)
        s = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start(); return s
    a, b = stub("A"), stub("B")
    g = _cascade_graph(); g["nodes"]["chat"]["port"] = a.server_address[1]; g["nodes"]["critic"]["port"] = b.server_address[1]
    import familia_auth
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))  # tool nodes get their own per-port key
    for p in (a.server_address[1], b.server_address[1]):
        familia_auth.load_or_create_key_file(familia_auth.instance_key_file(port=p))
    (_n, _gw, aliases), = start_graph.local_topology(g, "h1")[2]
    srv = graph_router.make_server(graph_router.compile_config(start_graph.router_routes(aliases)), "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions",
                                 json.dumps({"model": "review", "messages": [{"role": "user", "content": "x"}]}).encode(),
                                 {"Content-Type": "application/json"})
    try:
        r = json.loads(urllib.request.urlopen(req, timeout=10).read())
    except urllib.error.HTTPError as e:
        raise AssertionError(e.read().decode())
    assert r["choices"][0]["message"]["content"] == "B(A(x))"
    srv.shutdown(); a.shutdown(); b.shutdown()


def test_cascade_council_refuses_agent_off_gateway():
    g = _cascade_graph(); g["agents"]["crit"]["aliases"] = {"main": "far", "auxiliary": "far"}
    with pytest.raises(start_graph.StartupError, match="council review"):
        start_graph.local_topology(g, "h1")


def test_dry_run_prints_full_command_per_node(tmp_path):
    import subprocess, yaml
    p = tmp_path / "g.yaml"; p.write_text(yaml.safe_dump(_two_host()))
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "start_graph.py"), "--graph", str(p),
                        "--host", "h1", "--dry-run", "--fleet"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    line = next(l for l in r.stdout.splitlines() if l.startswith("familia-graph: node chat: "))
    argv = line.split(": ", 2)[2].split()
    assert argv[0] == "llama-server" and argv[1] == "-m" and "--port" in argv and "-t" in argv


@pytest.mark.parametrize("mode", ["off", "warn", "on"])
def test_memory_usage_safety_option_passes_through_launcher(tmp_path, mode):
    import subprocess, yaml
    p = tmp_path / "g.yaml"
    p.write_text(yaml.safe_dump(_two_host()))
    r = subprocess.run(["sh", os.path.join(ROOT, "start.sh"), "--dry-run", "--graph", str(p),
                        "--host", "h1", "--fleet", "--memory-usage-safety", mode],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert "node chat:" in r.stdout


def test_launch_preflight_checks_the_real_binary(monkeypatch):
    """--launch used to take argv[0] ('-m') as the binary: preflight must look at llama-server itself."""
    g = _two_host()
    monkeypatch.setattr(start_graph.graph_validator, "validate", lambda *a, **k: ([], []))
    monkeypatch.setattr(start_graph.shutil, "which", lambda name: None)
    with pytest.raises(start_graph.StartupError, match=r"runtime for node chat is missing or not executable: .*llama-server$"):
        start_graph.validate_local_nodes(g, "h1", ["chat"], check_files=True)


def test_start_graph_passes_its_graph_to_serve_and_gate(tmp_path, monkeypatch):
    """Regression: --graph X validated X, but serve.sh and the license gate read the fleet graph.yaml."""
    import subprocess as sp
    calls = []
    monkeypatch.setattr(start_graph.subprocess, "run",
                        lambda argv, **kw: calls.append((argv, kw["env"])) or sp.CompletedProcess(argv, 0))
    g = tmp_path / "mine.yaml"
    from pathlib import Path
    env = start_graph._run_gate_and_sync(Path(ROOT), True, g)
    assert env["FAMILIA_GRAPH"] == str(g)
    gates = [a for a, _ in calls if "gate" in a]
    assert len(gates) == 2 and all(a[a.index("--graph") + 1] == str(g) for a in gates)


def test_serve_sh_validates_familia_graph(tmp_path):
    import subprocess, yaml
    g = _two_host(); g["models"]["mchat"]["gguf"] = str(tmp_path / "only-in-this-graph.gguf")
    p = tmp_path / "g.yaml"; p.write_text(yaml.safe_dump(g))
    r = subprocess.run(["sh", os.path.join(ROOT, "scripts", "serve.sh"), "chat"], capture_output=True, text=True,
                       env=dict(os.environ, FAMILIA_GRAPH=str(p), FAMILIA_HOST="h1"), timeout=60)
    assert r.returncode != 0 and "only-in-this-graph.gguf" in r.stdout + r.stderr


def test_single_alias_to_tool_node_carries_its_key(tmp_path, monkeypatch):
    """Regression (live 9931 run): single-node aliases dropped tools, so graph_router sent no key -> 401."""
    import json, threading, urllib.request, graph_router, familia_auth
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    seen = []
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"])); seen.append(self.headers.get("Authorization"))
            raw = json.dumps({"choices": [{"message": {"role": "assistant", "content": "ok"}}]}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    s = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    g = _two_host(); g["nodes"]["chat"]["port"] = s.server_address[1]
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    key = familia_auth.load_or_create_key_file(familia_auth.instance_key_file(port=s.server_address[1]))
    (_n, gw, aliases), = start_graph.local_topology(g, "h1")[2]
    alias = next(a for a, v in aliases.items() if v.get("url", "").endswith(f":{s.server_address[1]}"))
    assert "tools" not in json.dumps(start_graph.graph_proxy_manifest("h1", gw, aliases))
    srv = graph_router.make_server(graph_router.compile_config(start_graph.router_routes(aliases)), "127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/v1/chat/completions",
                                 data=json.dumps({"model": alias, "messages": [{"role": "user", "content": "x"}]}).encode(),
                                 headers={"Content-Type": "application/json"})
    assert urllib.request.urlopen(req, timeout=10).status == 200
    assert seen and seen[0] and seen[0].startswith("Bearer ")


def test_stop_children_stops_the_server_under_serve_sh(tmp_path):
    """Regression (live 9931 run): SIGTERM reached serve.sh only; its llama-server kept the port."""
    import subprocess, time
    pidf = tmp_path / "grandchild.pid"
    child = subprocess.Popen(["sh", "-c", f"sleep 300 & echo $! > {pidf}; wait"], start_new_session=True)
    for _ in range(100):
        if pidf.exists() and pidf.read_text().strip(): break
        time.sleep(0.05)
    gc = int(pidf.read_text())
    start_graph._stop_children([(child, "node x")])
    for _ in range(100):
        try:
            os.kill(gc, 0)
            with open(f"/proc/{gc}/stat") as f:
                if f.read().split()[2] == "Z": break
        except (ProcessLookupError, FileNotFoundError):
            break
        time.sleep(0.05)
    else:
        os.kill(gc, 9)
        pytest.fail("grandchild (the llama-server stand-in) survived _stop_children")


# --- Sentinel N6 / Keel: the reported and probed bind is the one the process uses ---------

def _gw_topology(router, bind):
    g = _two_host()
    g["gateways"]["gw"]["bind"] = bind
    if router is not None:
        g["gateways"]["gw"]["router"] = router
    (_n, gw, aliases), = start_graph.local_topology(g, "h1")[2]
    return gw, aliases


@pytest.mark.parametrize("bind", ["0.0.0.0", "::", "10.0.0.8", "127.0.0.1"])
def test_graph_proxy_gateway_reports_and_probes_loopback_whatever_bind_says(bind):
    gw, aliases = _gw_topology(False, bind)
    assert not start_graph.needs_router(aliases, gw)
    assert start_graph.gateway_bind(gw, aliases) == "127.0.0.1"
    assert start_graph.gateway_probe_url(gw, aliases) == "http://127.0.0.1:8080/health"


@pytest.mark.parametrize("router", [None, True])
def test_router_gateway_reports_the_configured_bind(router):
    gw, aliases = _gw_topology(router, "10.0.0.8")
    assert start_graph.gateway_bind(gw, aliases) == "10.0.0.8"
    assert start_graph.gateway_probe_url(gw, aliases) == "http://10.0.0.8:8080/health"
    gw, aliases = _gw_topology(router, "0.0.0.0")
    assert start_graph.gateway_bind(gw, aliases) == "0.0.0.0"
    assert start_graph.gateway_probe_url(gw, aliases) == "http://127.0.0.1:8080/health"   # wildcard: probe loopback
    gw, aliases = _gw_topology(router, "::")
    assert start_graph.gateway_probe_url(gw, aliases) == "http://127.0.0.1:8080/health"
    gw, aliases = _gw_topology(router, "::1")
    assert start_graph.gateway_probe_url(gw, aliases) == "http://[::1]:8080/health"


def test_chain_or_member_aliases_force_the_router_even_with_router_false():
    g = _two_host()
    g["nodes"]["chat2"] = dict(g["nodes"]["chat"], port=9003)
    g["aliases"]["chat"]["node"] = ["chat", "chat2"]
    g["gateways"]["gw"].update(router=False, bind="10.0.0.8")
    (_n, gw, aliases), = start_graph.local_topology(g, "h1")[2]
    assert start_graph.needs_router(aliases, gw)
    assert start_graph.gateway_bind(gw, aliases) == "10.0.0.8"


def test_dry_run_with_graph_proxy_and_wildcard_bind_does_not_claim_exposure(tmp_path):
    import subprocess, yaml
    g = _two_host()
    g["gateways"]["gw"].update(router=False, bind="0.0.0.0")
    p = tmp_path / "g.yaml"; p.write_text(yaml.safe_dump(g))
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "start_graph.py"), "--graph", str(p),
                        "--host", "h1", "--dry-run", "--fleet"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert "gateway gw on 127.0.0.1:8080 via graph-proxy" in r.stdout, r.stdout
    assert "0.0.0.0:8080" not in r.stdout and "configured bind ignored" in r.stdout


def test_start_graph_prefers_untracked_host_local_sidecar(tmp_path):
    """Proof F1: with the default fleet graph, start uses graph-HOST.local.yaml when present."""
    import shutil
    import subprocess
    from pathlib import Path
    fleet = Path(ROOT) / "graph.yaml"
    tracked = tmp_path / "graph-miryam.yaml"
    local = tmp_path / "graph-miryam.local.yaml"
    shutil.copy(fleet, tracked)
    local.write_text("# sidecar-marker\n" + fleet.read_text(encoding="utf-8"), encoding="utf-8")
    env = dict(os.environ, FAMILIA_GENERATED_DIR=str(tmp_path))
    script = os.path.join(ROOT, "scripts", "start_graph.py")
    r = subprocess.run(
        [sys.executable, script, "--host", "miryam", "--dry-run"],
        cwd=ROOT, capture_output=True, text=True, env=env,
    )
    assert r.returncode == 0, r.stderr
    assert "graph-miryam.local.yaml" in r.stderr
    local.unlink()
    r2 = subprocess.run(
        [sys.executable, script, "--host", "miryam", "--dry-run"],
        cwd=ROOT, capture_output=True, text=True, env=env,
    )
    assert r2.returncode == 0, r2.stderr
    assert "graph-miryam.local.yaml" not in r2.stderr
    assert "graph-miryam.yaml" in r2.stderr



def test_graph_type_selection_order_and_no_hostname(tmp_path):
    st = start_graph.select_graph_type
    b = tmp_path / "b.yaml"; b.write_text("graph_type: small\n")
    assert st(None, {}, binding=tmp_path / "none.yaml") is None          # OS hostname never selects
    assert st(None, {}, binding=b) == "small"
    assert st(None, {"FAMILIA_GRAPH_TYPE": "large"}, binding=b) == "large"
    assert st("minimal", {"FAMILIA_GRAPH_TYPE": "large"}, binding=b) == "minimal"
    with pytest.raises(start_graph.StartupError):
        st("../x", {})


def test_sample_graph_types_validate_and_start_by_type():
    import subprocess
    for t in ("medium", "large"):
        assert os.path.isfile(os.path.join(ROOT, "generated", f"graph-{t}.yaml"))
    for t in ("minimal", "small"):
        g = validate_graph.load(os.path.join(ROOT, "generated", f"graph-{t}.yaml"))
        errs, _ = validate_graph.validate(g, check_files=False)
        assert not errs, (t, errs)
    env = dict(os.environ, FAMILIA_GRAPH_TYPE="minimal")
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "start_graph.py"), "--host", "miryam", "--dry-run"],
                       cwd=ROOT, capture_output=True, text=True, env=env)
    assert "graph-minimal.yaml" in r.stderr and "graph-miryam" not in r.stderr, r.stderr
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "start_graph.py"), "--graph-type", "nope", "--host", "miryam", "--dry-run"],
                       cwd=ROOT, capture_output=True, text=True)
    assert r.returncode != 0 and "unknown graph type" in r.stderr + r.stdout


def test_os_hostname_alone_does_not_load_a_host_named_graph(tmp_path):
    import shutil, subprocess
    from pathlib import Path
    shutil.copy(Path(ROOT) / "graph.yaml", tmp_path / "graph-miryam.yaml")
    env = {k: v for k, v in os.environ.items() if k != "FAMILIA_HOST"}
    env["FAMILIA_GENERATED_DIR"] = str(tmp_path)
    env["XDG_STATE_HOME"] = str(tmp_path)
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "start_graph.py"), "--dry-run"],
                       cwd=ROOT, capture_output=True, text=True, env=env)
    assert "using private topology" not in r.stderr


def test_miryam_small_lfm3_install_has_no_decision_or_embed():
    """Decision and embed nodes were removed. The small LFM3 install is coder, chat, VL, and Omni."""
    g = graph()
    roles = {n.get("role") for n in g["nodes"].values()}
    assert "embed" not in roles and "decision" not in roles
    assert "embed" not in g["aliases"] and "safe-build" not in g["aliases"]
    for name in ("coder", "laptop-chat", "laptop-vision", "laptop-omni"):
        assert g["nodes"][name]["host"] == "miryam"
        assert g["nodes"][name]["status"] == "active"
    # guardian / pentest gating untouched
    assert g["nodes"]["fleet-guardian"]["status"] == "planned"
    nodes, _remote, gateways, omitted, _rg = start_graph.local_topology(g, "miryam")
    assert {"coder", "laptop-chat", "laptop-vision", "laptop-omni"} <= set(nodes)
    assert "embed" not in gateways[0][2]
    assert "safe-build" not in gateways[0][2]
    assert "safe-build" not in {alias for alias, _n, _h in omitted}
    drafts = {sp["target"] for sp in g["speculative"].values() if sp.get("spec_type") == "draft-dflash2"}
    assert {"coder", "laptop-chat"} <= drafts
