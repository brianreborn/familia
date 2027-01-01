"""swarm-pull sends no tool specs, sends the key first, and fails closed on a
tool-call reply (#888)."""
from __future__ import print_function

import json
import os
import unittest
import urllib.error
from unittest import mock

import test_swarm_pull_fail_closed_888 as base
from test_swarm_pull_608_624 import SHA, _pr

REPO = base.REPO
LONG_NOTE = base.LONG_NOTE
KEY = "test-key-value"
TOOL_ARGS = "TOOLCALL-ARGS-SENTINEL-do-not-post"


class Recorder(object):
    def __init__(self, replies, need_key=False):
        self.replies = list(replies)
        self.need_key = need_key
        self.requests = []   # (url, headers, body)

    def __call__(self, req, timeout=0):
        url = req if isinstance(req, str) else req.full_url
        if url.endswith("/health") or url.endswith("/v1/models"):
            return base._Resp(b"{}")
        hdrs = {k.lower(): v for k, v in req.header_items()}
        body = json.loads(req.data.decode())
        self.requests.append((url, hdrs, body))
        if self.need_key and hdrs.get("authorization") != "Bearer " + KEY:
            raise urllib.error.HTTPError(url, 401, "unauthorized", {}, None)
        r = self.replies[min(len(self.requests) - 1, len(self.replies) - 1)]
        msg = {"role": "assistant", "content": r.get("content", "")}
        if r.get("tool_calls"):
            msg["tool_calls"] = [{"id": "c1", "type": "function", "function": {
                "name": "exec_shell_command", "arguments": TOOL_ARGS}}]
        body = {"choices": [{"message": msg, "finish_reason": r.get("finish", "stop")}],
                "usage": {"completion_tokens": 31}}
        return base._Resp(json.dumps(body).encode())


TOOL_ONLY = {"content": "", "tool_calls": True, "finish": "tool_calls"}
TEXT_AND_TOOL = {"content": LONG_NOTE, "tool_calls": True, "finish": "tool_calls"}
GOOD = {"content": LONG_NOTE, "finish": "stop"}


class NoTools(unittest.TestCase):
    setUp = base.FailClosed.setUp
    _load = base.FailClosed._load

    def _serve(self, replies, need_key=False):
        rec = Recorder(replies, need_key)
        p = mock.patch("urllib.request.urlopen", rec)
        p.start()
        self.addCleanup(p.stop)
        return rec

    def _key_file(self, mode=0o600):
        kf = self.home / "api-keys"
        kf.write_text(KEY + "\n")
        os.chmod(str(kf), mode)
        os.environ["SWARM_MODEL_KEY_FILE"] = str(kf)
        for n in ("SWARM_MODEL_KEY", "FAMILIA_API_KEY", "LLAMA_API_KEY"):
            os.environ.pop(n, None)

    def _review(self, pr):
        with mock.patch.object(self.sp, "get_pull", return_value=pr):
            return self.sp.review_one(REPO, pr)

    # ---- no tool specs --------------------------------------------------

    def test_draft_request_has_no_tools(self):
        rec = self._serve([GOOD])
        self.sp.model_draft("p", 64)
        _url, _h, body = rec.requests[0]
        self.assertNotIn("tools", body)
        self.assertNotIn("tool_choice", body)
        self.assertEqual(set(body), {"model", "messages", "max_tokens"})

    def test_review_and_triage_requests_carry_no_tools(self):
        rec = self._serve([GOOD])
        self.assertEqual(self._review(_pr()), "posted")
        self.assertTrue(rec.requests)
        for _u, _h, body in rec.requests:
            self.assertNotIn("tools", body)
        os.environ["SWARM_MODE"] = "triage"
        rec.requests[:] = []
        with mock.patch.object(self.sp, "structural_score", return_value=(True, "")):
            self.sp.classify_draft_text(LONG_NOTE)
        self.assertTrue(rec.requests)
        for _u, _h, body in rec.requests:
            self.assertNotIn("tools", body)

    def test_tool_spec_helpers_are_gone(self):
        self.assertFalse(hasattr(self.sp, "_server_tool_specs"))
        self.assertFalse(hasattr(self.sp, "_SERVER_TOOL_NAMES"))

    # ---- a tool-call reply fails closed ---------------------------------

    def test_tool_call_only_reply_is_rejected_and_never_used(self):
        rec = self._serve([TOOL_ONLY])
        with self.assertRaises(self.sp.DraftRejected) as cm:
            self.sp.model_draft("p", 64)
        self.assertEqual(cm.exception.reason, "tool-calls")
        self.assertNotIn(TOOL_ARGS, str(cm.exception))
        self.assertEqual(cm.exception.text, "")
        self.assertEqual(len(rec.requests), 1)    # no retry

    def test_tool_call_reply_with_text_is_also_rejected(self):
        self._serve([TEXT_AND_TOOL])
        with self.assertRaises(self.sp.DraftRejected) as cm:
            self.sp.model_draft("p", 64)
        self.assertEqual(cm.exception.reason, "tool-calls")

    def test_tool_call_first_pass_stops_the_other_passes(self):
        rec = self._serve([TOOL_ONLY])
        with self.assertRaises(self.sp.DraftRejected):
            self.sp.model_high_effort("review it", 64, effort="high")
        self.assertEqual(len(rec.requests), 1)

    def test_review_of_a_tool_call_model_posts_nothing(self):
        self._serve([TOOL_ONLY])
        self.assertEqual(self._review(_pr()), "skip")
        self.post_review.assert_not_called()
        text = "\n".join(str(c) for c in self.post.call_args_list)
        self.assertNotIn(TOOL_ARGS, text)
        self.assertNotIn(TOOL_ARGS, "\n".join(self.logs))

    def test_two_tool_call_passes_skip_the_head(self):
        rec = self._serve([TOOL_ONLY])
        pr = _pr()
        self._review(pr)
        self.assertFalse(self.sp.head_skipped(REPO, 700, SHA))
        self._review(pr)
        self.assertTrue(self.sp.head_skipped(REPO, 700, SHA))
        n, leases = len(rec.requests), self.post.call_count
        self._review(pr)
        self.assertEqual(len(rec.requests), n)
        self.assertEqual(self.post.call_count, leases)

    # ---- key on the first request ---------------------------------------

    def test_key_file_is_sent_on_the_first_request(self):
        self._key_file()
        rec = self._serve([GOOD], need_key=True)
        self.sp.model_draft("p", 64)
        self.assertEqual(len(rec.requests), 1)    # no 401 round trip
        self.assertEqual(rec.requests[0][1]["authorization"], "Bearer " + KEY)
        self.assertFalse([m for m in self.logs if "401" in m])

    def test_no_key_configured_sends_no_auth_header(self):
        for n in ("SWARM_MODEL_KEY", "FAMILIA_API_KEY", "LLAMA_API_KEY", "SWARM_MODEL_KEY_FILE"):
            os.environ.pop(n, None)
        os.environ["HOME"] = str(self.home)   # no default key files
        rec = self._serve([GOOD])
        self.sp.model_draft("p", 64)
        self.assertNotIn("authorization", rec.requests[0][1])

    def test_key_file_with_open_permissions_is_not_sent(self):
        self._key_file(mode=0o644)
        os.environ["HOME"] = str(self.home)
        rec = self._serve([GOOD])
        self.sp.model_draft("p", 64)
        self.assertNotIn("authorization", rec.requests[0][1])

    def test_key_is_not_sent_to_a_non_loopback_url_until_401(self):
        self._key_file()
        rec = self._serve([GOOD], need_key=True)
        text, _f, _n = self.sp.model_http("http://example.invalid/v1", "p", 64)
        self.assertEqual(text.strip()[:9], "The chang")
        self.assertNotIn("authorization", rec.requests[0][1])
        self.assertEqual(rec.requests[1][1]["authorization"], "Bearer " + KEY)


if __name__ == "__main__":
    unittest.main()
