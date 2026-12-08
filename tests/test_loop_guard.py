"""scripts/loop_guard.py: text-span and tool-call loop detection."""
import itertools
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import loop_guard as lg

VARIED_250 = " ".join("w%03d" % i for i in range(50))

SPAN = "the quick brown fox jumps over the lazy dog!"  # 44 chars


_COUNTER = itertools.count()


def _text(n):
    """Filler of n chars that never repeats, within or across calls."""
    out = []
    while sum(len(x) + 1 for x in out) < n:
        out.append("tok%07d" % next(_COUNTER))
    return " ".join(out)[:n]


def _feed_all(text, step=7):
    g = lg.LoopGuard()
    for i in range(0, len(text), step):
        if g.feed(text[i:i + step]):
            return g.tripped
    return ""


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
    g = lg.LoopGuard()
    big = _text(200000)
    t0 = time.time()
    for i in range(0, len(big), 16):
        assert g.feed(big[i:i + 16]) == ""
    elapsed = time.time() - t0
    assert elapsed < 5.0, elapsed
    # memory stays bounded by the window
    assert len(g._buf) <= lg.WINDOW_CHARS + lg.SPAN_CHARS
    assert len(g._seen) <= lg.WINDOW_CHARS


def test_find_text_loop_one_shot():
    assert lg.find_text_loop((SPAN + "\n") * 4)
    assert lg.find_text_loop(VARIED_250) == ""


# ---- tool call guard -------------------------------------------------------

def test_same_tool_call_third_time_trips_and_arg_order_is_canonical():
    g = lg.ToolCallGuard()
    assert g.check("read", '{"a": 1, "b": 2}') == ""
    assert g.check("read", {"b": 2, "a": 1}) == ""
    assert "repeated 3 times" in g.check("read", '{"b":2,"a":1}')


def test_tool_call_near_misses_do_not_trip():
    g = lg.ToolCallGuard()
    assert g.check("read", {"p": "a"}) == ""
    assert g.check("read", {"p": "a"}) == ""
    assert g.check("read", {"p": "b"}) == ""       # different args resets
    assert g.check("read", {"p": "a"}) == ""
    assert g.check("write", {"p": "a"}) == ""      # different name resets
    assert g.check("read", {"p": "a"}) == ""


def test_reply_loop_checks_content_reasoning_and_calls():
    g = lg.ToolCallGuard()
    assert lg.reply_loop({"content": VARIED_250}, g) == ""
    assert lg.reply_loop({"content": (SPAN + "\n") * 4}, g)
    assert lg.reply_loop({"reasoning_content": (SPAN + "\n") * 4}, g).startswith("reasoning: ")
    call = {"function": {"name": "read", "arguments": "{}"}}
    assert lg.reply_loop({"tool_calls": [call]}, g) == ""
    assert lg.reply_loop({"tool_calls": [call, call]}, g)   # 2nd + 3rd in a row
    assert lg.reply_loop(None, g) == ""
    # text-only mode ignores tool calls
    assert lg.reply_loop({"tool_calls": [call] * 5}, None) == ""


def test_tool_guard_snapshot_restore():
    g = lg.ToolCallGuard()
    g.check("a", {})
    snap = g.snapshot()
    g.check("a", {})
    g.restore(snap)
    assert g.check("a", {}) == ""      # back to the 2nd identical call, not the 3rd


def test_constants():
    assert lg.MAX_TOOL_ROUNDS == 8 and lg.TOOL_MAX_TOKENS == 2048
    assert lg.WINDOW_CHARS == 1500 and lg.SPAN_CHARS == 40 and lg.SPAN_REPEATS == 3
    assert lg.DRY_RETRY_SAMPLER["dry_multiplier"] > 0
