"""Oversized input is read in chunks (map/reduce on the same node) instead of being cut or refused;
an explicit exceed_context_size_error 400 (with a reason) only when chunking is impossible."""
import json, os, sys, threading, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import graph_router as gr
import context_chunker as cc


class Node:
    """llama-server stand-in: /tokenize counts words. A chunk read (system = a chunker prompt)
    answers `note` (or `echo` repeats its input); the final call answers 'final' (SSE when streaming)."""
    def __init__(s, mode="note", map_status=200):
        s.maps, s.finals, me = [], [], s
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
                msgs = b["messages"]
                if msgs and msgs[0]["role"] == "system" and msgs[0]["content"] in (cc.MAP_SYSTEM, cc.REDUCE_SYSTEM, cc.CARRY_SYSTEM):
                    me.maps.append(b)
                    if map_status != 200:
                        return self._send(map_status, {"error": {"message": "boom"}})
                    txt = "note" if mode == "note" else msgs[1]["content"] + " " + msgs[1]["content"]
                    return self._send(200, {"choices": [{"message": {"role": "assistant", "content": txt}}]})
                me.finals.append(b)
                if b.get("stream"):
                    return self._send(200, None, "text/event-stream",
                                      b'data: {"choices":[{"delta":{"content":"final"}}]}\n\ndata: [DONE]\n\n')
                self._send(200, {"choices": [{"message": {"role": "assistant", "content": "final"}}]})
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
            r = urllib.request.urlopen(req, timeout=20); return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()
    return post


def words(n, w="w"): return " ".join(f"{w}{i}" for i in range(n))
def ntok(text): return len(text.split())


def test_oversized_user_message_is_read_in_chunks_not_refused(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 1000}}})
    big = "QUESTION-START " + words(5000) + " QUESTION-END"
    st, h, raw = post("n", [{"role": "system", "content": "be brief"}, {"role": "user", "content": big}], max_tokens=200)
    assert st == 200, raw
    assert len(node.maps) >= 5 and len(node.finals) == 1
    for m in node.maps:                                   # every chunk read fits the window, carries no tools
        assert ntok(" ".join(x["content"] for x in m["messages"])) + m["max_tokens"] <= 1000
        assert m["stream"] is False and m["cache_prompt"] is False and "tools" not in m
    final = node.finals[0]["messages"]
    assert final[0]["content"] == "be brief"
    body = final[-1]["content"]
    assert body.startswith("QUESTION-START") and "QUESTION-END" in body and "read in" in body and "note" in body
    assert ntok(" ".join(m["content"] for m in final)) < 1000
    assert "read user message" in h["X-Familia-Context-Warning"]
    # every part of the original reached a chunk read (nothing silently cut)
    seen = " ".join(m["messages"][1]["content"] for m in node.maps)
    assert all(f"w{i} " in seen + " " for i in range(0, 5000, 97))


def test_streaming_final_answer_still_streams(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 1000}}})
    st, h, raw = post("n", [{"role": "user", "content": words(3000)}], stream=True)
    assert st == 200 and h["Content-Type"] == "text/event-stream" and b"final" in raw
    assert node.finals[0]["stream"] is True and all(m["stream"] is False for m in node.maps)


def test_history_leaving_the_window_is_summarized_into_a_carry(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 800}}})
    msgs = [{"role": "system", "content": "SYSTEM rules"}]
    for i in range(80):
        if i % 10 == 0:
            msgs.append({"role": "assistant", "content": "", "tool_calls": [{"id": f"c{i}", "type": "function", "function": {"name": "t", "arguments": "{}"}}]})
            msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": "result " + words(10)})
        msgs.append({"role": "user", "content": f"u{i} " + words(20)})
        msgs.append({"role": "assistant", "content": f"a{i} " + words(20)})
    msgs.append({"role": "user", "content": "LAST question"})
    st, h, raw = post("n", msgs, max_tokens=64)
    assert st == 200, raw
    sent = node.finals[-1]["messages"]
    assert sent[0]["content"].startswith("SYSTEM rules") and "[Summary of" in sent[0]["content"]
    assert sent[-1]["content"] == "LAST question" and len(sent) < len(msgs)
    assert "carried a summary" in h["X-Familia-Context-Warning"]
    assert any(m["messages"][0]["content"] == cc.CARRY_SYSTEM for m in node.maps)
    assert "u0 " in " ".join(m["messages"][1]["content"] for m in node.maps)   # the oldest turn was read
    for i, m in enumerate(sent):
        if m["role"] == "tool":
            j = i - 1
            while sent[j]["role"] == "tool": j -= 1
            assert sent[j].get("tool_calls"), "orphan tool message"


def test_oversized_tool_output_is_read_in_chunks_not_middle_cut(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 1000}}})
    msgs = [{"role": "user", "content": "summarize the log"},
            {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "t", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "c1", "content": "BEGIN " + words(4000) + " END"}]
    st, h, raw = post("n", msgs, max_tokens=100)
    assert st == 200, raw
    tool = node.finals[-1]["messages"][-1]["content"]
    assert tool.startswith("[familia: tool output of") and "/*" not in tool
    assert "read tool message" in h["X-Familia-Context-Warning"]
    assert "summarize the log" in node.maps[0]["messages"][1]["content"]   # the task rides along


def test_fitting_request_makes_no_extra_calls(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 1000}}})
    st, h, _ = post("n", [{"role": "user", "content": words(100)}], max_tokens=100)
    assert st == 200 and not node.maps and "X-Familia-Context-Warning" not in h


def _refused(raw, reason):
    e = json.loads(raw)["error"]
    assert e["code"] == "exceed_context_size_error" and e["reason"] == reason, e
    return e


def test_window_too_small_to_chunk_is_explicit_400(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 100}}})
    st, h, raw = post("n", [{"role": "user", "content": words(500)}])
    assert st == 400
    assert json.loads(raw)["error"]["reason"] in ("window_too_small", "system_too_large")
    assert not node.finals and not node.maps


def test_non_text_oversized_content_is_explicit_400(nodes):
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 1000}}})
    parts = [{"type": "text", "text": words(3000)}, {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}]
    st, h, raw = post("n", [{"role": "user", "content": parts}])
    assert st == 400
    _refused(raw, "not_text")
    assert not node.finals and not node.maps


def test_call_cap_is_checked_before_any_chunk_read(nodes, monkeypatch):
    monkeypatch.setattr(cc, "MAX_CALLS", 2)
    node = nodes()
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 1000}}})
    st, h, raw = post("n", [{"role": "user", "content": words(5000)}], stream=True)
    assert st == 400 and h["Content-Type"] == "text/event-stream"
    _refused(raw.decode().split("\n\n")[0][len("data: "):], "max_calls")
    assert not node.maps and not node.finals


def test_notes_that_stop_shrinking_are_explicit_400(nodes):
    node = nodes(mode="echo")
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 1000}}})
    st, h, raw = post("n", [{"role": "user", "content": words(3000)}])
    assert st == 400
    _refused(raw, "no_convergence")
    assert not node.finals


def test_tool_output_falls_back_to_main_cut_when_chunk_reads_fail(nodes):
    node = nodes(map_status=500)
    post = serve({"nodes": {"n": {"url": node.url, "context_tokens": 1000}}})
    msgs = [{"role": "user", "content": "summarize"}, {"role": "tool", "content": "BEGIN " + words(4000) + " END"}]
    st, h, raw = post("n", msgs, max_tokens=100)
    assert st == 200, raw
    tool = node.finals[-1]["messages"][-1]["content"]
    assert "/*" in tool and tool.startswith("BEGIN") and tool.endswith("END")
    w = h["X-Familia-Context-Warning"]
    assert w.startswith("tool output truncated") and "tool output not chunked (chunk_read_failed)" in w


@pytest.mark.parametrize("how", ["env", "node"])
def test_chunking_can_be_turned_off(nodes, monkeypatch, how):
    node = nodes()
    spec = {"url": node.url, "context_tokens": 1000}
    if how == "env":
        monkeypatch.setenv("FAMILIA_ROUTER_CHUNKING", "0")
    else:
        spec["chunking"] = False
    post = serve({"nodes": {"n": spec}})
    st, h, raw = post("n", [{"role": "user", "content": words(3000)}])
    assert st == 400 and "reason" not in json.loads(raw)["error"] and not node.maps


def test_chunking_flag_must_be_boolean():
    with pytest.raises(gr.ConfigError):
        gr.compile_config({"nodes": {"n": {"url": "http://127.0.0.1:9", "chunking": "yes"}}})


def test_split_keeps_every_character_and_respects_the_budget():
    plan = cc._Plan({"name": "n"}, ntok, lambda m, k: "", 1000)
    text = "\n\n".join(words(37) for _ in range(60)) + " " + "x" * 50
    pieces = plan.split(text, 120)
    assert "".join(pieces) == text and all(ntok(p) <= 120 for p in pieces) and len(pieces) > 1
