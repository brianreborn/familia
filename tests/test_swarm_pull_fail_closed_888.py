"""swarm-pull fails closed (#888).

1. No lease and no model call while the model server is down.
2. A PR head whose drafts truncate twice is skipped, persisted, not redrafted.
3. A new head clears the skip.
"""
from __future__ import print_function

import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from test_swarm_pull_543 import load_mod
from test_swarm_pull_608_624 import SHA, OTHER, _pr, _gh_commit

REPO = "brianreborn/familia"
URL = "http://127.0.0.1:59999"
LONG_NOTE = "The change keeps the draft on the branch until a person reads it. " * 8


class _Resp(object):
    def __init__(self, body, status=200):
        self._b = body
        self.status = status

    def read(self):
        return self._b

    def getcode(self):
        return self.status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeServer(object):
    """Stands in for urllib.request.urlopen. up=False refuses every call."""

    def __init__(self, up=True, finish="length"):
        self.up = up
        self.finish = finish
        self.health = []
        self.chat = 0
        self.timeouts = []

    def __call__(self, req, timeout=0):
        url = req if isinstance(req, str) else req.full_url
        self.timeouts.append(timeout)
        if not self.up:
            raise urllib.error.URLError("refused")
        if url.endswith("/health") or url.endswith("/v1/models"):
            self.health.append(url)
            return _Resp(b"{}")
        if url.endswith("/v1/chat/completions"):
            self.chat += 1
            body = {"choices": [{"message": {"content": "partial"},
                                 "finish_reason": self.finish}],
                    "usage": {"completion_tokens": 8}}
            return _Resp(json.dumps(body).encode())
        raise AssertionError("unexpected url " + url)


class FailClosed(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ)
        self._env.start()
        self.addCleanup(self._env.stop)
        self.tmp = tempfile.TemporaryDirectory(prefix="swarm-pull-888-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.sp = self._load()
        os.environ["SWARM_MODE"] = "review"
        os.environ["SWARM_MODEL_URL"] = URL
        os.environ.pop("SWARM_MODEL_GGUF", None)
        os.environ["SWARM_REVIEW_MAX_TOKENS"] = "64"
        os.environ["SWARM_LEASE_JITTER_SEC"] = "0"
        os.environ["SWARM_JOB_LOCK"] = str(self.home / "job.lock")
        os.environ["SWARM_RUNNER_LOGINS"] = "swarm-bot,box"
        self.logs = []
        self.post = mock.patch.object(
            self.sp, "post_comment", return_value=(None, 201, {"id": 1}, "")).start()
        self.strike = mock.patch.object(self.sp, "strike_own_comment").start()
        self.post_review = mock.patch.object(self.sp, "post_pr_review").start()
        mock.patch.object(self.sp, "get_comments", return_value=(None, [])).start()
        mock.patch.object(self.sp, "get_pr_reviews", return_value=[]).start()
        mock.patch.object(self.sp, "owner_approved_pr", return_value=True).start()
        mock.patch.object(self.sp, "fetch_exact_diff", return_value="diff\n+x\n").start()
        mock.patch.object(self.sp, "log", side_effect=self.logs.append).start()
        self.addCleanup(mock.patch.stopall)

    def _load(self):
        sp = load_mod(self.home)
        os.environ["SWARM_JOB_LOCK"] = str(self.home / "job.lock")
        os.environ["SWARM_RUNNER_LOGINS"] = "swarm-bot,box"
        sp._FORCED_DRY = False
        sp._FORGE_DATE_OK = True
        sp._VIEWER_CACHE.clear()
        sp._OWNER_CACHE[REPO] = {"login": "brianreborn", "id": 1, "fetched": True}
        mock.patch.object(
            sp, "fetch_commit",
            side_effect=lambda repo, sha: _gh_commit(sha, "swarm-bot")).start()
        return sp

    def _serve(self, **kw):
        srv = FakeServer(**kw)
        p = mock.patch("urllib.request.urlopen", srv)
        p.start()
        self.addCleanup(p.stop)
        return srv

    def _model_spy(self):
        return mock.patch.object(self.sp, "model_http", wraps=self.sp.model_http)

    # ---- (1) server down: no lease, no call --------------------------

    def test_server_down_review_one_takes_no_lease_and_makes_no_call(self):
        srv = self._serve(up=False)
        with self._model_spy() as http, \
             mock.patch.object(self.sp, "model_high_effort") as effort:
            with self.assertRaises(self.sp.ModelServerDown):
                self.sp.review_one(REPO, _pr())
        self.post.assert_not_called()
        self.strike.assert_not_called()
        http.assert_not_called()
        effort.assert_not_called()
        self.assertEqual(srv.chat, 0)

    def test_server_down_triage_one_takes_no_lease_and_makes_no_call(self):
        os.environ["SWARM_MODE"] = "triage"
        self._serve(up=False)
        with mock.patch.object(self.sp, "model_high_effort") as effort:
            with self.assertRaises(self.sp.ModelServerDown):
                self.sp.triage_one(REPO, _pr())
        self.post.assert_not_called()
        effort.assert_not_called()

    def test_server_down_pass_logs_one_line_and_exits(self):
        self._serve(up=False)
        prs = [_pr(number=700), _pr(number=701)]
        with mock.patch.object(self.sp, "_review_targets", return_value=prs), \
             mock.patch.object(self.sp, "model_high_effort") as effort:
            self.assertEqual(self.sp.cmd_review(), 0)
        down = [m for m in self.logs if "model server down" in m]
        self.assertEqual(len(down), 1, self.logs)
        self.assertIn("no lease taken, no model call", down[0])
        self.post.assert_not_called()
        effort.assert_not_called()

    def test_server_dying_mid_pass_stops_the_pass_with_one_line(self):
        srv = self._serve(up=True)
        prs = [_pr(number=700), _pr(number=701), _pr(number=702)]
        real = self.sp.model_server_health
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) >= 2:   # up at the pass start, down at the first lease
                srv.up = False
            return real()

        with mock.patch.object(self.sp, "_review_targets", return_value=prs), \
             mock.patch.object(self.sp, "model_server_health", side_effect=flaky):
            self.assertEqual(self.sp.cmd_review(), 0)
        self.post.assert_not_called()
        self.assertEqual(len([m for m in self.logs if "model server down" in m]), 1, self.logs)

    def test_health_uses_health_then_models_with_short_timeout(self):
        srv = self._serve(up=True)
        ok, _detail = self.sp.model_server_health()
        self.assertTrue(ok)
        self.assertEqual(srv.health, [URL + "/health"])
        self.assertTrue(all(0 < t <= 5 for t in srv.timeouts), srv.timeouts)

        def health_404(req, timeout=0):
            url = req if isinstance(req, str) else req.full_url
            if url.endswith("/health"):
                raise urllib.error.HTTPError(url, 404, "nf", {}, None)
            return _Resp(b"{}")

        with mock.patch("urllib.request.urlopen", health_404):
            self.assertTrue(self.sp.model_server_health()[0])

        def loading(req, timeout=0):
            url = req if isinstance(req, str) else req.full_url
            raise urllib.error.HTTPError(url, 503, "loading", {}, None)

        with mock.patch("urllib.request.urlopen", loading):
            self.assertFalse(self.sp.model_server_health()[0])

    def test_healthy_server_still_takes_the_lease(self):
        self._serve(up=True, finish="stop")
        with mock.patch.object(self.sp, "get_pull", return_value=_pr()), \
             mock.patch.object(self.sp, "model_high_effort",
                               return_value=(LONG_NOTE, "stub", "abc123")):
            self.assertEqual(self.sp.review_one(REPO, _pr()), "posted")
        self.assertEqual(self.post.call_count, 1)

    # ---- (2) two truncations: skip, persist, no redraft ---------------

    def _review_truncating(self, pr):
        with mock.patch.object(self.sp, "get_pull", return_value=pr):
            return self.sp.review_one(REPO, pr)

    def test_two_truncations_skip_the_head_and_it_is_not_redrafted(self):
        srv = self._serve(up=True, finish="length")
        pr = _pr()
        self.assertEqual(self._review_truncating(pr), "skip")
        self.assertEqual(srv.chat, 2)   # first try plus the one retry
        self.assertTrue(self.sp.head_skipped(REPO, 700, SHA))
        leases, strikes = self.post.call_count, self.strike.call_count
        # Next passes: no redraft, no new comment, no delete.
        self.assertEqual(self._review_truncating(pr), "skip")
        self.assertEqual(self._review_truncating(pr), "skip")
        self.assertEqual(srv.chat, 2)
        self.assertEqual(self.post.call_count, leases)
        self.assertEqual(self.strike.call_count, strikes)
        self.post_review.assert_not_called()

    def test_skip_survives_a_restart(self):
        srv = self._serve(up=True, finish="length")
        pr = _pr()
        self._review_truncating(pr)
        self.assertTrue((self.home / "head-skips.json").exists())
        sp2 = self._load()   # fresh process state, same SWARM_HOME
        self.assertTrue(sp2.head_skipped(REPO, 700, SHA))
        chat = srv.chat
        os.environ["SWARM_MODE"] = "review"
        with mock.patch.object(sp2, "get_pull", return_value=pr), \
             mock.patch.object(sp2, "post_comment") as post, \
             mock.patch.object(sp2, "get_pr_reviews", return_value=[]), \
             mock.patch.object(sp2, "owner_approved_pr", return_value=True):
            self.assertEqual(sp2.review_one(REPO, pr), "skip")
        post.assert_not_called()
        self.assertEqual(srv.chat, chat)

    def test_one_truncation_is_not_a_skip(self):
        srv = self._serve(up=True, finish="length")
        answers = iter(["length", "stop"])
        real = srv.__call__

        def once(req, timeout=0):
            url = req if isinstance(req, str) else req.full_url
            if url.endswith("/v1/chat/completions"):
                srv.finish = next(answers)
            return real(req, timeout)

        with mock.patch("urllib.request.urlopen", once):
            text, _how = self.sp.model_draft("p", 64)
        self.assertEqual(text.strip(), "partial")
        self.sp._DRAFT_HEAD = None
        self.assertFalse(self.sp.head_skipped(REPO, 700, SHA))

    def test_triage_truncations_skip_the_head_too(self):
        os.environ["SWARM_MODE"] = "triage"
        srv = self._serve(up=True, finish="length")
        pr = _pr()
        with mock.patch.object(self.sp, "structural_score", return_value=(True, "")):
            self.sp._scored_head(REPO, 700, SHA, self.sp.classify_draft_text, LONG_NOTE)
        self.assertTrue(self.sp.head_skipped(REPO, 700, SHA))
        chat = srv.chat
        self.assertEqual(self.sp.triage_one(REPO, pr), "skip")
        self.assertEqual(srv.chat, chat)

    # ---- (3) a new head clears the skip -------------------------------

    def test_new_head_clears_the_skip_and_is_drafted(self):
        srv = self._serve(up=True, finish="length")
        self._review_truncating(_pr(sha=SHA))
        self.assertTrue(self.sp.head_skipped(REPO, 700, SHA))
        chat = srv.chat
        self.assertFalse(self.sp.head_skipped(REPO, 700, OTHER))
        saved = json.loads((self.home / "head-skips.json").read_text())
        self.assertEqual(saved, {})
        srv.finish = "stop"
        new = _pr(sha=OTHER)
        with mock.patch.object(self.sp, "get_pull", return_value=new), \
             mock.patch.object(self.sp, "model_high_effort",
                               return_value=(LONG_NOTE, "stub", "abc123")) as effort:
            self.assertEqual(self.sp.review_one(REPO, new), "posted")
        effort.assert_called_once()
        self.assertGreater(srv.chat + effort.call_count, chat)
        # and the old head's skip is gone for good
        self.assertFalse(self.sp.head_skipped(REPO, 700, SHA))


if __name__ == "__main__":
    unittest.main()
