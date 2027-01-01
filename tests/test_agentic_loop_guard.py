"""Router agent loop + loop guard (scripts/loop_guard.py via scripts/tool_loop.py):
retry once with DRY, then a clean 502; tool-round cap 8; tool max_tokens 2048."""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from test_agentic_tool_loop import agent_doc, call, keyfile, msg, nodes, reply, serve  # noqa: F401,E402
import tool_loop as tl  # noqa: E402
import loop_guard as lg  # noqa: E402

SPAN = "I should check the same file listing again before I answer."


def _dry(chat):
    return any(k in chat for k in lg.DRY_RETRY_SAMPLER)


def test_cap_is_eight_rounds():
    assert tl.MAX_ITERATIONS_CAP == 8 == lg.MAX_TOOL_ROUNDS
    assert tl.parse_config("n", {"allow": ["a"], "max_iterations": 8})["max_iterations"] == 8
    with pytest.raises(ValueError):
        tl.parse_config("n", {"allow": ["a"], "max_iterations": 9})


def test_tool_rounds_ask_for_at_most_2048_tokens_final_keeps_client_cap(nodes, keyfile):
    n = nodes([reply(None, [call("read_file", {"path": "a"})]), reply("done")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder", max_tokens=8192)
    assert st == 200 and h["X-Familia-Tool-Loop"] == "final"
    assert [c["max_tokens"] for c in n.chats] == [2048, 2048]


def test_tool_rounds_default_to_2048_when_client_sends_none(nodes, keyfile):
    n = nodes([reply("done")])
    serve(agent_doc(n, keyfile))("coder")
    assert n.chats[0]["max_tokens"] == 2048


def test_small_client_cap_is_kept(nodes, keyfile):
    n = nodes([reply("done")])
    serve(agent_doc(n, keyfile))("coder", max_tokens=300)
    assert n.chats[0]["max_tokens"] == 300


def test_final_call_after_round_cap_keeps_client_max_tokens(nodes, keyfile):
    n = nodes([reply(None, [call("read_file", {"path": "p%d" % i})]) for i in range(1, 4)])
    st, h, raw = serve(agent_doc(n, keyfile, max_iterations=2))("coder", max_tokens=4096)
    assert h["X-Familia-Tool-Loop"] == "capped"
    assert [c["max_tokens"] for c in n.chats] == [2048, 2048, 4096]


def test_normal_run_sends_no_dry_and_no_sampler(nodes, keyfile):
    n = nodes([reply(None, [call("read_file", {"path": "a"})]), reply("done")])
    serve(agent_doc(n, keyfile))("coder")
    for c in n.chats:
        assert not _dry(c) and "temperature" not in c


def test_same_tool_call_third_time_retries_once_with_dry_and_never_runs(nodes, keyfile):
    same = reply(None, [call("read_file", {"path": "x"})])
    n = nodes([same, same, same, reply("recovered")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 200 and msg(raw)["content"] == "recovered"
    assert len(n.tool_posts) == 2                      # the 3rd identical call was not run
    assert [_dry(c) for c in n.chats] == [False, False, False, True]


def test_same_tool_call_loop_twice_fails_cleanly(nodes, keyfile):
    same = reply(None, [call("read_file", {"path": "x"})])
    n = nodes([same])                                   # always the same call
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 502 and h["X-Familia-Tool-Loop"] == "loop"
    err = json.loads(raw)["error"]
    assert err["type"] == "loop_detected" and "loop" in err["message"]
    assert len(n.tool_posts) == 2
    assert sum(_dry(c) for c in n.chats) == 1           # exactly one retry


def test_text_loop_retries_once_with_dry_then_succeeds(nodes, keyfile):
    n = nodes([reply((SPAN + " ") * 5), reply("fine")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 200 and msg(raw)["content"] == "fine"
    assert [_dry(c) for c in n.chats] == [False, True]


def test_reasoning_loop_is_caught(nodes, keyfile):
    looping = reply("answer")
    looping["choices"][0]["message"]["reasoning_content"] = (SPAN + " ") * 5
    n = nodes([looping, reply("fine")])
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 200 and msg(raw)["content"] == "fine"
    assert len(n.chats) == 2 and _dry(n.chats[1])


def test_text_loop_twice_fails_cleanly_with_no_partial(nodes, keyfile):
    n = nodes([reply((SPAN + " ") * 5)])
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 502 and h["X-Familia-Tool-Loop"] == "loop"
    assert SPAN not in raw.decode()
    assert len(n.chats) == 2


def test_retry_budget_is_one_per_request(nodes, keyfile):
    same = reply(None, [call("read_file", {"path": "x"})])
    other = reply(None, [call("read_file", {"path": "y"})])
    # first loop recovers with the retry; a later text loop must fail without a second retry
    n = nodes([same, same, same, other, reply((SPAN + " ") * 5)])
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 502 and h["X-Familia-Tool-Loop"] == "loop"
    assert sum(_dry(c) for c in n.chats) == 1
    assert len(n.chats) == 5


def test_near_miss_two_identical_calls_then_a_different_one(nodes, keyfile):
    a = reply(None, [call("read_file", {"path": "a"})])
    b = reply(None, [call("read_file", {"path": "b"})])
    n = nodes([a, a, b, a, a, reply("done")])
    st, h, raw = serve(agent_doc(n, keyfile, max_iterations=8))("coder")
    assert st == 200 and msg(raw)["content"] == "done"
    assert not any(_dry(c) for c in n.chats)
    assert len(n.tool_posts) == 5


def test_near_miss_text_with_two_repeats_is_fine(nodes, keyfile):
    text = SPAN + " alpha " + SPAN + " bravo and then some more varied words follow here"
    n = nodes([reply(text)])
    st, h, raw = serve(agent_doc(n, keyfile))("coder")
    assert st == 200 and msg(raw)["content"] == text and len(n.chats) == 1


def test_loop_text_in_the_final_capped_call_is_guarded(nodes, keyfile):
    calls = [reply(None, [call("read_file", {"path": "p%d" % i})]) for i in range(1, 3)]
    n = nodes(calls + [reply((SPAN + " ") * 5), reply("fine")])
    st, h, raw = serve(agent_doc(n, keyfile, max_iterations=2))("coder")
    assert st == 200 and msg(raw)["content"] == "fine" and h["X-Familia-Tool-Loop"] == "capped"
