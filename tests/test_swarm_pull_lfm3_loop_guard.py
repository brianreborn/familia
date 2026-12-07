"""LFM3 loop fix: no client sampler overrides, thinking mode, loop guard,
retry-once with DRY, tool-round and token caps."""
import itertools
import json
import os
import time

import pytest

from test_swarm_pull_580_validation import DraftRejected, VARIED_250, sp

SPAN = "the quick brown fox jumps over the lazy dog!"  # 44 chars


_COUNTER = itertools.count()


def _text(n):
    """Filler of n chars that never repeats, within or across calls."""
    out = []
    while sum(len(x) + 1 for x in out) < n:
        out.append("tok%07d" % next(_COUNTER))
    return " ".join(out)[:n]


def _feed_all(text, step=7):
    g = sp.LoopGuard()
    for i in range(0, len(text), step):
        if g.feed(text[i:i + step]):
            return g.tripped
    return ""


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_HOME", str(tmp_path))
    for k in ("SWARM_MODEL_TEMPERATURE", "SWARM_MODEL_TOP_P", "SWARM_MODEL_TOP_K",
              "SWARM_MODEL_MIN_P", "SWARM_MODEL_REPEAT_PENALTY", "SWARM_MODEL_THINK_MODE"):
        monkeypatch.delenv(k, raising=False)


# ---- text-span guard -------------------------------------------------------

def test_span_repeated_three_times_trips():
    text = _text(100) + SPAN + _text(60) + SPAN + _text(60) + SPAN
    assert "repeated 3 times" in _feed_all(text)


def test_span_trips_when_chunks_split_the_span():
    text = (SPAN + " ") * 3
    for step in (1, 3, 40, 500):
        assert _feed_all(text, step), step


def test_near_miss_two_repeats_does_not_trip():
    assert _feed_all(_text(100) + SPAN + _text(80) + SPAN + _text(80)) == ""


def test_near_miss_short_span_does_not_trip():
    short = "qwertyuiopasdfghjklzxcvbnmQWERTYUIOP"  # 36 chars < 40, aperiodic
    # distinct words on both sides so no 40-char window around the span repeats
    pairs = [("alpha", "bravo"), ("charlie", "delta"), ("echo", "foxtrot")]
    text = " ".join("%s %s %s %s" % (_text(30), l, short, r) for l, r in pairs)
    assert _feed_all(text) == ""


def test_three_repeats_outside_window_do_not_trip():
    text = SPAN + _text(1600) + SPAN + _text(1600) + SPAN
    assert _feed_all(text) == ""


def test_whitespace_runs_ignored():
    assert _feed_all(" " * 400 + _text(50)) == ""


def test_overlapping_matches_are_not_three_repeats():
    # one 44-char span, then its own 4-char tail slides: only 1 non-overlapping hit
    assert _feed_all(_text(50) + SPAN + _text(50)) == ""


def test_guard_is_incremental_and_bounded():
    g = sp.LoopGuard()
    big = _text(200000)
    t0 = time.time()
    for i in range(0, len(big), 16):
        assert g.feed(big[i:i + 16]) == ""
    elapsed = time.time() - t0
    assert elapsed < 5.0, elapsed
    # memory stays bounded by the window
    assert len(g._buf) <= sp.LOOP_WINDOW_CHARS + sp.LOOP_SPAN_CHARS
    assert len(g._seen) <= sp.LOOP_WINDOW_CHARS


def test_find_text_loop_one_shot():
    assert sp.find_text_loop((SPAN + "\n") * 4)
    assert sp.find_text_loop(VARIED_250) == ""


# ---- tool call guard -------------------------------------------------------

def test_same_tool_call_third_time_trips_and_arg_order_is_canonical():
    g = sp.ToolCallGuard()
    assert g.check("read", '{"a": 1, "b": 2}') == ""
    assert g.check("read", {"b": 2, "a": 1}) == ""
    assert "repeated 3 times" in g.check("read", '{"b":2,"a":1}')


def test_tool_call_near_misses_do_not_trip():
    g = sp.ToolCallGuard()
    assert g.check("read", {"p": "a"}) == ""
    assert g.check("read", {"p": "a"}) == ""
    assert g.check("read", {"p": "b"}) == ""       # different args resets
    assert g.check("read", {"p": "a"}) == ""
    assert g.check("write", {"p": "a"}) == ""      # different name resets
    assert g.check("read", {"p": "a"}) == ""


# ---- SSE stream ------------------------------------------------------------

def _sse(*chunks, usage=None, finish="stop"):
    lines = []
    for c in chunks:
        lines.append(b"data: " + json.dumps(
            {"choices": [{"delta": c, "finish_reason": None}]}).encode() + b"\n")
    lines.append(b"data: " + json.dumps(
        {"choices": [{"delta": {}, "finish_reason": finish}]}).encode() + b"\n")
    if usage is not None:
        lines.append(b"data: " + json.dumps(
            {"choices": [], "usage": {"completion_tokens": usage}}).encode() + b"\n")
    lines.append(b"data: [DONE]\n")
    return lines


def test_stream_collects_text_finish_and_usage():
    got = sp.consume_chat_stream(_sse({"content": "hello "}, {"content": "world"}, usage=5))
    assert got == ("hello world", "stop", 5)


def test_stream_trips_on_answer_loop_and_stops_reading():
    consumed = []

    def gen():
        for i in range(10000):
            consumed.append(i)
            line = b"data: " + json.dumps(
                {"choices": [{"delta": {"content": SPAN + " "}}]}).encode() + b"\n"
            yield line

    with pytest.raises(sp.LoopDetected):
        sp.consume_chat_stream(gen())
    assert len(consumed) < 10


def test_stream_trips_on_reasoning_loop():
    lines = _sse(*[{"reasoning_content": SPAN + " "}] * 5)
    with pytest.raises(sp.LoopDetected) as ei:
        sp.consume_chat_stream(lines)
    assert "reasoning" in str(ei.value)


def test_stream_ignores_reasoning_in_returned_text():
    got = sp.consume_chat_stream(_sse({"reasoning_content": "hmm"}, {"content": "ok"}))
    assert got[0] == "ok"


# ---- no overrides ----------------------------------------------------------

SAMPLER_KEYS = ("temperature", "top_p", "top_k", "min_p", "repeat_penalty",
                "dry_multiplier", "frequency_penalty", "presence_penalty", "seed")


def test_payload_has_no_sampler_overrides_by_default():
    p = sp.chat_payload("hi", 100, thinking=True)
    for k in SAMPLER_KEYS:
        assert k not in p, k
    assert "chat_template_kwargs" not in p


def test_payload_sends_user_configured_sampler_only(monkeypatch):
    monkeypatch.setenv("SWARM_MODEL_TEMPERATURE", "0.1")
    monkeypatch.setenv("SWARM_MODEL_TOP_K", "50")
    p = sp.chat_payload("hi", 100)
    assert p["temperature"] == 0.1 and p["top_k"] == 50
    assert "top_p" not in p and "min_p" not in p


def test_bad_user_sampler_value_is_ignored(monkeypatch):
    monkeypatch.setenv("SWARM_MODEL_TEMPERATURE", "hot")
    assert "temperature" not in sp.chat_payload("hi", 10)


def test_model_http_body_has_no_temperature(monkeypatch):
    seen = {}

    class R:
        def __enter__(self):
            return iter(_sse({"content": "ok"}))

        def __exit__(self, *a):
            return False

    import urllib.request

    def fake_urlopen(req, timeout=0):
        seen["body"] = json.loads(req.data.decode())
        return R()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    assert sp.model_http("http://127.0.0.1:1", "p", 64, thinking=True)[0] == "ok"
    assert "temperature" not in seen["body"]
    assert "chat_template_kwargs" not in seen["body"]


def test_cli_args_have_no_temp_by_default(monkeypatch):
    assert sp._cli_sampler_args() == []
    monkeypatch.setenv("SWARM_MODEL_TEMPERATURE", "0.2")
    assert sp._cli_sampler_args() == ["--temp", "0.2"]
    assert "--dry-multiplier" in sp._cli_sampler_args(sp.DRY_RETRY_SAMPLER)


# ---- thinking mapping ------------------------------------------------------

def test_think_mode_default_is_server_and_sends_no_lead():
    assert sp.think_mode() == "server"
    assert sp._think_lead(True) == ""


def test_think_mode_on_and_off(monkeypatch):
    monkeypatch.setenv("SWARM_MODEL_THINK_MODE", "on")
    assert sp.chat_payload("p", 9, thinking=True)["chat_template_kwargs"] == {"enable_thinking": True}
    assert "chat_template_kwargs" not in sp.chat_payload("p", 9, thinking=False)
    assert "Think step by step" in sp._think_lead(True)
    monkeypatch.setenv("SWARM_MODEL_THINK_MODE", "off")
    assert sp.chat_payload("p", 9, thinking=True)["chat_template_kwargs"] == {"enable_thinking": False}
    assert sp._think_lead(True) == ""
    monkeypatch.setenv("SWARM_MODEL_THINK_MODE", "bogus")
    assert sp.think_mode() == "server"


# ---- retry once with DRY ---------------------------------------------------

def _use_http(monkeypatch):
    monkeypatch.setenv("SWARM_MODEL_URL", "http://127.0.0.1:9")
    monkeypatch.delenv("SWARM_MODEL_GGUF", raising=False)


def test_loop_retries_once_with_dry_then_succeeds(monkeypatch):
    _use_http(monkeypatch)
    calls = []

    def http(url, prompt, max_tokens, thinking=False, sampler=None):
        calls.append(sampler)
        if sampler is None:
            raise sp.LoopDetected("span", text="x")
        return VARIED_250, "stop", 40

    monkeypatch.setattr(sp, "model_http", http)
    text, _how = sp.model_draft("p", 700)
    assert "w049" in text
    assert calls == [None, sp.DRY_RETRY_SAMPLER]


def test_loop_twice_fails_cleanly_after_exactly_one_retry(monkeypatch):
    _use_http(monkeypatch)
    calls = []

    def http(url, prompt, max_tokens, thinking=False, sampler=None):
        calls.append(sampler)
        raise sp.LoopDetected("span", text="x")

    monkeypatch.setattr(sp, "model_http", http)
    with pytest.raises(DraftRejected) as ei:
        sp.model_draft("p", 700)
    assert ei.value.reason == "loop"
    assert len(calls) == 2


def test_loop_is_not_swallowed_by_cli_fallback(monkeypatch):
    _use_http(monkeypatch)
    monkeypatch.setenv("SWARM_MODEL_GGUF", "/nonexistent/m.gguf")
    cli = []
    monkeypatch.setattr(sp, "model_cli", lambda *a, **k: cli.append(1) or (VARIED_250, 40))

    def http(url, prompt, max_tokens, thinking=False, sampler=None):
        raise sp.LoopDetected("span")

    monkeypatch.setattr(sp, "model_http", http)
    with pytest.raises(DraftRejected):
        sp.model_draft("p", 700)
    assert cli == []


def test_cli_loop_detected_after_the_fact_and_retried(monkeypatch):
    monkeypatch.delenv("SWARM_MODEL_URL", raising=False)
    monkeypatch.setenv("SWARM_MODEL_GGUF", "/x/m.gguf")
    seen = []

    def cli(gguf, prompt, max_tokens, sampler=None):
        seen.append(sampler)
        if sampler is None:
            return (SPAN + " ") * 5, 100
        return VARIED_250 + " [end of text]", 40

    monkeypatch.setattr(sp, "model_cli", cli)
    text, _how = sp.model_draft("p", 700)
    assert "w049" in text
    assert seen == [None, sp.DRY_RETRY_SAMPLER]


def test_ordinary_http_call_shape_has_no_sampler_kw(monkeypatch):
    """Without a loop the call matches the old model_http signature."""
    _use_http(monkeypatch)
    monkeypatch.setattr(
        sp, "model_http",
        lambda url, prompt, max_tokens, thinking=False: (VARIED_250, "stop", 40))
    assert "w000" in sp.model_draft("p", 700)[0]


# ---- tool loop caps --------------------------------------------------------

def _call(name, args, i=0):
    return {"id": "c%d" % i, "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)}}


def test_caps_are_8_rounds_and_2048_tokens():
    assert sp.TOOL_MAX_ROUNDS == 8 and sp.TOOL_MAX_TOKENS == 2048


def test_tool_loop_returns_final_answer():
    seq = [{"content": "", "tool_calls": [_call("a", {"n": 1})]},
           {"content": "done", "tool_calls": []}]
    out = sp.run_tool_loop(lambda m, t, mt, s: seq.pop(0), lambda n, a: "r", [{"role": "user", "content": "x"}])
    assert out == "done"


def test_tool_rounds_capped_at_eight_even_if_caller_asks_more():
    n = {"chat": 0}

    def chat(m, t, mt, s):
        n["chat"] += 1
        return {"content": "", "tool_calls": [_call("step", {"i": n["chat"]})]}  # distinct each time

    with pytest.raises(sp.ToolLoopError):
        sp.run_tool_loop(chat, lambda n_, a: "r", [], max_rounds=50)
    assert n["chat"] == 8


def test_tool_max_tokens_clamped_to_2048():
    seen = []

    def chat(m, t, mt, s):
        seen.append(mt)
        return {"content": "ok", "tool_calls": []}

    sp.run_tool_loop(chat, lambda *a: "", [], max_tokens=8192)
    sp.run_tool_loop(chat, lambda *a: "", [], max_tokens=512)
    assert seen == [2048, 512]


def test_tool_loop_repeat_retries_once_with_dry_without_executing_third_call():
    executed, samplers = [], []

    def chat(m, t, mt, s):
        samplers.append(s)
        if s is None:
            return {"content": "", "tool_calls": [_call("same", {"k": 1})]}
        return {"content": "recovered", "tool_calls": []}

    out = sp.run_tool_loop(chat, lambda n, a: executed.append(n) or "r", [])
    assert out == "recovered"
    assert executed == ["same", "same"]          # the third identical call never ran
    assert samplers[-1] == sp.DRY_RETRY_SAMPLER


def test_tool_loop_repeat_after_retry_fails_cleanly():
    executed = []

    def chat(m, t, mt, s):
        return {"content": "", "tool_calls": [_call("same", {"k": 1})]}

    with pytest.raises(sp.LoopDetected):
        sp.run_tool_loop(chat, lambda n, a: executed.append(n) or "r", [])
    assert len(executed) <= 4


def test_tool_loop_text_loop_retries_once():
    n = {"i": 0}

    def chat(m, t, mt, s):
        n["i"] += 1
        if s is None:
            raise sp.LoopDetected("span")
        return {"content": "fine", "tool_calls": []}

    assert sp.run_tool_loop(chat, lambda *a: "", []) == "fine"
    assert n["i"] == 2


# ---- before/after fixture ---------------------------------------------------

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "lfm3_loop")


def _fx(name):
    with open(os.path.join(FIX, name)) as f:
        return f.read()


def test_fixture_request_before_vs_after():
    before = json.loads(_fx("request_before.json"))
    after = json.loads(_fx("request_after.json"))
    # before: client forced the sampler and thinking
    assert before["temperature"] == 0.3
    assert before["chat_template_kwargs"] == {"enable_thinking": True}
    # after: the request now built by swarm-pull matches the fixture exactly
    got = sp.chat_payload("PROMPT", 1200, thinking=True)
    assert got == after
    assert "temperature" not in got and "chat_template_kwargs" not in got


def test_fixture_looping_stream_is_cut_early():
    lines = _fx("stream_loop.sse").splitlines()
    n_total = len(lines)
    read = []

    def gen():
        for ln in lines:
            read.append(ln)
            yield ln

    with pytest.raises(sp.LoopDetected):
        sp.consume_chat_stream(gen())
    # before: nothing stopped the stream, all n_total chunks were read (until max_tokens)
    assert len(read) < 10 < n_total
