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


def test_5b_qwen35_coder_gets_shift_flags_by_default():
    g = _graph()
    assert g["models"][g["nodes"]["coder"]["model"]]["arch"] == "qwen35"
    assert vg.context_shift_argv(g, "coder") == ["--context-shift", "--keep", "512", "--cache-reuse", "256"]


def test_5c_every_non_embedding_node_gets_flags_embeddings_do_not():
    g = _graph()
    for name, x in g["nodes"].items():
        a = vg.context_shift_argv(g, name)
        assert (a == []) if x.get("embeddings") else (a[:1] == ["--context-shift"] and "--cache-reuse" in a), name


def test_5d_fit_context_uses_tokenize_before_chars_estimate(monkeypatch):
    import graph_router as R
    node = {"name": "n", "context_tokens": 600}
    body = {"max_tokens": 100, "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "x" * 1000}]}
    calls = []
    monkeypatch.setattr(R, "_node_tokens", lambda n, t: (calls.append(t), 900)[1])   # token-dense text
    with pytest.raises(R.Overflow):          # old main returned the body unchanged on the chars/3 estimate
        R._fit_context(node, body)
    assert calls


def test_7b_non_context_4xx_is_not_relayed_as_is(monkeypatch, tmp_path):
    import escalation_proxy as EP
    from test_escalation_proxy import mock_raw, post_status
    monkeypatch.setenv("FAMILIA_API_KEY", "test-instance-key")
    monkeypatch.setattr(EP, "STATE", str(tmp_path)); monkeypatch.setattr(EP, "PENDING", str(tmp_path / "p.json"))
    port = mock_raw("light", [], body_bytes=b'{"error":{"code":429,"message":"slow down"}}', status=429)
    g = {"hosts": {"h": {}}, "aliases": {}, "nodes": {"light": {"host": "h", "port": port, "model": "smollm2"}}}
    esc = EP.Escalator(g, "light", [], "h", consent={}); srv = EP.serve(esc); p = srv.server_address[1]
    try:
        import urllib.request, urllib.error
        req = urllib.request.Request(f"http://127.0.0.1:{p}/v1/chat/completions", method="POST",
            data=json.dumps({"messages": [{"role": "user", "content": "hi"}]}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer test-instance-key"})
        try: urllib.request.urlopen(req, timeout=10); st = 200
        except urllib.error.HTTPError as e: st = e.code
        assert st != 429
    finally:
        srv.shutdown()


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
