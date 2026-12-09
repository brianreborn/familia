#!/usr/bin/env python3
"""Smoke: multi-project list from swarm-pull.conf, and the local job spool
(enqueue via scripts/swarm_jobs.py, claim, result, fail closed on a bad file)."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_swarm_pull(home):
    os.environ.update({"SWARM_HOME": str(home), "SWARM_RUNNER": "box", "SWARM_MODE": "live"})
    loader = importlib.machinery.SourceFileLoader("swarm_pull_mp", str(ROOT / "scripts/swarm/swarm-pull"))
    spec = importlib.util.spec_from_loader("swarm_pull_mp", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class MultiProjectJobs(unittest.TestCase):
    def test_projects_and_job_spool(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "swarm-pull.conf").write_text(
                "SWARM_PROJECTS=brianreborn/familia:main,brianreborn/polyglos:main,"
                "brianreborn/UMAssisted:beta,bad entry\nSWARM_JOBS_ALLOW_COMMAND=1\n")
            sp = load_swarm_pull(home)
            self.assertEqual(sp.project_entries(), [
                ("brianreborn/familia", "main"), ("brianreborn/polyglos", "main"),
                ("brianreborn/UMAssisted", "beta")])
            self.assertEqual(sp.pr_base("brianreborn/UMAssisted"), "beta")
            self.assertIn("brianreborn/polyglos", sp.allowed_repos())
            # round robin starts one repo later each call
            seen = []
            sp.pick_next = lambda r: (seen.append(r), (None, None))[1]
            sp.pick_next_any("brianreborn/familia")
            sp.pick_next_any("brianreborn/familia")
            self.assertEqual(seen[0], "brianreborn/familia")
            self.assertEqual(seen[3], "brianreborn/polyglos")

            env = dict(os.environ, SWARM_HOME=str(home))
            out = subprocess.run([sys.executable, str(ROOT / "scripts/swarm_jobs.py"), "command",
                                  "--project", "polyglos", "echo", "hello-swarm"],
                                 env=env, capture_output=True, text=True, check=True).stdout
            self.assertIn("result will appear at:", out)
            jobs = home / "jobs"
            (jobs / "pending" / "broken.job").write_text("{not json")
            (jobs / "pending" / "unknown-key.job").write_text(json.dumps({"x": 1}))
            sp.mem_available_gib = lambda: 64.0  # admission passes whatever this host has free
            self.assertEqual(sp.run_local_jobs(), 1)
            done = list((jobs / "done").glob("*.result"))
            self.assertEqual(len(done), 1)
            self.assertIn("hello-swarm", done[0].read_text())
            self.assertEqual(json.loads(next((jobs / "done").glob("*.job")).read_text())["status"], "done")
            self.assertEqual(sorted(p.name for p in (jobs / "failed").glob("*.job")),
                             ["broken.job", "unknown-key.job"])
            self.assertEqual(list((jobs / "pending").glob("*.job")), [])
            # fair round-robin across submitters; a dead claimer's job is requeued
            order = sp.fair_order([("a1", {"origin": "a"}), ("a2", {"origin": "a"}), ("b1", {"origin": "b"})])
            self.assertEqual([n for n, _ in order], ["a1", "b1", "a2"])
            stale = {"project": "familia", "kind": "prompt", "prompt": "p", "status": "running",
                     "created": "2026-12-09T12:00:00-0800", "claimed_by": sp.runner_name(), "claimed_pid": 2 ** 22 + 7,
                     "claim_epoch": 1, "claimed_ts": 0}
            (jobs / "running" / "stale.job").write_text(json.dumps(stale))
            self.assertEqual(sp.requeue_stale_jobs(jobs), 1)
            back = json.loads((jobs / "pending" / "stale.job").read_text())
            self.assertEqual((back["status"], back["attempts"], sp.validate_job(back)), ("pending", 1, ""))

    def test_peer_submit_is_enqueue_only(self):
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ, SWARM_HOME=td)
            tool = [sys.executable, str(ROOT / "scripts/swarm_jobs.py")]
            pub = Path(td) / "k.pub"
            pub.write_text("ssh-ed25519 AAAAC3Nza test\n")
            line = subprocess.run(tool + ["authorized-key", "--peer", "angel", "--pubkey", str(pub)],
                                  env=env, capture_output=True, text=True, check=True).stdout
            self.assertTrue(line.startswith('restrict,command="familia-job submit --key-id angel" ssh-ed25519'))
            nx = subprocess.run(tool + ["nexus-key", "--pubkey", str(pub), "--permitopen", "peer1:22"],
                                env=env, capture_output=True, text=True, check=True).stdout
            self.assertTrue(nx.startswith('restrict,port-forwarding,permitopen="peer1:22",command="false" ssh-ed25519'))
            req = {"project": "familia", "kind": "prompt", "prompt": "hi", "context_key": "i/1", "request_id": "r1"}
            ok = subprocess.run(tool + ["submit", "--key-id", "angel"], env=env, capture_output=True, text=True,
                                input=json.dumps(req))
            self.assertEqual(ok.returncode, 0, ok.stderr)
            again = subprocess.run(tool + ["submit", "--key-id", "angel"], env=env, capture_output=True, text=True,
                                   input=json.dumps(req))
            self.assertEqual(again.stdout, ok.stdout)  # sender retry is deduped, never queued twice
            job = json.loads(next((Path(td) / "jobs" / "pending").glob("*.job")).read_text())
            self.assertEqual((job["origin"], job["status"], job["tools"], job["context_key"]),
                             ("angel", "pending", "none", "angel/i/1"))
            for argv, bad, code in ((["--key-id", "angel"], {"project": "familia", "kind": "command", "command": "x"}, "policy"),
                                    (["--key-id", "angel"], {"kind": "shell"}, "bad-request"),
                                    ([], {"project": "familia", "kind": "prompt", "prompt": "hi"}, "policy")):
                r = subprocess.run(tool + ["submit"] + argv, env=env, capture_output=True, text=True, input=json.dumps(bad))
                self.assertEqual((r.returncode, r.stderr.strip()), (2, "submit: refused: " + code))
            self.assertEqual(len(list((Path(td) / "jobs" / "pending").glob("*.job"))), 1)
            self.assertNotIn("hi", (Path(td) / "jobs" / "submit.log").read_text())


def load_swarm_jobs():
    loader = importlib.machinery.SourceFileLoader("swarm_jobs_aff", str(ROOT / "scripts/swarm_jobs.py"))
    spec = importlib.util.spec_from_loader("swarm_jobs_aff", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class AffinityAndLeases(unittest.TestCase):
    """#952 K1/K2: rendezvous host affinity, per-key lease with fencing, requeue, 3 attempts."""

    def test_rendezvous_moves_about_one_nth(self):
        sj = load_swarm_jobs()
        keys = ["peer1/issue-%d" % i for i in range(2000)]
        hosts = ["h%d" % i for i in range(10)]
        before = {k: sj.hrw_rank(k, hosts)[0] for k in keys}
        joined = {k: sj.hrw_rank(k, hosts + ["h10"])[0] for k in keys}
        moved = [k for k in keys if before[k] != joined[k]]
        self.assertTrue(all(joined[k] == "h10" for k in moved))  # only to the new host
        self.assertLess(abs(len(moved) / len(keys) - 1 / 11), 0.04)
        left = {k: sj.hrw_rank(k, [h for h in hosts if h != "h3"])[0] for k in keys}
        moved = [k for k in keys if before[k] != left[k]]
        self.assertEqual(set(before[k] for k in moved), {"h3"})  # only the leaver's keys
        self.assertLess(abs(len(moved) / len(keys) - 1 / 10), 0.04)
        self.assertEqual(sj.eligible_hosts({"host_keys": {"a": 1, "b": 1, "hub": 1}, "nexus": ["hub"]}, "a"), ["b"])

    def test_key_stays_on_fallback_until_idle(self):
        sj = load_swarm_jobs()
        hosts = ["h1", "h2", "h3"]
        pref = sj.hrw_rank("me/k", hosts)[0]
        other = [h for h in hosts if h != pref][0]
        sticky = {"me/k": {"host": other, "ts": 1000.0}}
        self.assertEqual(sj.affinity_order("me/k", hosts, sticky, now=1100.0, idle=900)[0], other)
        self.assertEqual(sj.affinity_order("me/k", hosts, sticky, now=2000.0, idle=900)[0], pref)

    def _spool(self, td):
        home = Path(td)
        (home / "swarm-pull.conf").write_text("SWARM_PROJECTS=brianreborn/familia:main\n")
        sp = load_swarm_pull(home)
        return sp, sp._job_dirs()

    def test_stale_fencing_token_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            sp, jobs = self._spool(td)
            e1 = sp.key_lease_acquire(jobs, "peer1/k", "a:1", now=100.0, ttl=60)
            self.assertIsNone(sp.key_lease_acquire(jobs, "peer1/k", "b:2", now=120.0, ttl=60))
            e2 = sp.key_lease_acquire(jobs, "peer1/k", "b:2", now=200.0, ttl=60)  # a's lease ran out
            self.assertEqual((e1, e2), (1, 2))
            self.assertFalse(sp.key_lease_valid(jobs, "peer1/k", e1))
            self.assertTrue(sp.key_lease_valid(jobs, "peer1/k", e2))
            self.assertFalse(sp.key_lease_release(jobs, "peer1/k", e1))
            # end to end: the key is taken over while the job runs; the late result is dropped
            job = {"project": "familia", "kind": "prompt", "prompt": "p", "status": "pending",
                   "created": "2026-12-09T12:00:00-0800", "context_key": "peer1/k"}
            (jobs / "pending" / "j1.job").write_text(json.dumps(job))
            sp.key_lease_release(jobs, "peer1/k", e2)
            sp.load_gate = lambda: False

            def slow(obj):
                sp.key_lease_acquire(jobs, "peer1/k", "other:9", now=10 ** 12, ttl=60)
                return "late answer"
            sp.run_job = slow
            self.assertEqual(sp.run_local_jobs(), 1)
            self.assertEqual(list((jobs / "done").glob("*")), [])
            back = json.loads((jobs / "pending" / "j1.job").read_text())
            self.assertEqual((back["attempts"], sp.validate_job(back)), (1, ""))

    def test_lease_expiry_requeues_and_third_attempt_fails(self):
        with tempfile.TemporaryDirectory() as td:
            sp, jobs = self._spool(td)
            ep = sp.key_lease_acquire(jobs, "peer1/k", "%s:%d" % (sp.runner_name(), os.getpid()))
            run = {"project": "familia", "kind": "prompt", "prompt": "p", "status": "running",
                   "created": "2026-12-09T12:00:00-0800", "context_key": "peer1/k",
                   "claimed_by": sp.runner_name(), "claimed_pid": os.getpid(),  # alive, but lease ran out
                   "claim_epoch": 1, "claimed_ts": time.time() - sp.JOB_LEASE_SEC - 5, "key_epoch": ep}
            (jobs / "running" / "slow.job").write_text(json.dumps(run))
            self.assertEqual(sp.requeue_stale_jobs(jobs), 1)
            back = json.loads((jobs / "pending" / "slow.job").read_text())
            self.assertEqual((back["status"], back["attempts"], "key_epoch" in back), ("pending", 1, False))
            self.assertIsNotNone(sp.key_lease_acquire(jobs, "peer1/k", "b:2"))  # lease was freed
            run.update(attempts=2, claimed_ts=0)
            (jobs / "running" / "third.job").write_text(json.dumps(run))
            self.assertEqual(sp.requeue_stale_jobs(jobs), 0)
            self.assertTrue((jobs / "failed" / "third.job").is_file())
            self.assertIn("lease timeout; failed after 3 attempts", (jobs / "failed" / "third.err").read_text())


class RamAdmission(unittest.TestCase):
    """#952 K4: admission by measured RAM; KV per slot = f(ctx / np, cache type)."""

    def test_kv_per_slot_and_admission(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "swarm-pull.conf").write_text("SWARM_PROJECTS=brianreborn/familia:main\n")
            sp = load_swarm_pull(home)
            self.assertEqual(sp.server_slot_args(["-c", "8192", "-np", "2", "-ctk", "q8_0"]), (8192, 2, "q8_0", "f16"))
            self.assertEqual(sp.server_slot_args(["--ctx-size=4096"]), (4096, 1, "f16", "f16"))
            self.assertEqual(sp.kv_mib_per_slot(["-c", "8192", "-np", "1"], 128.0), 1024.0)
            self.assertEqual(sp.kv_mib_per_slot(["-c", "8192", "-np", "4"], 128.0), 256.0)  # ctx per slot = -c / -np
            self.assertEqual(sp.kv_mib_per_slot(["-c", "8192", "-ctk", "q8_0", "-ctv", "q8_0"], 128.0), 544.0)
            self.assertEqual(sp.kv_mib_per_slot(["-c", "8192", "-ctk", "q4_0", "-ctv", "f16"], 128.0), 656.0)
            self.assertEqual(sp.kv_mib_per_slot(["-c", "8192", "-ctk", "weird"], 128.0), 1024.0)  # unknown = f16
            args = ["-c", "8192", "-np", "1"]
            self.assertEqual(sp.admission(args, 2000.0, 128.0, 512.0), "")
            self.assertIn("MemAvailable", sp.admission(args, 1500.0, 128.0, 512.0))
            self.assertEqual(sp.admission(args, None, 128.0, 512.0), "")  # caller applies the fixed cap
            self.assertIn("bad -c", sp.admission(["-c", "lots"], 9999.0, 128.0, 512.0))
            (home / "swarm-pull.conf").write_text("SWARM_KV_MIB_PER_1K=64\nSWARM_ADMIT_HEADROOM_MIB=0\n")
            self.assertEqual(sp.admission(args, 600.0), "")

    def test_run_local_jobs_defers_and_caps(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / "swarm-pull.conf").write_text("SWARM_PROJECTS=brianreborn/familia:main\n")
            sp = load_swarm_pull(home)
            jobs = sp._job_dirs()
            for n in ("a", "b"):
                (jobs / "pending" / ("%s.job" % n)).write_text(json.dumps(
                    {"project": "familia", "kind": "prompt", "prompt": "p", "status": "pending",
                     "created": "2026-12-09T12:00:00-0800"}))
            sp.load_gate = lambda: ""
            sp.run_job = lambda obj: "ok"
            sp.serving_server_args = lambda purpose: ["-c", "8192", "-np", "1"]
            sp.mem_available_gib = lambda: 1.0  # 1024 MiB < 1024 KV + 512 headroom
            self.assertEqual(sp.run_local_jobs(), 0)
            self.assertEqual(len(list((jobs / "pending").glob("*.job"))), 2)
            sp.mem_available_gib = lambda: None  # unreadable: one job per pass
            self.assertEqual(sp.run_local_jobs(), 1)
            sp.mem_available_gib = lambda: 8.0
            self.assertEqual(sp.run_local_jobs(), 1)
            self.assertEqual(len(list((jobs / "done").glob("*.result"))), 2)


if __name__ == "__main__":
    unittest.main()
