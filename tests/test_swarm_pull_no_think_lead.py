"""Review and triage drafts carry no think lead, and a stray think tag
drops the draft (box measurement 2026-12-08: the lead made small models
reason aloud in content and echo the prompt; thinking off left a lone
</think> in the answer)."""
import pytest

from test_swarm_pull_580_validation import sp


def test_no_think_lead_in_any_pass(monkeypatch):
    prompts = []

    def fake_draft(prompt, max_tokens=700, thinking=False):
        prompts.append(prompt)
        return "path/a.py line 3: the bound check is off by one; fix the compare.\n", "fake"

    monkeypatch.setattr(sp, "model_draft", fake_draft)
    monkeypatch.setattr(sp, "_reject_truncated", lambda *a, **k: None)
    monkeypatch.setattr(sp, "_check_step", lambda *a, **k: None)
    sp.model_high_effort("Review the fenced diff.", untrusted="+x = 1\n", kind="DIFF", effort="high")
    assert len(prompts) == 3
    for p in prompts:
        assert "think step by step" not in p.lower()
        assert "<think>" not in p.lower()
    assert sp._think_lead(True) == "" and sp._think_lead(False) == ""


@pytest.mark.parametrize("text", [
    "</think>\nThe check overflows.",
    "The check overflows.</think>",
    "reasoning here </THINK> answer",
    "<think/> answer",
])
def test_stray_think_tag_rejects_the_draft(text):
    with pytest.raises(sp.DraftRejected) as e:
        sp.strip_think(text)
    assert e.value.reason == "stray-think"


def test_closed_think_block_is_still_dropped():
    assert sp.strip_think("<think>a</think>\nThe answer.") == "The answer."


def test_unclosed_think_still_rejected():
    with pytest.raises(sp.DraftRejected) as e:
        sp.strip_think("<think>still going")
    assert e.value.reason == "unclosed-think"
