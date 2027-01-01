import os, sys, time, tempfile, unittest, subprocess
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import central_waiter as cw


class T(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.mail = os.path.join(self.d, "mail"); self.hb = os.path.join(self.d, "hb"); os.makedirs(self.hb)
        for md in cw.MAP: os.makedirs(os.path.join(self.mail, md, "new"))
        self.state = os.path.join(self.d, "state.json")
        self.calls = []; self.code = 200

    def post(self, names):
        self.calls.append(names); return self.code

    def w(self): return cw.Waiter(self.post, self.state, self.mail, self.hb)

    def drop(self, md, t):
        p = os.path.join(self.mail, md, "new", "m%d" % t); open(p, "w").write("x"); os.utime(p, (t, t))

    def hbw(self, md, content): open(os.path.join(self.hb, md + ".hb"), "w").write(content)

    def test_live_rules(self):
        now = int(time.time())
        self.hbw("engineer", "%d %d" % (os.getpid(), now)); self.assertTrue(cw.is_live("engineer", now, self.hb))
        self.hbw("engineer", "%d" % now); self.assertFalse(cw.is_live("engineer", now, self.hb))           # epoch only
        self.hbw("engineer", "%d %d" % (os.getpid(), now - 91)); self.assertFalse(cw.is_live("engineer", now, self.hb))  # stale
        p = subprocess.Popen(["true"]); p.wait()
        self.hbw("engineer", "%d %d" % (p.pid, now)); self.assertFalse(cw.is_live("engineer", now, self.hb))  # dead pid
        self.assertFalse(cw.is_live("lead", now, self.hb))

    def test_seen_only_after_2xx_and_retry(self):
        w = self.w(); t = 1000.0; self.drop("test-engineer", 2000)
        w.tick(t + 2000); self.assertEqual(len(self.calls), 0)           # settle not elapsed (first notice)
        self.code = 500; w.tick(t + 2100); self.assertEqual(len(self.calls), 1)
        self.assertEqual(w.seen["test-engineer"], 0.0)                    # not marked seen on failure
        self.code = 200; w.tick(t + 2200); self.assertEqual(len(self.calls), 2)  # retried
        self.assertEqual(w.seen["test-engineer"], 2000.0)
        w.tick(t + 2300); self.assertEqual(len(self.calls), 2)

    def test_min_gap_and_never_dropped(self):
        w = self.w(); self.drop("lead", 5000)
        w.tick(5100); w.tick(5200); self.assertEqual(len(self.calls), 1)  # first sets pend, second fires
        self.drop("lead", 5300); w.tick(5400); w.tick(5500)
        self.assertEqual(len(self.calls), 1)                              # inside 30 min gap
        w.tick(5200 + cw.MIN_GAP); self.assertEqual(len(self.calls), 2)   # next window wakes for still-unseen mail
        self.assertEqual(w.seen["lead"], 5300.0)

    def test_persist_reload(self):
        w = self.w(); self.drop("lead", 7000); w.tick(7100); w.tick(7200)
        w2 = self.w(); self.assertEqual(w2.seen["lead"], 7000.0); self.assertIn("lead", w2.last_wake)
        n = len(self.calls); w2.tick(7300); self.assertEqual(len(self.calls), n)

    def test_live_bot_not_woken_and_not_marked(self):
        w = self.w(); now = int(time.time()); self.drop("test-engineer", now - 500)
        self.hbw("test-engineer", "%d %d" % (os.getpid(), now))
        w.tick(now); w.tick(now + 100); self.assertEqual(self.calls, [])
        self.assertEqual(w.seen["test-engineer"], 0.0)


if __name__ == "__main__":
    unittest.main()
