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


if __name__ == "__main__":
    unittest.main()
