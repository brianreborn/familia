"""swarm-pull fails closed on a draft with no answer (#888 follow-up).

A thinking model behind a server that parses <think> returns the answer in
content and the reasoning in reasoning_content. While it is still thinking,
content is empty. Observed on the box: 16 of 19 drafts came back as 1 char.

- The reasoning field is never the draft and never posted.
- An empty or reasoning-only reply is rejected at once (no retry, no more
  passes), and counts toward skipping the head.
- A guard rejection of a drafted review counts the same way.
- A run of failing heads ends the pass.
"""
from __future__ import print_function

import json
import os
import unittest
from unittest import mock

import test_swarm_pull_fail_closed_888 as base
from test_swarm_pull_608_624 import SHA, OTHER, _pr

REPO = base.REPO
LONG_NOTE = base.LONG_NOTE
SECRET = "REASONING-SENTINEL-do-not-post"


class ScriptServer(object):
    """urlopen stand-in: health is up; chat replies come from a script."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.chat = 0

    def __call__(self, req, timeout=0):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/health") or url.endswith("/v1/models"):
            return base._Resp(b"{}")
        assert url.endswith("/v1/chat/completions"), url
        self.chat += 1
        r = self.replies[min(self.chat - 1, len(self.replies) - 1)]
        msg = {"role": "assistant", "content": r.get("content", "")}
        if "reasoning" in r:
            msg["reasoning_content"] = r["reasoning"]
        body = {"choices": [{"message": msg, "finish_reason": r.get("finish", "stop")}],
                "usage": {"completion_tokens": 50}}
        return base._Resp(json.dumps(body).encode())


REASONING_ONLY = {"content": "", "reasoning": SECRET + " " + "think " * 50, "finish": "length"}
EMPTY_STOP = {"content": "", "finish": "stop"}
GOOD = {"content": LONG_NOTE, "finish": "stop"}


class EmptyAnswer(unittest.TestCase):
    setUp = base.FailClosed.setUp
    _load = base.FailClosed._load

    def _script(self, *replies):
        srv = ScriptServer(replies)
        p = mock.patch("urllib.request.urlopen", srv)
        p.start()
        self.addCleanup(p.stop)
        return srv

    def _posted_text(self):
        parts = [str(c) for c in self.post.call_args_list]
        parts += [str(c) for c in self.post_review.call_args_list]
        return "\n".join(parts)

    def _review(self, pr):
        with mock.patch.object(self.sp, "get_pull", return_value=pr):
            return self.sp.review_one(REPO, pr)

    # ---- the reasoning field is never the draft --------------------------

    def test_content_is_returned_and_reasoning_is_not(self):
        self._script({"content": LONG_NOTE, "reasoning": SECRET, "finish": "stop"})
        text, _how = self.sp.model_draft("p", 64)
        self.assertIn("keeps the draft", text)
        self.assertNotIn(SECRET, text)

    def test_reasoning_only_reply_is_rejected_without_retry(self):
        srv = self._script(REASONING_ONLY)
        with self.assertRaises(self.sp.DraftRejected) as cm:
            self.sp.model_draft("p", 64)
        self.assertEqual(cm.exception.reason, "reasoning-only")
        self.assertNotIn(SECRET, str(cm.exception))
        self.assertNotIn(SECRET, cm.exception.text)
        self.assertEqual(srv.chat, 1)   # truncated-looking, but not retried

    def test_empty_reply_with_stop_is_rejected(self):
        srv = self._script(EMPTY_STOP)
        with self.assertRaises(self.sp.DraftRejected) as cm:
            self.sp.model_draft("p", 64)
        self.assertEqual(cm.exception.reason, "empty")
        self.assertEqual(srv.chat, 1)

    def test_only_closed_think_blocks_is_no_answer(self):
        self._script({"content": "<think>hmm</think>", "finish": "stop"})
        with self.assertRaises(self.sp.DraftRejected) as cm:
            self.sp.model_draft("p", 64)
        self.assertEqual(cm.exception.reason, "reasoning-only")

    def test_empty_first_pass_stops_the_other_passes(self):
        srv = self._script(EMPTY_STOP)
        with self.assertRaises(self.sp.DraftRejected):
            self.sp.model_high_effort("review it", 64, effort="high")
        self.assertEqual(srv.chat, 1)   # not three

    def test_log_line_says_why(self):
        self._script(REASONING_ONLY)
        with self.assertRaises(self.sp.DraftRejected):
            self.sp.model_draft("p", 64)
        line = [m for m in self.logs if "model draft done" in m][0]
        self.assertIn("finish=length", line)
        self.assertIn("reasoning_chars=", line)
        self.assertNotIn(SECRET, "\n".join(self.logs))

    # ---- review: never post reasoning; skip the head ---------------------

    def test_review_of_a_reasoning_only_model_posts_nothing(self):
        self._script(REASONING_ONLY)
        self.assertEqual(self._review(_pr()), "skip")
        self.post_review.assert_not_called()
        self.assertNotIn(SECRET, self._posted_text())

    def test_two_empty_passes_skip_the_head_and_stop_the_churn(self):
        srv = self._script(REASONING_ONLY)
        pr = _pr()
        self._review(pr)
        self.assertFalse(self.sp.head_skipped(REPO, 700, SHA))
        self._review(pr)
        self.assertTrue(self.sp.head_skipped(REPO, 700, SHA))
        chat, leases = srv.chat, self.post.call_count
        self.assertEqual(self._review(pr), "skip")
        self.assertEqual(self._review(pr), "skip")
        self.assertEqual(srv.chat, chat)
        self.assertEqual(self.post.call_count, leases)   # no more lease comments
        self.post_review.assert_not_called()

    def test_guard_rejection_of_a_drafted_review_counts_toward_the_skip(self):
        self._script(GOOD)
        pr = _pr()
        with mock.patch.object(self.sp, "model_high_effort",
                               return_value=("ok\n", "stub", "abc123")):
            self.assertEqual(self._review(pr), "skip")
            self.assertFalse(self.sp.head_skipped(REPO, 700, SHA))
            self.assertEqual(self._review(pr), "skip")
        self.assertTrue(self.sp.head_skipped(REPO, 700, SHA))

    def test_good_answer_still_posts(self):
        self._script(GOOD)
        self.assertEqual(self._review(_pr()), "posted")
        self.assertEqual(self.post_review.call_count, 1)

    # ---- a run of failing heads ends the pass ----------------------------

    def test_three_failing_heads_in_a_row_end_the_pass(self):
        srv = self._script(REASONING_ONLY)
        prs = [_pr(number=700 + i, sha="%040x" % (i + 1)) for i in range(6)]
        with mock.patch.object(self.sp, "_review_targets", return_value=prs), \
             mock.patch.object(self.sp, "get_pull", side_effect=lambda r, n: prs[n - 700]):
            self.assertEqual(self.sp.cmd_review(), 0)
        self.assertEqual(srv.chat, 3)
        self.assertEqual(self.post.call_count, 3)    # three leases, not six
        self.assertEqual(len([m for m in self.logs if "heads in a row" in m]), 1, self.logs)
        self.post_review.assert_not_called()

    def test_a_posted_review_resets_the_streak(self):
        self.sp.reset_draft_streak()
        fail = lambda: (self.sp._note_current_truncation(), "skip")[1]
        self.sp._scored_head(REPO, 1, SHA, fail)
        self.sp._scored_head(REPO, 2, SHA, fail)
        self.assertFalse(self.sp.draft_streak_tripped())
        self.sp._scored_head(REPO, 3, SHA, lambda: "posted")
        self.sp._scored_head(REPO, 4, SHA, fail)
        self.sp._scored_head(REPO, 5, SHA, fail)
        self.assertFalse(self.sp.draft_streak_tripped())
        self.sp._scored_head(REPO, 6, SHA, fail)
        self.assertTrue(self.sp.draft_streak_tripped())

    def test_streak_limit_is_configurable_and_resets_each_pass(self):
        os.environ["SWARM_MAX_DRAFT_FAIL_STREAK"] = "1"
        self.assertEqual(self.sp.draft_fail_streak_limit(), 1)
        self.sp._scored_head(REPO, 1, SHA,
                             lambda: (self.sp._note_current_truncation(), "skip")[1])
        self.assertTrue(self.sp.draft_streak_tripped())
        self.sp.reset_draft_streak()
        self.assertFalse(self.sp.draft_streak_tripped())


if __name__ == "__main__":
    unittest.main()
