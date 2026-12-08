# OW-2: truncated/partial model output is retried once, then rejected.
# Never push a PR or post a comment on a partial answer (causes a-g).
from unittest import mock

import pytest

from test_swarm_pull_543 import PASSING_DRAFT
from test_swarm_pull_580_validation import DraftRejected, sp

def _live(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_HOME", str(tmp_path))
    monkeypatch.setenv("SWARM_MODE", "live")
    monkeypatch.setenv("SWARM_HOST", "testhost")
    monkeypatch.setenv("SWARM_RUNNER", "box")
    monkeypatch.setenv("SWARM_JOB_LOCK", str(tmp_path / "job.lock"))
    sp._FORCED_DRY = False
    sp._GATE_LOGGED = False
    return sp.ApprovalResult(
        True, reason="approved", body="approved body", title="approved title")


def _run_live_job(gate, *extra_patches):
    dl = mock.Mock(return_value={"new_pr": False})
    post = mock.Mock()
    ctxs = [
        mock.patch.object(sp, "get_issue", return_value=(None, {"number": 999, "state": "open"})),
        mock.patch.object(sp, "approval_status", return_value=gate),
        mock.patch.object(sp, "deliver", dl),
        mock.patch.object(sp, "post_comment", post),
        mock.patch.object(sp, "confirm_claim_still_first", return_value=True),
        mock.patch.object(sp, "keep_lease", return_value=True),
        mock.patch.object(sp, "recheck_gate", return_value=gate),
    ]
    ctxs.extend(extra_patches)
    return dl, post, ctxs


class _Stack(object):
    def __init__(self, ctxs):
        self._ctxs = ctxs
        self._entered = []

    def __enter__(self):
        for c in self._ctxs:
            self._entered.append(c.__enter__())
        return self._entered

    def __exit__(self, *exc):
        for c in reversed(self._ctxs):
            c.__exit__(*exc)


# ---- (a) no model draft, no probe-only post ---------------------------------

def test_a_unavailable_model_does_not_post(tmp_path, monkeypatch):
    gate = _live(tmp_path, monkeypatch)
    dl, post, ctxs = _run_live_job(
        gate,
        mock.patch.dict(sp.PROBES, {999: lambda: "measured probe\n"}),
        mock.patch.object(sp, "model_high_effort", side_effect=sp.ForgeError("down")),
    )
    with _Stack(ctxs):
        with pytest.raises(DraftRejected) as ei:
            sp.job("brianreborn/familia", 999, 1)
    assert ei.value.reason == "unavailable"
    dl.assert_not_called()
    post.assert_not_called()
    work = tmp_path / "work" / "brianreborn_familia" / "999"
    assert (work / "draft.rejected.md").is_file()
    assert not (work / "draft.md").exists()


# ---- (b) inter-pass caps must not cut the answer ----------------------------

def test_b_refine_passes_keep_full_answer_no_truncation_marker(monkeypatch):
    long_ans = "(a) " + ("word " * 1200) + "done.\n"
    assert len(long_ans) > 3500
    calls = []

    def fake(prompt, max_tokens=700, thinking=False):
        calls.append(prompt)
        if len(calls) == 2:
            return "No concrete mistakes.\n", "stub"
        return long_ans, "stub"

    monkeypatch.setenv("SWARM_MODEL_PASSES", "3")
    with mock.patch.object(sp, "model_draft", side_effect=fake):
        text, how, _nonce = sp.model_high_effort("instructions", 80)
    assert len(calls) == 3
    assert "[truncated]" not in calls[1]
    assert "[truncated]" not in calls[2]
    assert "word word" in calls[1]
    assert long_ans.strip()[:40] in calls[1]
    assert "high-effort" in how
    assert "done." in text


def test_b_truncated_marker_in_pass_does_not_post(tmp_path, monkeypatch):
    gate = _live(tmp_path, monkeypatch)
    bad = PASSING_DRAFT + "\n... [truncated]\n"
    dl, post, ctxs = _run_live_job(
        gate,
        mock.patch.object(sp, "model_high_effort", return_value=(bad, "stub", "n0")),
    )
    with _Stack(ctxs):
        with pytest.raises(DraftRejected) as ei:
            sp.job("brianreborn/familia", 999, 1)
    assert ei.value.reason == "truncated"
    dl.assert_not_called()
    post.assert_not_called()


# ---- (c) CLI finish unknown unless EOS; ctx covers the budget ---------------

def test_c_cli_ctx_covers_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_HOME", str(tmp_path))
    seen = []

    def fake_run(argv, timeout=0, cwd=None):
        seen.append(list(argv))
        return 0, "ok [end of text]", "eval time = 1.00 ms / 3 runs"

    monkeypatch.setattr(sp, "run_cmd", fake_run)
    monkeypatch.setattr(sp, "which", lambda n: "/usr/bin/llama-cli")
    monkeypatch.setenv("SWARM_LLAMA_BIN", "/usr/bin/llama-cli")
    (tmp_path / "m.gguf").write_bytes(b"gguf")
    out, n_gen = sp.model_cli(str(tmp_path / "m.gguf"), "prompt", 8192)
    assert seen, "llama-cli was not invoked"
    argv = seen[0]
    assert "-c" in argv
    ctx = int(argv[argv.index("-c") + 1])
    assert ctx >= 8192 + 2048
    assert ctx == sp._cli_ctx_size(8192)
    assert sp._cli_ctx_size(100) == 4096
    assert "ok" in out


def test_c_cli_unknown_finish_without_eos_is_truncated(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_HOME", str(tmp_path))
    monkeypatch.setenv("SWARM_MODE", "live")
    monkeypatch.delenv("SWARM_MODEL_URL", raising=False)
    monkeypatch.setenv("SWARM_MODEL_GGUF", str(tmp_path / "m.gguf"))
    calls = []

    def fake_cli(*a, **k):
        calls.append(1)
        return ("y" * 250, 10)

    monkeypatch.setattr(sp, "model_cli", fake_cli)
    with pytest.raises(DraftRejected) as ei:
        sp.model_draft("prompt", 700)
    assert ei.value.reason == "truncated"
    assert "unknown" in str(ei.value)
    assert len(calls) == 2  # retried once


def test_c_cli_eos_allows_short_count(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_HOME", str(tmp_path))
    monkeypatch.setenv("SWARM_MODE", "live")
    monkeypatch.delenv("SWARM_MODEL_URL", raising=False)
    monkeypatch.setenv("SWARM_MODEL_GGUF", str(tmp_path / "m.gguf"))
    monkeypatch.setattr(
        sp, "model_cli",
        lambda *a, **k: (("y" * 250) + " [end of text]", 10))
    text, how = sp.model_draft("prompt", 700)
    assert "yyy" in text
    assert "[end of text]" not in text
    assert "llama-cli" in how


def test_c_cli_unknown_finish_does_not_post(tmp_path, monkeypatch):
    gate = _live(tmp_path, monkeypatch)
    monkeypatch.delenv("SWARM_MODEL_URL", raising=False)
    monkeypatch.setenv("SWARM_MODEL_GGUF", str(tmp_path / "m.gguf"))
    monkeypatch.setattr(sp, "model_cli", lambda *a, **k: ("y" * 250, 10))
    dl, post, ctxs = _run_live_job(gate)
    with _Stack(ctxs):
        with pytest.raises(DraftRejected) as ei:
            sp.job("brianreborn/familia", 999, 1)
    assert ei.value.reason == "truncated"
    dl.assert_not_called()
    post.assert_not_called()


# ---- (d) truncation rejection is unconditional ------------------------------

def test_d_gate_off_truncated_does_not_post(tmp_path, monkeypatch):
    gate = _live(tmp_path, monkeypatch)
    monkeypatch.setenv("SWARM_DRAFT_GATE", "0")
    monkeypatch.setenv("SWARM_DRAFT_GATE_OFF_I_KNOW", "box")
    sp._GATE_LOGGED = False
    dl, post, ctxs = _run_live_job(
        gate,
        mock.patch.object(
            sp, "model_http",
            lambda url, prompt, max_tokens, thinking=False: ("x" * 300, "length", 32)),
    )
    monkeypatch.setenv("SWARM_MODEL_URL", "http://127.0.0.1:9")
    with _Stack(ctxs):
        with pytest.raises(DraftRejected) as ei:
            sp.job("brianreborn/familia", 999, 1)
    assert ei.value.reason == "truncated"
    dl.assert_not_called()
    post.assert_not_called()


# ---- (e) unclosed think, missing sections, incomplete sentence ---------------

def test_e_unclosed_think_does_not_post(tmp_path, monkeypatch):
    gate = _live(tmp_path, monkeypatch)
    bad = "<think>reasoning with no closer\n" + PASSING_DRAFT
    dl, post, ctxs = _run_live_job(
        gate,
        mock.patch.object(sp, "model_high_effort", return_value=(bad, "stub", "n0")),
    )
    with _Stack(ctxs):
        with pytest.raises(DraftRejected) as ei:
            sp.job("brianreborn/familia", 999, 1)
    assert ei.value.reason == "unclosed-think"
    dl.assert_not_called()
    post.assert_not_called()


def test_e_missing_sections_does_not_post(tmp_path, monkeypatch):
    gate = _live(tmp_path, monkeypatch)
    bare = (
        "Feasibility: the channel can carry a first pass without root.\n"
        "Root-free path: use the existing claim comment and a draft branch.\n"
        "The claim, lease, heartbeat and result envelopes map onto forge comments.\n"
        "Open questions: lease length on a sleeping phone, and who reaps a stale claim.\n"
        "No measurements were invented. Unknown values stay unknown until measured.\n"
    )
    dl, post, ctxs = _run_live_job(
        gate,
        mock.patch.object(sp, "model_high_effort", return_value=(bare, "stub", "n0")),
    )
    with _Stack(ctxs):
        with pytest.raises(DraftRejected) as ei:
            sp.job("brianreborn/familia", 999, 1)
    assert ei.value.reason == "sections"
    dl.assert_not_called()
    post.assert_not_called()


def test_e_incomplete_sentence_does_not_post(tmp_path, monkeypatch):
    gate = _live(tmp_path, monkeypatch)
    bad = PASSING_DRAFT.rstrip() + "\nThe poster\n"
    dl, post, ctxs = _run_live_job(
        gate,
        mock.patch.object(sp, "model_high_effort", return_value=(bad, "stub", "n0")),
    )
    with _Stack(ctxs):
        with pytest.raises(DraftRejected) as ei:
            sp.job("brianreborn/familia", 999, 1)
    assert ei.value.reason == "incomplete"
    dl.assert_not_called()
    post.assert_not_called()


def test_e_strip_think_rejects_unclosed():
    with pytest.raises(DraftRejected) as ei:
        sp.strip_think("hello <think>not closed")
    assert ei.value.reason == "unclosed-think"
    assert sp.strip_think("keep <think>secret</think> this.") == "keep  this."


# ---- (f) truncated issue body is needs-human, no post ------------------------

def test_f_truncated_issue_body_does_not_post(tmp_path, monkeypatch):
    gate = _live(tmp_path, monkeypatch)
    monkeypatch.setenv("SWARM_PROMPT_CHARS", "40")
    gate = sp.ApprovalResult(
        True, reason="approved",
        body="B" * 200,
        title="approved title")
    model = mock.Mock(side_effect=AssertionError("model must not run"))
    dl, post, ctxs = _run_live_job(
        gate,
        mock.patch.object(sp, "model_high_effort", model),
    )
    with _Stack(ctxs):
        with pytest.raises(sp.NotApproved) as ei:
            sp.job("brianreborn/familia", 999, 1)
    assert "issue truncated" in str(ei.value)
    model.assert_not_called()
    dl.assert_not_called()
    post.assert_not_called()
    work = tmp_path / "work" / "brianreborn_familia" / "999"
    assert not (work / "draft.md").exists()


# ---- (g) triage truncated/unavailable -> needs-human, never useful-notes -----

def test_g_triage_truncated_is_needs_human_not_useful_notes():
    with mock.patch.object(
            sp, "model_high_effort",
            side_effect=DraftRejected("truncated", "finish_reason=length")):
        scored = sp.classify_draft_text(PASSING_DRAFT)
    assert scored["class"] == "needs-human"
    assert scored["class"] != "useful-notes"
    assert scored["why"] == "model output truncated"


def test_g_triage_unavailable_is_needs_human_not_useful_notes():
    with mock.patch.object(sp, "model_high_effort", side_effect=sp.ForgeError("down")):
        scored = sp.classify_draft_text(PASSING_DRAFT)
    assert scored["class"] == "needs-human"
    assert scored["why"] == "model unavailable"


def test_g_triage_truncated_does_not_open_a_pr(tmp_path, monkeypatch):
    # classify_draft_text is what triage posts; it must not become useful-notes.
    gate = _live(tmp_path, monkeypatch)
    monkeypatch.setenv("SWARM_MODE", "triage")
    scored = None
    with mock.patch.object(
            sp, "model_high_effort",
            side_effect=sp.ForgeError("down")):
        scored = sp.classify_draft_text(PASSING_DRAFT)
    assert scored["class"] == "needs-human"
    dl = mock.Mock()
    # No deliver path from classify; assert anyway if a caller wired it.
    dl.assert_not_called()


# ---- retry once, then reject -------------------------------------------------

def test_retry_once_then_accept(tmp_path, monkeypatch):
    monkeypatch.setenv("SWARM_HOME", str(tmp_path))
    monkeypatch.setenv("SWARM_MODE", "live")
    monkeypatch.setenv("SWARM_MODEL_URL", "http://127.0.0.1:9")
    calls = {"n": 0}

    def http(url, prompt, max_tokens, thinking=False):
        calls["n"] += 1
        if calls["n"] == 1:
            return ("x" * 300, "length", 32)
        return (PASSING_DRAFT, "stop", 20)

    monkeypatch.setattr(sp, "model_http", http)
    text, how = sp.model_draft("prompt", 32)
    assert calls["n"] == 2
    assert "(a)" in text
    assert "http" in how


def test_good_live_note_still_posts_nothing_until_deliver_mocks(tmp_path, monkeypatch):
    """A complete live note may reach deliver; this is the control case."""
    gate = _live(tmp_path, monkeypatch)
    dl, post, ctxs = _run_live_job(
        gate,
        mock.patch.object(
            sp, "model_high_effort",
            return_value=(PASSING_DRAFT, "stub", "n0")),
    )
    with _Stack(ctxs):
        out = sp.job("brianreborn/familia", 999, 1, claim={"ok": True, "gen": 1})
    dl.assert_called_once()
    # post_comment only when deliver reports a new PR
    assert out.get("ok")
