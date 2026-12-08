"""Agentic tool loop (scripts/tool_loop.py) through graph_router: a node configured with
agent_loop really runs tools (model -> tool_calls -> /tools -> result -> model ... -> answer).

Stub model + stub Server Tools on loopback with a Bearer key from a temp key file. No real
model, no network beyond loopback, no real key."""
import json, os, sys, threading, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import graph_router as gr
import tool_loop as tl

KEY = "test-key-for-agentic-loop"


def _defn(name, typ="server"):
    return {"tool": name, "type": typ, "definition": {"type": "function", "function": {
        "name": name, "description": "d " + name,
        "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}}


def call(name, args, cid="c1"):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}


def reply(content=None, calls=None):
    m = {"role": "assistant", "content": content}
    if calls: m["tool_calls"] = calls
    return {"id": "x1", "model": "m", "choices": [{"index": 0, "message": m, "finish_reason": "tool_calls" if calls else "stop"}]}


class Node:
    """Stub llama-server: scripted chat replies, GET/POST /tools behind a Bearer key."""
    def __init__(s, script, tools=None, tool_status=200, tools_down=False):
        s.script, s.chats, s.tool_posts, s.tool_gets = list(script), [], [], 0
        s.tools = tools if tools is not None else [_defn("read_file"), _defn("write_file"),
                                                   _defn("exec_shell_command"), _defn("remote_mcp", "mcp")]
        s.tool_status, s.tools_down = tool_status, tools_down
        me = s
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            def _auth(self):
                ok = self.headers.get("Authorization") == "Bearer " + KEY
                if not ok: self._send(401, {"error": {"message": "bad key"}})
                return ok
            def do_GET(self):
                if self.path != "/tools" or not self._auth(): return
                me.tool_gets += 1
                if me.tools_down: return self._send(500, {"error": "down"})
                self._send(200, me.tools)
            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])) or b"{}")
                if self.path == "/tools":
                    if not self._auth(): return
                    me.tool_posts.append(b)
                    if me.tool_status != 200: return self._send(me.tool_status, {"error": "secret upstream body"})
                    if b["tool"] == "read_file":
                        return self._send(200, {"plain_text_response": "contents of " + b["params"].get("path", "?")})
                    return self._send(200, {"error": "boom"})
                if self.path == "/tokenize": return self._send(404, {})
                me.chats.append(b)
                out = me.script.pop(0) if len(me.script) > 1 else me.script[0]
                self._send(200, out)
        s.srv = ThreadingHTTPServer(("127.0.0.1", 0), H); s.srv.daemon_threads = True
        s.url = f"http://127.0.0.1:{s.srv.server_address[1]}"
        threading.Thread(target=s.srv.serve_forever, daemon=True).start()
    def close(s): s.srv.shutdown(); s.srv.server_close()


@pytest.fixture
def keyfile(tmp_path):
    p = tmp_path / "api-keys"; p.write_text(KEY + "\n"); os.chmod(p, 0o600); return str(p)


@pytest.fixture
def nodes():
    made = []
    def mk(*a, **k):
        n = Node(*a, **k); made.append(n); return n
    yield mk
    for n in made: n.close()


def serve(doc):
    srv = gr.make_server(gr.compile_config(doc), "127.0.0.1", 0); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    def post(model, text="hi", **extra):
        body = {"model": model, "messages": [{"role": "user", "content": text}], **extra}
        req = urllib.request.Request(base + "/v1/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            r = urllib.request.urlopen(req, timeout=15); return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()
    return post


def agent_doc(n, keyfile, **loop):
    return {"nodes": {"coder": {"url": n.url, "key_file": keyfile,
                                "agent_loop": {"allow": ["read_file", "write_file", "remote_mcp"], **loop}}}}


def msg(raw): return json.loads(raw)["choices"][0]["message"]


# --- not configured: nothing runs ---------------------------------------------------------------
def test_unconfigured_tools_node_passes_tool_calls_through_and_runs_nothing(nodes, keyfile):
    n = nodes([reply(None, [call("read_file", {"path": "a"})])])
    post = serve({"nodes": {"coder": {"url": n.url, "tools": True, "key_file": keyfile}}})
    st, h, raw = post("coder")
    assert st == 200 and msg(raw)["tool_calls"][0]["function"]["name"] == "read_file"
    assert n.tool_gets == 0 and n.tool_posts == [] and "tools" not in n.chats[0]
    assert "X-Familia-Tool-Loop" not in h


# --- the round trip -------------------------------------------------------------------------------
def test_tool_call_round_trip_to_final_answer(nodes, keyfile):
    n = nodes([reply(None, [call("read_file", {"path": "notes.txt", "cwd": "/"}, "abc")]), reply("done: read it")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder", "read notes")
    assert st == 200 and msg(raw)["content"] == "done: read it"
    assert h["X-Familia-Tool-Loop"] == "final" and h["X-Familia-Tool-Iterations"] == "2" and h["X-Familia-Tool-Calls"] == "1"
    offered = sorted(t["function"]["name"] for t in n.chats[0]["tools"])
    assert offered == ["read_file", "write_file"]          # allow ∩ listed type=server; mcp/unlisted never offered
    assert n.tool_posts == [{"tool": "read_file", "params": {"path": "notes.txt"}}]   # runtime-only cwd stripped
    second = n.chats[1]["messages"]
    assert second[-2]["role"] == "assistant" and second[-2]["tool_calls"][0]["id"] == "abc"
    assert second[-1] == {"role": "tool", "tool_call_id": "abc", "content": "contents of notes.txt"}
    assert all(c["stream"] is False for c in n.chats)


def test_streaming_client_gets_sse_final_answer(nodes, keyfile):
    n = nodes([reply(None, [call("read_file", {"path": "a"})]), reply("streamed final")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder", stream=True)
    assert st == 200 and h["Content-Type"].startswith("text/event-stream") and h["X-Familia-Tool-Loop"] == "final"
    events = [l[6:] for l in raw.decode().split("\n") if l.startswith("data: ")]
    assert events[-1] == "[DONE]"
    assert json.loads(events[0])["choices"][0]["delta"]["content"] == "streamed final"
    assert all(c["stream"] is False for c in n.chats)


# --- bounded ------------------------------------------------------------------------------------
def test_max_iterations_cap_then_one_final_call_without_tools(nodes, keyfile):
    n = nodes([reply(None, [call("read_file", {"path": "loop"})])])     # always asks for a tool
    st, h, raw = serve(agent_doc(n, keyfile, max_iterations=2))("coder")
    assert st == 200 and h["X-Familia-Tool-Loop"] == "capped" and h["X-Familia-Tool-Iterations"] == "3"
    assert len(n.chats) == 3 and len(n.tool_posts) == 2
    assert "tools" in n.chats[1] and "tools" not in n.chats[2] and "tool_choice" not in n.chats[2]


def test_too_many_calls_in_one_turn_are_answered_not_run(nodes, keyfile):
    many = [call("read_file", {"path": str(i)}, f"c{i}") for i in range(tl.MAX_CALLS_PER_TURN + 2)]
    n = nodes([reply(None, many), reply("ok")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 200 and len(n.tool_posts) == tl.MAX_CALLS_PER_TURN
    tool_msgs = [m for m in n.chats[1]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == len(many) and tool_msgs[-1]["content"].startswith("error: more than")


# --- errors are fed back ------------------------------------------------------------------------
@pytest.mark.parametrize("bad_call,expect", [
    (call("exec_shell_command", {"command": "id"}), "is not permitted"),   # listed by node, not allowed
    (call("remote_mcp", {}), "is not permitted"),                          # allowed, but not a server tool
    (call("no_such_tool", {}), "is not permitted"),
    (call("read_file", "{not json"), "not valid JSON"),
    (call("read_file", "[1,2]"), "must be a JSON object"),
    (call("write_file", {"path": "x"}), "error: "),                        # tool answers {"error": ...}
])
def test_tool_errors_are_fed_back_to_the_model(nodes, keyfile, bad_call, expect):
    n = nodes([reply(None, [bad_call]), reply("recovered")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 200 and msg(raw)["content"] == "recovered"
    fed = n.chats[1]["messages"][-1]
    assert fed["role"] == "tool" and expect in fed["content"]
    run_names = [p["tool"] for p in n.tool_posts]
    assert "exec_shell_command" not in run_names and "remote_mcp" not in run_names and "no_such_tool" not in run_names


def test_tool_http_error_fed_back_without_upstream_body(nodes, keyfile):
    n = nodes([reply(None, [call("read_file", {"path": "a"})]), reply("ok")], tool_status=500)
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    fed = n.chats[1]["messages"][-1]["content"]
    assert st == 200 and "HTTP 500" in fed and "secret upstream body" not in fed


def test_long_tool_result_is_clipped(nodes, keyfile):
    n = nodes([reply(None, [call("read_file", {"path": "z" * 5000})]), reply("ok")])
    serve(agent_doc(n, keyfile, result_chars=300))("coder")
    fed = n.chats[1]["messages"][-1]["content"]
    assert len(fed) <= 300 and "truncated" in fed


def test_tools_endpoint_down_answers_without_tools(nodes, keyfile):
    n = nodes([reply("plain answer")], tools_down=True)
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 200 and msg(raw)["content"] == "plain answer" and h["X-Familia-Tool-Loop"] == "tools-unavailable"
    assert "tools" not in n.chats[0] and n.tool_posts == []


def test_no_allowed_tool_listed_answers_without_tools(nodes, keyfile):
    n = nodes([reply("plain")], tools=[_defn("exec_shell_command")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 200 and h["X-Familia-Tool-Loop"] == "no-tools" and "tools" not in n.chats[0]


# --- client-managed loops pass through ------------------------------------------------------------
def test_client_supplied_tools_pass_through(nodes, keyfile):
    n = nodes([reply(None, [call("client_tool", {})])])
    client_tools = [{"type": "function", "function": {"name": "client_tool", "parameters": {"type": "object"}}}]
    st, h, raw = serve(agent_doc(n, keyfile))("coder", tools=client_tools)
    assert st == 200 and msg(raw)["tool_calls"][0]["function"]["name"] == "client_tool"
    assert n.chats[0]["tools"] == client_tools and n.tool_gets == 0 and n.tool_posts == []


def test_tool_choice_none_passes_through(nodes, keyfile):
    n = nodes([reply("no tools please")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder", tool_choice="none")
    assert st == 200 and n.tool_gets == 0 and "X-Familia-Tool-Loop" not in h


def test_router_classifier_never_gets_tools(nodes, keyfile):
    clf = nodes([reply("code")])
    coder = nodes([reply("final")])
    doc = {"nodes": {"clf": {"url": clf.url, "key_file": keyfile, "agent_loop": {"allow": ["read_file"]}},
                     "coder": {"url": coder.url, "key_file": keyfile, "agent_loop": {"allow": ["read_file"]}}},
           "routes": {"auto": {"router": "clf", "routes": {"code": "coder"}}}}
    st, h, raw = serve(doc)("auto", "write a function")
    assert st == 200 and h["X-Familia-Route-Label"] == "code"
    assert "tools" not in clf.chats[0] and clf.tool_gets == 0
    assert "tools" in coder.chats[0]


def test_node_lost_mid_loop_is_502_not_a_rerun(monkeypatch):
    cfg = gr.compile_config({"nodes": {"a": {"url": "http://127.0.0.1:9", "key_file": "/nonexistent",
                                             "agent_loop": {"allow": ["read_file"]}}}})
    class API:
        posts = []
        def list_tools(self): return [{"name": "read_file", "inputSchema": {"type": "object"}}]
        def call_tool(self, name, args): API.posts.append(name); return {"content": [{"type": "text", "text": "ok"}]}
    seq = iter([(200, {}, json.dumps(reply(None, [call("read_file", {})])).encode())])
    def fake_call(node, path, body, stream_to=None):
        try: return next(seq)
        except StopIteration: raise gr.Down("gone")
    monkeypatch.setattr(gr, "call_node", fake_call)
    monkeypatch.setattr(gr, "_tools_api", lambda n: API())
    with pytest.raises(gr.RouteError) as e:
        gr.Router(cfg).run("a", "/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}]}, [])
    assert e.value.status == 502 and API.posts == ["read_file"]


def test_node_down_before_first_reply_still_falls_back(monkeypatch):
    cfg = gr.compile_config({"nodes": {"a": {"url": "http://127.0.0.1:9", "key_file": "/k", "agent_loop": {"allow": ["read_file"]}},
                                       "b": {"url": "http://127.0.0.1:10"}},
                             "routes": {"r": ["a", "b"]}})
    class API:
        def list_tools(self): return [{"name": "read_file"}]
    def fake_call(node, path, body, stream_to=None):
        if node["name"] == "a": raise gr.Down("a down")
        return 200, {}, json.dumps(reply("from b")).encode()
    monkeypatch.setattr(gr, "call_node", fake_call)
    monkeypatch.setattr(gr, "_tools_api", lambda n: API())
    st, h, raw, who = gr.Router(cfg).route("r", "/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}]}, [])
    assert st == 200 and who == "b"


# --- config is fail-closed ------------------------------------------------------------------------
@pytest.mark.parametrize("loop,why", [
    ({"allow": "all"}, "'all' is refused"),
    ({"allow": ["read_file", "all"]}, "'all' is refused"),
    ({"allow": []}, "non-empty list"),
    ({}, "non-empty list"),
    ("yes", "must be a map"),
    ({"allow": ["read file"]}, "invalid tool name"),
    ({"allow": ["read_file"], "max_iterations": 0}, "max_iterations"),
    ({"allow": ["read_file"], "max_iterations": tl.MAX_ITERATIONS_CAP + 1}, "max_iterations"),
    ({"allow": ["read_file"], "max_iterations": True}, "max_iterations"),
    ({"allow": ["read_file"], "result_chars": 10}, "result_chars"),
    ({"allow": ["read_file"], "exec": True}, "unknown keys"),
])
def test_bad_agent_loop_config_refused(loop, why):
    with pytest.raises(gr.ConfigError, match=why):
        gr.compile_config({"nodes": {"a": {"url": "http://127.0.0.1:9", "agent_loop": loop}}})


def test_agent_loop_refused_on_remote_and_embedding_nodes():
    with pytest.raises(gr.ConfigError, match="loopback chat node"):
        gr.compile_config({"nodes": {"a": {"url": "http://192.0.2.10:9", "remote": True, "agent_loop": {"allow": ["read_file"]}}}})
    with pytest.raises(gr.ConfigError, match="loopback chat node"):
        gr.compile_config({"nodes": {"a": {"url": "http://127.0.0.1:9", "kind": "embedding", "agent_loop": {"allow": ["read_file"]}}}})


def test_agent_loop_defaults_and_absent():
    cfg = gr.compile_config({"nodes": {"a": {"url": "http://127.0.0.1:9", "agent_loop": {"allow": ["b", "a", "a"]}},
                                       "p": "http://127.0.0.1:10"}})
    assert cfg["nodes"]["a"]["agent_loop"] == {"allow": ["a", "b"], "max_iterations": tl.DEFAULT_MAX_ITERATIONS,
                                               "result_chars": tl.DEFAULT_RESULT_CHARS}
    assert cfg["nodes"]["a"]["tools"] is True
    assert cfg["nodes"]["p"]["agent_loop"] is None and cfg["nodes"]["p"]["tools"] is False


# --- unit -----------------------------------------------------------------------------------------
def test_to_sse_shapes_and_bad_input():
    out = tl.to_sse(json.dumps(reply("hi")).encode()).decode()
    ev = [l[6:] for l in out.split("\n") if l.startswith("data: ")]
    assert json.loads(ev[0])["object"] == "chat.completion.chunk" and json.loads(ev[1])["choices"][0]["finish_reason"] == "stop"
    assert ev[-1] == "[DONE]"
    assert tl.to_sse(b"not json").endswith(b"data: [DONE]\n\n")


def test_execute_never_raises():
    class Boom:
        def call_tool(self, n, a): raise ValueError("secret detail")
    out = tl.execute(call("read_file", {}), {"read_file"}, Boom(), 100)
    assert out == "error: tool 'read_file' failed (ValueError)"
    assert "not permitted" in tl.execute({"function": None}, {"read_file"}, Boom(), 100)
    assert "not permitted" in tl.execute("garbage", {"read_file"}, Boom(), 100)


def test_wants_loop():
    cfg = {"allow": ["a"], "max_iterations": 1, "result_chars": 300}
    assert tl.wants_loop(cfg, {"messages": []})
    assert not tl.wants_loop(None, {"messages": []})
    assert not tl.wants_loop(cfg, {"tools": [{}]}) and not tl.wants_loop(cfg, {"functions": [{}]})
    assert not tl.wants_loop(cfg, {"tool_choice": "none"})
