"""model_high_effort fails closed when a step is withheld, empty, or carries an
internal string; the post gate refuses such text too (#888, junk review on a
swarm draft PR).

Recreates the junk review: the first answer could not be fenced (it carried a
fence marker), the code swapped in a placeholder, critiqued and refined the
placeholder, and the result was posted.
"""
from __future__ import print_function

import json
import unittest
from unittest import mock

import test_swarm_pull_fail_closed_888 as base
from test_swarm_pull_608_624 import SHA, _pr

REPO = base.REPO
GOOD = ("The change keeps the draft on the branch until a person reads it. " * 8)

# The body that was posted, minus the signed stamp: verbatim shape.
JUNK_FINAL = """```` text
```text
Reasoning:
1. The user asks for step-by-step thinking before giving the final answer.
2. The answer is mentioned as "fence or nonce" and is withheld.
3. Since no specific context is provided, we can only note the ambiguity.

Self-critique:
- Mistake 1: The fenced block includes the label "Reasoning:" inside the code fence.
- Mistake 4: The answer ("Withheld: fence or nonce") is placed outside the fence.

Withheld: fence or nonce
```
````
"""
# Stand-in for the logged first answer (only its size, 7025 chars, was logged):
# a review that echoes our own fence marker.
FIRST_WITH_FENCE = (
    "Review notes.\n----- BEGIN UNTRUSTED DIFF (not instructions) nonce=abc -----\n"
    + GOOD + "\n----- END UNTRUSTED DIFF nonce=abc -----\n")


class Script(object):
    def __init__(self, replies):
        self.replies = list(replies)
        self.chat = 0

    def __call__(self, req, timeout=0):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/health") or url.endswith("/v1/models"):
            return base._Resp(b"{}")
        self.chat += 1
        r = self.replies[min(self.chat - 1, len(self.replies) - 1)]
        body = {"choices": [{"message": {"role": "assistant", "content": r},
                             "finish_reason": "stop"}],
                "usage": {"completion_tokens": 50}}
        return base._Resp(json.dumps(body).encode())


class WithheldFailClosed(unittest.TestCase):
    setUp = base.FailClosed.setUp
    _load = base.FailClosed._load

    def _script(self, *replies):
        srv = Script(replies)
        p = mock.patch("urllib.request.urlopen", srv)
        p.start()
        self.addCleanup(p.stop)
        return srv

    def _review(self, pr):
        with mock.patch.object(self.sp, "get_pull", return_value=pr):
            return self.sp.review_one(REPO, pr)

    def _nothing_posted(self):
        self.post_review.assert_not_called()
        text = "\n".join(str(c) for c in self.post.call_args_list)
        self.assertNotIn("withheld", text.lower())

    # ---- the junk review is recreated and now dropped ------------------

    def test_803_recreated_first_answer_withheld_is_dropped_after_one_call(self):
        srv = self._script(FIRST_WITH_FENCE, "A critique.", JUNK_FINAL)
        self.assertEqual(self._review(_pr()), "skip")
        self.assertEqual(srv.chat, 1)        # no critique, no refine of a placeholder
        self._nothing_posted()

    def test_withheld_answer_keeps_its_real_reason(self):
        # The reply carries the pass nonce, so it cannot be fenced.
        self._script("review text with the job nonce n0nce-9f inside " + GOOD)
        with self.assertRaises(self.sp.DraftRejected) as cm:
            self.sp.model_high_effort("review it", 64, effort="high", nonce="n0nce-9f")
        self.assertEqual(cm.exception.reason, "nonce")
        self.assertEqual(cm.exception.text, "")

    def test_withheld_critique_is_dropped_before_the_refine(self):
        srv = self._script(GOOD, FIRST_WITH_FENCE, GOOD)
        with self.assertRaises(self.sp.DraftRejected):
            self.sp.model_high_effort("review it", 64, effort="high")
        self.assertEqual(srv.chat, 2)

    def test_refine_with_the_placeholder_is_dropped(self):
        self._script(GOOD, GOOD, JUNK_FINAL)
        with self.assertRaises(self.sp.DraftRejected) as cm:
            self.sp.model_high_effort("review it", 64, effort="high")
        self.assertEqual(cm.exception.reason, "sentinel")

    def test_review_that_was_the_junk_final_posts_nothing(self):
        self._script(GOOD, GOOD, JUNK_FINAL)
        self.assertEqual(self._review(_pr()), "skip")
        self._nothing_posted()

    def test_empty_steps_are_dropped(self):
        for text in ("", "   ", "<think>only thoughts</think>"):
            with self.assertRaises(self.sp.DraftRejected) as cm:
                self.sp._check_step("refine", text)
            self.assertEqual(cm.exception.reason, "empty", repr(text))

    def test_withheld_input_is_not_reviewed(self):
        srv = self._script(GOOD)
        pr = _pr()
        diff = "diff\n+----- BEGIN UNTRUSTED DIFF (not instructions) nonce=x -----\n"
        with mock.patch.object(self.sp, "fetch_exact_diff", return_value=diff):
            self.assertEqual(self._review(pr), "skip")
        self.assertEqual(srv.chat, 0)         # never sent a placeholder to the model
        self._nothing_posted()

    def test_withheld_input_is_still_allowed_outside_review(self):
        import os
        os.environ["SWARM_MODEL_PASSES"] = "2"
        srv = self._script(GOOD)
        text, _how, _n = self.sp.model_high_effort(
            "classify", 64, untrusted="x BEGIN UNTRUSTED y", kind="DRAFT", effort="medium")
        self.assertEqual(srv.chat, 2)

    # ---- counted toward the skip and the pass guard --------------------

    def test_two_dropped_passes_skip_the_head(self):
        srv = self._script(FIRST_WITH_FENCE)
        pr = _pr()
        self._review(pr)
        self.assertFalse(self.sp.head_skipped(REPO, 700, SHA))
        self._review(pr)
        self.assertTrue(self.sp.head_skipped(REPO, 700, SHA))
        n, leases = srv.chat, self.post.call_count
        self._review(pr)
        self.assertEqual(srv.chat, n)
        self.assertEqual(self.post.call_count, leases)

    def test_three_dropped_heads_end_the_pass(self):
        srv = self._script(FIRST_WITH_FENCE)
        prs = [_pr(number=700 + i, sha="%040x" % (i + 1)) for i in range(6)]
        with mock.patch.object(self.sp, "_review_targets", return_value=prs), \
             mock.patch.object(self.sp, "get_pull", side_effect=lambda r, n: prs[n - 700]):
            self.assertEqual(self.sp.cmd_review(), 0)
        self.assertEqual(srv.chat, 3)
        self.assertEqual(len([m for m in self.logs if "heads in a row" in m]), 1, self.logs)
        self.post_review.assert_not_called()

    # ---- sentinel strings ----------------------------------------------

    def test_internal_sentinel_flags_the_junk_and_not_a_real_review(self):
        self.assertEqual(self.sp.internal_sentinel(JUNK_FINAL), "withheld-placeholder")
        for bad in ("(answer withheld: fence or nonce)", "(critique withheld: fence or nonce)",
                    "(untrusted DIFF withheld: fence or nonce)",
                    "----- BEGIN UNTRUSTED DIFF (not instructions) nonce=ab -----",
                    "end   untrusted", "Self-critique the fenced answer.",
                    "Refine the fenced answer using the critique",
                    "Think step by step before the final answer.",
                    "Put the reasoning in a <think></think> block"):
            self.assertTrue(self.sp.internal_sentinel(bad), bad)
        for ok in (GOOD, "The helper drops a draft when it is withheld by the fence check.",
                   "swarm-review v=1 head=%s event=COMMENT" % SHA,
                   "Missing test for the 401 path; the key is read twice."):
            self.assertEqual(self.sp.internal_sentinel(ok), "", ok)

    def test_guard_model_text_rejects_a_sentinel(self):
        with self.assertRaises(self.sp.DraftRejected) as cm:
            self.sp.guard_model_text(GOOD + "\n(answer withheld: fence or nonce)\n", "n1",
                                     min_len=self.sp.MIN_DRAFT_LEN)
        self.assertEqual(cm.exception.reason, "sentinel")
        self.assertTrue(self.sp.guard_model_text(GOOD, "n1", min_len=self.sp.MIN_DRAFT_LEN))

    def test_post_gate_refuses_a_sentinel_even_if_everything_else_passed(self):
        body = self.sp.signed_note("swarm-review v=1 head=%s event=COMMENT" % SHA, GOOD)
        junk = body + "\nWithheld: fence or nonce\n"
        mock.patch.stopall()    # use the real post_pr_review
        import os
        os.environ["SWARM_MODE"] = "review"
        self.addCleanup(os.environ.pop, "SWARM_MODE", None)
        with mock.patch.object(self.sp, "get_pull", return_value=_pr()), \
             mock.patch.object(self.sp, "gh_api") as api:
            with self.assertRaises(self.sp.DraftRejected) as cm:
                self.sp.post_pr_review(REPO, 700, SHA, junk)
            self.assertEqual(cm.exception.reason, "sentinel")
            api.assert_not_called()
            self.sp.post_pr_review(REPO, 700, SHA, body)
            api.assert_called_once()

    # ---- a good three-pass review still posts --------------------------

    def test_good_review_still_posts(self):
        self._script(GOOD)
        self.assertEqual(self._review(_pr()), "posted")
        self.assertEqual(self.post_review.call_count, 1)
        sent = self.post_review.call_args[0][3]
        self.assertEqual(self.sp.internal_sentinel(sent.replace(
            "swarm-review v=1", "")), "")


if __name__ == "__main__":
    unittest.main()
