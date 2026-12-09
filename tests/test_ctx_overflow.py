"""Context overflow (P0): oversized requests are fitted, clamped, retried on a larger node and
errors are SSE-framed for stream:true; agent nodes get --context-shift --keep and --cache-reuse."""
import json, os, sys, threading, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import graph_router as gr
import validate_graph as vg

ROOT = os.path.join(os.path.dirname(__file__), "..")
OVERFLOW = {"error": {"code": 400, "type": "exceed_context_size_error", "message": "request exceeds the available context size",
                      "n_prompt_tokens": 9999, "n_ctx": 64}}


class Node:
    """llama-server stand-in: /tokenize counts words; chat answers 'ok' or a fixed status/body."""
    def __init__(s, status=200, body=None):
        s.seen, me = [], s
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def _send(self, st, obj, ctype="application/json", raw=None):
                raw = raw if raw is not None else json.dumps(obj).encode()
                self.send_response(st); self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
            def do_POST(self):
                b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/tokenize":
                    return self._send(200, {"tokens": [0] * len(b["content"].split())})
                me.seen.append(b)
                if status != 200:
                    return self._send(status, body if body is not None else {"error": "x"})
                if b.get("stream"):
                    return self._send(200, None, "text/event-stream",
                                      b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')
                self._send(200, {"choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}}]})
        s.srv = ThreadingHTTPServer(("127.0.0.1", 0), H); s.srv.daemon_threads = True
        s.url = f"http://127.0.0.1:{s.srv.server_address[1]}"
        threading.Thread(target=s.srv.serve_forever, daemon=True).start()
    def close(s): s.srv.shutdown(); s.srv.server_close()


@pytest.fixture
def nodes():
    made = []
    def mk(*a, **k):
        n = Node(*a, **k); made.append(n); return n
    yield mk
    for n in made: n.close()


def serve(doc):
    cfg = gr.compile_config(doc)
    srv = gr.make_server(cfg, "127.0.0.1", 0); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    def post(model, messages, **extra):
        req = urllib.request.Request(base + "/v1/chat/completions",
                                     json.dumps({"model": model, "messages": messages, **extra}).encode(),
                                     {"Content-Type": "application/json"})
        try:
            r = urllib.request.urlopen(req, timeout=10); return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()
    post.srv = srv
    return post


def words(n): return " ".join(["w"] * n)


def test_1_long_history_is_windowed_not_rejected(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 600}}})
    msgs = [{"role": "system", "content": "SYSTEM " + words(10)}]
    for i in range(200):
        if i % 10 == 0:
            msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "t", "arguments": "{}"}}]})
            msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": "result " + words(10)})
        msgs.append({"role": "user", "content": f"u{i} " + words(20)})
        msgs.append({"role": "assistant", "content": f"a{i} " + words(20)})
    msgs.append({"role": "user", "content": "LAST " + words(10)})
    st, h, raw = post("n", msgs, max_tokens=64)
    assert st == 200, raw
    sent = node.seen[-1]["messages"]
    assert len(sent) < len(msgs)
    assert sent[0]["content"].startswith("SYSTEM") and sent[-1]["content"].startswith("LAST")
    assert "dropped" in h["X-Familia-Context-Warning"]
    for i, m in enumerate(sent):                       # a tool reply never loses its tool_call
        if m["role"] == "tool":
            j = i - 1
            while sent[j]["role"] == "tool": j -= 1
            assert sent[j].get("tool_calls"), "orphan tool message"


def test_2_unfittable_last_turn_is_structured_400_and_sse_when_streaming(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 100}}})
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": words(500)}]
    st, h, raw = post("n", msgs)
    e = json.loads(raw)["error"]
    assert st == 400 and e["code"] == "exceed_context_size_error" and e["n_ctx"] == 100
    st, h, raw = post("n", msgs, stream=True)
    assert st == 400 and h["Content-Type"] == "text/event-stream"
    text = raw.decode()
    assert text.startswith("data: {") and text.rstrip().endswith("data: [DONE]")
    assert json.loads(text.split("\n\n")[0][6:])["error"]["code"] == "exceed_context_size_error"
    assert not node.seen                                # refused before reaching the node


def test_3_max_tokens_is_clamped_not_rejected(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 200}}})
    st, h, raw = post("n", [{"role": "user", "content": words(150)}], max_tokens=1500)
    assert st == 200, raw
    mt = node.seen[-1]["max_tokens"]
    assert 16 <= mt <= 200 - 150 and "max_tokens clamped" in h["X-Familia-Context-Warning"]


@pytest.mark.parametrize("stream", [False, True])
def test_4_overflow_is_not_resent_to_another_node_but_503_still_skips(nodes, stream):
    # Cross-model fallback needs a KV handoff (#319/#536): an overflow is an error, not a re-prefill.
    small, big = nodes(400, OVERFLOW), nodes()
    post = serve({"nodes": {"small": small.url, "big": big.url}, "routes": {"r": ["small", "big"]}})
    st, h, raw = post("r", [{"role": "user", "content": "hi"}], stream=stream)
    assert st == 400 and not big.seen and "exceed_context_size_error" in raw.decode()
    assert (h["Content-Type"] == "text/event-stream") == stream
    down, big2 = nodes(503, {"error": "loading"}), nodes()
    post = serve({"nodes": {"down": down.url, "big": big2.url}, "routes": {"r": ["down", "big"]}})
    st, h, _ = post("r", [{"role": "user", "content": "hi"}], stream=stream)
    assert st == 200 and h["X-Familia-Node"] == "big"


def _graph():
    return vg.load(os.path.join(ROOT, "graph.yaml"))


def test_5_agent_node_gets_context_shift_keep_and_cache_reuse():
    g = _graph()
    g["models"][g["nodes"]["coder"]["model"]]["arch"] = "llama"      # a shiftable KV
    a = vg.context_shift_argv(g, "coder")
    assert a == ["--context-shift", "--keep", "512", "--cache-reuse", "256"]
    g["nodes"]["coder"]["context_shift"] = 1024
    assert vg.context_shift_argv(g, "coder")[:3] == ["--context-shift", "--keep", "1024"]
    g["nodes"]["coder"]["context_shift"] = False
    assert vg.context_shift_argv(g, "coder") == []


def test_5b_non_shiftable_arch_still_gets_flags_with_a_logged_warning(capsys):
    """F1: qwen35/hybrid agents get the shift flags by default (llama.cpp accepts and disables them for a
    KV that cannot shift); a warning names the router window as the fallback for that arch only."""
    g = _graph()
    assert g["models"][g["nodes"]["coder"]["model"]]["arch"] == "qwen35"
    assert vg.context_shift_argv(g, "coder") == ["--context-shift", "--keep", "512", "--cache-reuse", "256"]
    assert "cannot shift" in capsys.readouterr().err
    g["nodes"]["coder"]["context_shift"] = 2048                      # override honored on hybrid too
    assert vg.context_shift_argv(g, "coder")[:3] == ["--context-shift", "--keep", "2048"]
    capsys.readouterr()
    g["nodes"]["coder"]["context_shift"] = False                     # and off is off
    assert vg.context_shift_argv(g, "coder") == []
    g["nodes"]["coder"]["context_shift"] = None
    g["models"][g["nodes"]["coder"]["model"]]["arch"] = "llama"
    assert vg.context_shift_argv(g, "coder")[0] == "--context-shift"
    assert "cannot shift" not in capsys.readouterr().err


def test_5b2_qwen4exp_gets_no_default_shift_flags_but_honors_an_explicit_one():
    g = _graph()
    g["models"][g["nodes"]["coder"]["model"]]["arch"] = "qwen4exp"
    g["nodes"]["coder"]["context_shift"] = None
    assert vg.context_shift_argv(g, "coder") == []
    g["nodes"]["coder"]["context_shift"] = 1024
    assert vg.context_shift_argv(g, "coder")[:3] == ["--context-shift", "--keep", "1024"]


def test_5c_every_non_embedding_node_gets_flags_embeddings_do_not():
    g = _graph()
    for name, x in g["nodes"].items():
        got = vg.context_shift_argv(g, name)
        assert got == ([] if x.get("embeddings") else ["--context-shift", "--keep", "512", "--cache-reuse", "256"]), name


def test_7_proxy_relays_upstream_400_as_sse_when_streaming(monkeypatch, tmp_path):
    import escalation_proxy as EP
    from test_escalation_proxy import mock_raw, post_status
    monkeypatch.setenv("FAMILIA_API_KEY", "test-instance-key")
    monkeypatch.setattr(EP, "STATE", str(tmp_path)); monkeypatch.setattr(EP, "PENDING", str(tmp_path / "p.json"))
    port = mock_raw("light", [], body_bytes=json.dumps(OVERFLOW).encode(), status=400)
    g = {"hosts": {"h": {}}, "aliases": {}, "nodes": {"light": {"host": "h", "port": port, "model": "smollm2"}}}
    esc = EP.Escalator(g, "light", [], "h", consent={}); srv = EP.serve(esc); p = srv.server_address[1]
    try:
        def go(stream):
            try:
                r = urllib.request.urlopen(urllib.request.Request(
                    f"http://127.0.0.1:{p}/v1/chat/completions", headers={"Content-Type": "application/json"},
                    data=json.dumps({"model": "x", "stream": stream, "messages": [{"role": "user", "content": "hi"}]}).encode()))
                return r.status, r.headers["Content-Type"], r.read().decode()
            except urllib.error.HTTPError as e:
                return e.code, e.headers["Content-Type"], e.read().decode()
        st, ct, body = go(True)
        assert st == 400 and ct == "text/event-stream" and body.rstrip().endswith("data: [DONE]")
        assert "exceed_context_size_error" in body
        st, ct, body = go(False)
        assert st == 400 and ct == "application/json" and json.loads(body)["error"]["type"] == "exceed_context_size_error"
    finally:
        srv.shutdown()


# ---- F2: /tokenize is always consulted when reachable; the fallback estimate is conservative ----

def _tok_node(url, limit):
    host, port = url.split("//")[1].split(":")
    return {"name": "n", "host": host, "port": int(port), "context_tokens": limit}


def test_f2_tokenize_is_consulted_even_when_chars_estimate_says_it_fits(nodes):
    node = nodes()                     # stub counts one token per space-separated word
    dense = " ".join(["a"] * 300)      # ~600 chars: chars/3 says ~200 tokens, the real count is 300
    body = {"max_tokens": 100, "messages": [{"role": "system", "content": "s"},
                                            {"role": "user", "content": dense},
                                            {"role": "assistant", "content": dense},
                                            {"role": "user", "content": "go"}]}
    out = gr._fit_context(_tok_node(node.url, 700), body)    # real prompt ~610 > 700-100
    assert len(out["messages"]) < 4 and "dropped" in out["_familia_context_warning"]


def test_f2_fallback_estimate_is_conservative_for_cjk_when_tokenize_is_down():
    node = {"name": "n", "host": "127.0.0.1", "port": 1, "context_tokens": 500}   # nothing listens
    cjk = "\u6f22" * 300              # 300 chars = 900 UTF-8 bytes; chars/3 = 100, bytes/2 = 450
    body = {"max_tokens": 100, "messages": [{"role": "user", "content": cjk}, {"role": "assistant", "content": cjk},
                                            {"role": "user", "content": "go"}]}
    out = gr._fit_context(node, body)
    assert len(out["messages"]) < 3 and "dropped" in out["_familia_context_warning"]
    assert gr._prompt_tokens({"messages": [{"role": "user", "content": cjk}]}) >= 450


# ---- F3: escalation proxy retries/escalates on context-size 4xx, relays other 4xx unchanged ----

def _proxy(monkeypatch, tmp_path, heavy_status, heavy_body, light_status=200, light_body=None):
    import escalation_proxy as EP
    from test_escalation_proxy import mock_raw
    monkeypatch.setenv("FAMILIA_API_KEY", "test-instance-key")
    monkeypatch.setattr(EP, "STATE", str(tmp_path)); monkeypatch.setattr(EP, "PENDING", str(tmp_path / "p.json"))
    seen = []
    ph = mock_raw("heavy", seen, body_bytes=json.dumps(heavy_body).encode(), status=heavy_status)
    pl = mock_raw("light", seen, body_bytes=None if light_body is None else json.dumps(light_body).encode(), status=light_status)
    g = {"hosts": {"h": {}}, "aliases": {},
         "nodes": {"light": {"host": "h", "port": pl, "model": "smollm2"}, "heavy": {"host": "h", "port": ph, "model": "q"}}}
    esc = EP.Escalator(g, "light", [], "h", consent={}); esc.current = "heavy"
    srv = EP.serve(esc)
    return esc, srv, srv.server_address[1], seen


def _post(p, stream=False):
    try:
        r = urllib.request.urlopen(urllib.request.Request(
            f"http://127.0.0.1:{p}/v1/chat/completions", headers={"Content-Type": "application/json"},
            data=json.dumps({"model": "x", "stream": stream, "messages": [{"role": "user", "content": "hi"}]}).encode()))
        return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


CTX_ERRORS = [
    (400, OVERFLOW),
    (400, {"error": {"code": "context_length_exceeded", "message": "This model's maximum context length is 8192 tokens"}}),
    (400, {"error": {"message": "the request exceeds the available context size of 4096 tokens"}}),
    (413, {"error": {"type": "exceed_context_size_error", "message": "too big"}}),
]


@pytest.mark.parametrize("status,err", CTX_ERRORS)
def test_f3_context_size_4xx_on_the_big_node_retries_on_the_fallback(monkeypatch, tmp_path, status, err):
    esc, srv, p, seen = _proxy(monkeypatch, tmp_path, status, err)
    try:
        st, body = _post(p)
        assert st == 200 and "ok" in body and "heavy failed; back on light" in body, body
        assert [n for n, _ in seen] == ["heavy", "light"] and esc.current == "light"
    finally:
        srv.shutdown()


@pytest.mark.parametrize("status,err", [
    (400, {"error": {"message": "invalid JSON: bad tool schema"}}),
    (401, {"error": {"message": "Invalid API key"}}),
    (404, {"error": {"message": "model not found"}}),
    (429, {"error": {"message": "slow down"}}),
])
def test_f3_other_4xx_are_relayed_unchanged_without_retry(monkeypatch, tmp_path, status, err):
    esc, srv, p, seen = _proxy(monkeypatch, tmp_path, status, err)
    try:
        st, body = _post(p)
        assert st == status and json.loads(body) == err
        assert [n for n, _ in seen] == ["heavy"] and esc.current == "heavy"   # no retry, no fallback
    finally:
        srv.shutdown()


def test_f3_fallback_that_also_overflows_relays_the_4xx_not_a_502(monkeypatch, tmp_path):
    esc, srv, p, seen = _proxy(monkeypatch, tmp_path, 400, OVERFLOW, light_status=400, light_body=OVERFLOW)
    try:
        st, body = _post(p, stream=True)
        assert st == 400 and "exceed_context_size_error" in body and body.rstrip().endswith("data: [DONE]")
        assert [n for n, _ in seen] == ["heavy", "light"]
    finally:
        srv.shutdown()


def test_f3_context_size_4xx_on_the_light_node_with_nowhere_to_go_is_relayed(monkeypatch, tmp_path):
    esc, srv, p, seen = _proxy(monkeypatch, tmp_path, 200, None, light_status=400, light_body=OVERFLOW)
    esc.current = "light"
    try:
        st, body = _post(p)
        assert st == 400 and json.loads(body)["error"]["type"] == "exceed_context_size_error"
        assert esc.sig.transport_failures == 1
    finally:
        srv.shutdown()
