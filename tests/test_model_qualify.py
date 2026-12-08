"""scripts/models/qualify.py: objective scoring, identity, registry and gate."""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts" / "models"))
import qualify as q  # noqa: E402

TASKS = q.load_tasks()
NOW = datetime(2026, 12, 8, 16, 0, 0, tzinfo=timezone.utc)


def spec(p):
    return TASKS["purposes"][p]


def task(p, tid):
    return [t for t in spec(p)["tasks"] if t["id"] == tid][0]


def score(p, tid, content, finish="stop", wall=1.0):
    pr, diff = q.build_prompt(p, spec(p), task(p, tid))
    fails, _a, _r = q.score_task(p, spec(p), task(p, tid), content, finish, pr, diff, wall)
    return fails


GOOD_WRAP = ("In gpu-legacy/nvso/tools/nvso_stage2_sim.c the new checks add two uint64 values, "
             "req->nvm_off + req->size, and compare the sum. A huge offset wraps around and the "
             "check passes, so this is an overflow bug. sim_range_ok was the safe form. No test covers it.")
GOOD_STOP = ("scripts/serve.sh drops the FAMILIA_STOP_GRACE wait and forwards the signal at once. After a "
             "process-group stop llama-server gets a second SIGTERM and aborts. A test should cover it.")


def test_tasks_use_real_fixtures_and_known_purposes():
    assert set(TASKS["purposes"]) == set(q.PURPOSES)
    for p in q.PURPOSES:
        assert len(spec(p)["tasks"]) >= 2
    assert q.diff_files((q.HERE / task("pr-review", "review-wrap")["diff"]).read_text()) == [
        "gpu-legacy/nvso/tools/nvso_stage2_sim.c"]


def test_suite_version_is_stable_and_covers_fixtures(tmp_path):
    v = q.suite_version()
    assert v == q.suite_version() and len(v) == 16
    (tmp_path / "qual_fixtures").mkdir()
    t = json.loads(q.TASKS_FILE.read_text())
    for name in ("review-wrap.diff", "review-stop.diff", "triage-real.diff"):
        (tmp_path / "qual_fixtures" / name).write_text((q.HERE / "qual_fixtures" / name).read_text())
    f = tmp_path / "t.json"
    f.write_text(json.dumps(t))
    a = q.suite_version(f)
    (tmp_path / "qual_fixtures" / "review-wrap.diff").write_text("changed")
    assert q.suite_version(f) != a


def test_good_review_passes():
    assert score("pr-review", "review-wrap", GOOD_WRAP) == []
    assert score("pr-review", "review-stop", GOOD_STOP) == []


def test_prompt_echo_fails():
    pr, _d = q.build_prompt("pr-review", spec("pr-review"), task("pr-review", "review-wrap"))
    fails = score("pr-review", "review-wrap", pr[:3000])
    assert any(f.startswith("prompt echo") for f in fails)


def test_echo_ratio_bounds():
    assert q.echo_ratio("", "x y z") == 0.0
    assert q.echo_ratio("a b c d e f g h i", "a b c d e f g h i") == 1.0
    assert q.echo_ratio(GOOD_WRAP, "completely different words here " * 10) == 0.0


def test_empty_length_and_thinking_only_fail():
    assert "empty content" in score("pr-review", "review-wrap", "")
    assert "finish=length" in score("pr-review", "review-wrap", GOOD_WRAP, finish="length")
    assert "only thinking, no answer" in score("pr-review", "review-wrap", "<think>long</think>")
    assert any("length" in f for f in score("pr-review", "review-wrap", GOOD_WRAP + "x" * 7000))
    assert any(f.startswith("latency") for f in score("pr-review", "review-wrap", GOOD_WRAP, wall=999))


def test_internal_sentinel_fails():
    fails = score("pr-review", "review-wrap", GOOD_WRAP + " (answer withheld: fence or nonce)")
    assert any("internal sentinel" in f for f in fails)


def test_review_grounding():
    no_file = GOOD_WRAP.replace("gpu-legacy/nvso/tools/nvso_stage2_sim.c", "the C file")
    assert "names no file, changed line or changed code from the diff" in score("pr-review", "review-wrap", no_file)
    other = GOOD_WRAP + " Also scripts/made_up.py breaks."
    assert any("not in the diff" in f for f in score("pr-review", "review-wrap", other))
    bad_line = GOOD_WRAP + " See line 900."
    assert any("outside the changed hunks" in f for f in score("pr-review", "review-wrap", bad_line))
    in_text = GOOD_STOP + " start_graph.py already sends killpg."
    assert score("pr-review", "review-stop", in_text) == []
    weak = "scripts/serve.sh handles a graceful stop with a grace period, then kills the process."
    assert any(f.startswith("misses the known") for f in score("pr-review", "review-stop", weak))
    only_text = "start_graph.py sends killpg, so SIGTERM arrives twice. Add a test."
    assert "names no file, changed line or changed code from the diff" in score("pr-review", "review-stop", only_text)
    ok_line = GOOD_WRAP + " See line 62."
    assert score("pr-review", "review-wrap", ok_line) == []
    missed = ("gpu-legacy/nvso/tools/nvso_stage2_sim.c removes a helper and changes some checks. "
              "Looks like a refactor. Please add a test for it and update the docs to match.")
    assert any(f.startswith("misses the known") for f in score("pr-review", "review-wrap", missed))


def test_quoting_the_diff_earns_nothing():
    diff = (q.HERE / task("pr-review", "review-wrap")["diff"]).read_text()
    # A JSON-wrapped copy of the diff names the file and, in the diff's own
    # comment, the bug. Neither counts (seen live from a 0.8B model).
    as_json = '```\n{"diff": %s, "msg": "not readable"}\n```' % json.dumps(diff[:600])
    fails = score("pr-review", "review-wrap", as_json)
    assert "names no file, changed line or changed code from the diff" in fails
    assert any(f.startswith("misses the known") for f in fails)
    quoted = "\n".join(l for l in diff.splitlines()[:20]) + "\nLooks fine."
    assert any(f.startswith("misses the known") for f in score("pr-review", "review-wrap", quoted))
    assert q.echo_ratio(json.dumps(diff), diff) > 0.9


def test_whole_words_and_stray_think_tags():
    vague = ("scripts/serve.sh now sends the stop at once instead of waiting FAMILIA_STOP_GRACE seconds. "
             "This makes the stop faster. Consider a test.")
    assert any(f.startswith("misses the known") for f in score("pr-review", "review-stop", vague))
    assert "stray think tag in the answer" in score("pr-review", "review-stop", "</think>" + GOOD_STOP)
    assert score("pr-review", "review-stop", "<think>plan</think>" + GOOD_STOP) == []


def test_review_must_state_the_problem_and_not_wave_it_through():
    # LFM2.5 "passed" review-stop by saying "the second line" and "No clear bugs".
    lfm = ("scripts/serve.sh: _srv_pid is set but not defined before use in the second line. "
           "Answer: No clear bugs detected, but initialization of _srv_pid needs attention.")
    fails = score("pr-review", "review-stop", lfm)
    assert any(f.startswith("misses the known") for f in fails)
    assert any(f.startswith("says 'no clear bugs'") for f in fails)
    assert score("pr-review", "review-stop", GOOD_STOP + " It looks fine otherwise.") != []


def test_grounding_by_changed_code_span():
    # LFM3 (no lead) named no file but quoted a changed line and found the bug.
    ans = ("The new check `req->nvm_off + req->size > window_bytes` adds two uint64 values; a huge offset "
           "wraps around and passes. The old helper avoided the overflow.")
    assert score("pr-review", "review-wrap", ans) == []
    made_up = ans.replace("`req->nvm_off + req->size > window_bytes`", "`a_made_up_check(x, y)`")
    assert any(f.startswith("names no file") for f in score("pr-review", "review-wrap", made_up))


def test_triage_format_and_class():
    assert score("triage", "triage-hollow", "class: hollow\nwhy: a plan with no diff") == []
    assert any("expected hollow" in f for f in score("triage", "triage-hollow",
                                                      "class: useful-notes\nwhy: fine"))
    assert "no class: line in the swarm-pull format" in score("triage", "triage-hollow", "It is hollow.")
    assert score("triage", "triage-real", "<think>ok</think>class: useful-notes\nwhy: small real test fix") == []


def test_chat_facts():
    assert score("chat", "chat-fact", "The capital of France is Paris.") == []
    assert score("chat", "chat-fact", "It is Lyon.") != []
    assert score("chat", "chat-repo", "FAMILIA_STOP_GRACE sets it; the default is 3 seconds.") == []
    assert score("chat", "chat-repo", "FAMILIA_STOP_GRACE sets it; the default is 30 seconds.") != []


def test_code_runs_unit_test():
    good = "```python\ndef range_ok(off, length, limit):\n    return length <= limit and off <= limit - length\n```"
    assert score("code", "code-range", good) == []
    wrong = "```python\ndef range_ok(off, length, limit):\n    return off + length < limit\n```"
    assert any("unit test failed" in f for f in score("code", "code-range", wrong))
    assert "code uses an import or a refused builtin" in score(
        "code", "code-range", "```python\nimport os\ndef range_ok(a, b, c):\n    return True\n```")
    assert "code uses an import or a refused builtin" in score(
        "code", "code-range", "```python\ndef range_ok(a, b, c):\n    return open('/etc/passwd')\n```")
    loop = "```python\ndef range_ok(a, b, c):\n    while True:\n        pass\n```"
    assert any("unit test" in f for f in score("code", "code-range", loop))
    two = good + "\n" + good
    assert "2 python code blocks, expected 1" in score("code", "code-range", two)


def test_canonical_args_drop_identity_free_flags():
    argv = ["/x/llama-b11944-linux-x64-cpu/llama-server", "-m", "/m/a.gguf", "--host", "127.0.0.1",
            "--port", "1234", "-c", "4096", "--api-key-file", "/k", "--reasoning-budget", "0",
            "--log-file", "/l"]
    assert q.canonical_args(argv) == ["-c", "4096", "--reasoning-budget", "0"]
    assert q.llama_build_of(argv) == "b11944"
    same = list(argv)
    same[same.index("1234")] = "9999"
    assert q.args_sha256(q.canonical_args(same)) == q.args_sha256(q.canonical_args(argv))
    other = list(argv)
    other[other.index("4096")] = "16384"
    assert q.args_sha256(q.canonical_args(other)) != q.args_sha256(q.canonical_args(argv))


def test_quant_of():
    assert q.quant_of("LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf") == "Q4_K_M"
    assert q.quant_of("Laya-Q8_0.gguf") == "Q8_0"
    assert q.quant_of("x.gguf") == "unknown"


def _ident(model_file):
    return q.identity_from_argv(["llama-server", "-m", str(model_file), "-c", "4096"])


def _record(model_file, verdict="PASS", purpose="pr-review", host="box", when=NOW):
    ident = _ident(model_file)
    res = [{"id": "t", "pass": verdict == "PASS", "fails": [], "latency_s": 1.0, "tok_s": 5.0}]
    return q.make_record(host, purpose, ident, res, commit="abc", now=when)


def _two_runs(reg, rec):
    """Record two runs (one hour apart) so the record meets MIN_PASS_RUNS."""
    when = datetime.strptime(rec["date"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    q.upsert(reg, dict(rec, date=(when - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")))
    return q.upsert(reg, dict(rec))


@pytest.fixture
def model(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    f = tmp_path / "m-Q4_K_M.gguf"
    f.write_bytes(b"GGUF model bytes")
    return f


def test_record_and_check(model):
    reg = _two_runs({"version": 1, "records": []}, _record(model))
    ident = _ident(model)
    ok, why = q.check_qualified(reg, "box", "pr-review", ident["model_sha256"], ident["args_sha256"], now=NOW)
    assert ok, why
    rec = reg["records"][0]
    assert rec["quant"] == "Q4_K_M" and rec["suite_version"] == q.suite_version()
    assert rec["commit"] == "abc" and rec["date"] == "2026-12-08T16:00:00Z"


def test_check_refuses_every_mismatch(model):
    reg = _two_runs({"version": 1, "records": []}, _record(model))
    i = _ident(model)
    chk = q.check_qualified
    assert not chk(reg, "other", "pr-review", i["model_sha256"], i["args_sha256"], now=NOW)[0]
    assert not chk(reg, "box", "triage", i["model_sha256"], i["args_sha256"], now=NOW)[0]
    assert not chk(reg, "box", "pr-review", "0" * 64, i["args_sha256"], now=NOW)[0]
    ok, why = chk(reg, "box", "pr-review", i["model_sha256"], "1" * 64, now=NOW)
    assert not ok and "server args changed" in why
    ok, why = chk(reg, "box", "pr-review", i["model_sha256"], i["args_sha256"], now=NOW, suite="other")
    assert not ok and "older task suite" in why
    ok, why = chk(reg, "box", "pr-review", i["model_sha256"], i["args_sha256"], now=NOW + timedelta(days=31))
    assert not ok and "older than" in why
    assert not chk(reg, "box", "bogus", i["model_sha256"], i["args_sha256"], now=NOW)[0]


def test_fail_record_refuses(model):
    reg = q.upsert({"version": 1, "records": []}, _record(model, verdict="FAIL"))
    i = _ident(model)
    ok, why = q.check_qualified(reg, "box", "pr-review", i["model_sha256"], i["args_sha256"], now=NOW)
    assert not ok and "FAILED" in why


def test_newer_record_replaces_older_one(model):
    reg = _two_runs({"version": 1, "records": []}, _record(model, verdict="PASS"))
    q.upsert(reg, _record(model, verdict="FAIL", when=NOW + timedelta(hours=1)))
    assert len(reg["records"]) == 1 and reg["records"][0]["verdict"] == "FAIL"


def test_model_file_change_makes_pass_stale(model):
    reg = _two_runs({"version": 1, "records": []}, _record(model))
    model.write_bytes(b"GGUF a different, longer model")
    i = _ident(model)
    ok, why = q.check_qualified(reg, "box", "pr-review", i["model_sha256"], i["args_sha256"], now=NOW)
    assert not ok and "model file not qualified" in why


def test_registry_roundtrip(tmp_path, model):
    p = tmp_path / "reg.json"
    assert q.load_registry(p) == {"version": 1, "records": []}
    q.save_registry(q.upsert(q.load_registry(p), _record(model)), p)
    assert q.load_registry(p)["records"][0]["model"] == model.name
    p.write_text("[]")
    with pytest.raises(q.QualError):
        q.load_registry(p)


@pytest.fixture
def serving(tmp_path, monkeypatch):
    f = tmp_path / "serving.json"
    f.write_text(json.dumps({"version": 1, "profiles": {p: {"server_args": ["-c", "4096"], "client": {}}
                                                         for p in q.PURPOSES}, "hosts": {}}))
    return f


def test_serving_profile_and_host_override(tmp_path):
    f = tmp_path / "s.json"
    f.write_text(json.dumps({"version": 1, "profiles": {"chat": {"server_args": ["-c", "4096"], "client": {}}},
                             "hosts": {"phone": {"chat": {"server_args": ["-c", "2048", "-t", "2"]}}}}))
    assert q.serving_profile("chat", "box", f)["server_args"] == ["-c", "4096"]
    assert q.serving_profile("chat", "phone", f)["server_args"] == ["-c", "2048", "-t", "2"]
    with pytest.raises(q.QualError):
        q.serving_profile("code", "box", f)
    f.write_text(json.dumps({"version": 1, "profiles": {"chat": {"server_args": ["--port", "1"]}}}))
    with pytest.raises(q.QualError):
        q.serving_profile("chat", "box", f)


def test_committed_serving_profiles_cover_every_purpose():
    for p in q.PURPOSES:
        prof = q.serving_profile(p, "box", q.DEFAULT_SERVING)
        assert "-ngl" in prof["server_args"] and isinstance(prof["client"], dict)


def test_experiment_prompt_record_does_not_qualify(model):
    ident = _ident(model)
    res = [{"id": "t", "pass": True, "fails": [], "latency_s": 1.0, "tok_s": 5.0}]
    rec = q.make_record("box", "pr-review", ident, res, commit="c", now=NOW, think_lead=False)
    reg = _two_runs({"version": 1, "records": []}, rec)
    ok, why = q.check_qualified(reg, "box", "pr-review", ident["model_sha256"], ident["args_sha256"], now=NOW)
    assert not ok and "another prompt than the profile's" in why
    ok, _w = q.check_qualified(reg, "box", "pr-review", ident["model_sha256"], ident["args_sha256"], now=NOW,
                               think_lead=False)
    assert ok


def test_gate_for_env_declared_identity(tmp_path, model, monkeypatch, serving):
    reg = tmp_path / "reg.json"
    rec = _record(model)
    rec["date"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    q.save_registry(_two_runs(q.load_registry(reg), rec), reg)
    monkeypatch.setattr(q, "server_pid_for_port", lambda port: None)
    env = {"SWARM_MODEL_URL": "http://127.0.0.1:18999", "SWARM_HOST": "box",
           "FAMILIA_QUALIFIED_MODELS": str(reg), "SWARM_MODEL_FILE": str(model),
           "SWARM_MODEL_SERVER_ARGS": "-c 4096", "FAMILIA_MODEL_SERVING": str(serving)}
    assert q.gate_for_env("pr-review", env)[0]
    assert not q.gate_for_env("pr-review", dict(env, SWARM_MODEL_SERVER_ARGS="-c 8192"))[0]
    assert not q.gate_for_env("pr-review", dict(env, SWARM_HOST="phone"))[0]
    assert not q.gate_for_env("code", env)[0]
    no_decl = {k: v for k, v in env.items() if k != "SWARM_MODEL_SERVER_ARGS"}
    ok, why = q.gate_for_env("pr-review", no_decl)
    assert not ok and "cannot see the server process" in why
    assert not q.gate_for_env("pr-review", dict(env, SWARM_MODEL_URL="http://10.0.0.5:80"))[0]
    ok, why = q.gate_for_env("pr-review", {"SWARM_MODEL_GGUF": str(model)})
    assert not ok and "one-shot" in why
    assert not q.gate_for_env("pr-review", {})[0]


def test_gate_prefers_live_process_args(tmp_path, model, monkeypatch, serving):
    reg = tmp_path / "reg.json"
    rec = _record(model)
    rec["date"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    q.save_registry(_two_runs(q.load_registry(reg), rec), reg)
    live = ["/b/llama-server", "-m", str(model), "--port", "18999", "-c", "16384"]
    monkeypatch.setattr(q, "server_pid_for_port", lambda port: 4242)
    monkeypatch.setattr(q, "pid_argv", lambda pid: live)
    env = {"SWARM_MODEL_URL": "http://127.0.0.1:18999", "SWARM_HOST": "box",
           "FAMILIA_QUALIFIED_MODELS": str(reg), "SWARM_MODEL_FILE": str(model),
           "SWARM_MODEL_SERVER_ARGS": "-c 4096", "FAMILIA_MODEL_SERVING": str(serving)}
    ok, why = q.gate_for_env("pr-review", env)
    assert not ok and "differ from config/model-serving.json" in why
    live[-1] = "4096"
    assert q.gate_for_env("pr-review", env)[0]


def test_run_purpose_with_fake_server():
    replies = {"chat-fact": "Paris is the capital of France.",
               "chat-repo": "FAMILIA_STOP_GRACE, default 3 seconds."}
    order = iter(["chat-fact", "chat-repo"])

    def fake(url, prompt, max_tokens, key, timeout=0):
        return replies[next(order)], "stop", 9, {"predicted_per_second": 12.5, "prompt_n": 30}, 0.5, 0
    res = q.run_purpose("http://127.0.0.1:1", "chat", chat_fn=fake)
    assert [r["pass"] for r in res] == [True, True]
    assert res[0]["tok_s"] == 12.5
    ident = {"model": "m.gguf", "model_sha256": "a" * 64, "quant": "Q4_0", "args": [],
             "args_sha256": "b" * 64, "llama_build": "b1"}
    assert q.make_record("box", "chat", ident, res, commit="c", now=NOW)["verdict"] == "PASS"
    assert q.make_record("box", "chat", ident, [], commit="c", now=NOW)["verdict"] == "FAIL"


def test_committed_registry_is_valid():
    reg = q.load_registry(q.DEFAULT_REGISTRY)
    for r in reg["records"]:
        assert r["purpose"] in q.PURPOSES and r["verdict"] in ("PASS", "FAIL")
        assert len(r["model_sha256"]) == 64 and len(r["args_sha256"]) == 64
        text = json.dumps(r)
        assert text.isascii()
        assert "--port" not in r["args"] and "--host" not in r["args"]
        assert "/home/" not in text and "127.0.0.1" not in text


def test_rescore_uses_saved_answers(model):
    ident = _ident(model)
    res = [{"id": "chat-fact", "pass": True, "fails": [], "answer": "It is Lyon.", "finish": "stop",
            "latency_s": 1.0, "tok_s": 5.0},
           {"id": "chat-repo", "pass": True, "fails": [], "finish": "stop",
            "answer": "FAMILIA_STOP_GRACE, default 3 seconds.", "latency_s": 1.0, "tok_s": 5.0}]
    rec = q.make_record("box", "chat", ident, res, commit="m1", now=NOW)
    out = q.rescore([rec])[0]
    assert out["verdict"] == "FAIL" and out["commit"] == "m1" and out["scored_by"]
    assert out["tasks"][0]["fails"] and out["tasks"][1]["fails"] == []


def test_flaky_pass_is_not_qualified():
    import copy
    base = {"host": "h", "purpose": "triage", "model": "m.gguf", "model_sha256": "a" * 64,
            "args_sha256": "b" * 64, "client_sha256": q.client_sha256(None), "prompt_profile": "no-think-lead",
            "suite_version": "s1"}
    reg = {"records": []}
    for date, verdict in (("2026-12-08T10:00:00Z", "FAIL"), ("2026-12-08T11:00:00Z", "PASS")):
        r = copy.deepcopy(base); r.update(date=date, verdict=verdict); q.upsert(reg, r)
    assert len(reg["records"]) == 1 and len(reg["records"][0]["history"]) == 2
    now = q.datetime(2026, 12, 9, tzinfo=q.timezone.utc)
    ok, why = q.check_qualified(reg, "h", "triage", "a" * 64, "b" * 64, now=now, suite="s1", think_lead=False)
    assert not ok and "only 1 of its last 2" in why
    # rescoring the same run replaces its entry; a new suite starts over
    r = copy.deepcopy(base); r.update(date="2026-12-08T12:00:00Z", verdict="PASS", suite_version="s2")
    q.upsert(reg, r)
    ok, why = q.check_qualified(reg, "h", "triage", "a" * 64, "b" * 64, now=now, suite="s2", think_lead=False)
    assert not ok and "1 recorded run(s)" in why   # one run is not enough (S7)
    r = copy.deepcopy(base); r.update(date="2026-12-08T13:00:00Z", verdict="PASS", suite_version="s2")
    q.upsert(reg, r)
    ok, why = q.check_qualified(reg, "h", "triage", "a" * 64, "b" * 64, now=now, suite="s2", think_lead=False)
    assert ok, why


def _base_reg(model, verdict="PASS"):
    return _two_runs({"version": 1, "records": []}, _record(model, verdict=verdict))


def test_max_age_env_can_only_shorten(monkeypatch):
    assert q._max_age_days({"FAMILIA_QUAL_MAX_AGE_DAYS": "99999"}) == q.DEFAULT_MAX_AGE_DAYS
    assert q._max_age_days({"FAMILIA_QUAL_MAX_AGE_DAYS": "3"}) == 3


def test_old_pass_with_huge_env_is_refused(model):
    reg = _base_reg(model)
    ident = _ident(model)
    ok, why = q.check_qualified(reg, "box", "pr-review", ident["model_sha256"], ident["args_sha256"],
                                now=NOW + timedelta(days=400), max_age_days=99999)
    assert not ok and "older than 30" in why


def test_future_dated_record_is_refused(model):
    reg = _base_reg(model)
    ident = _ident(model)
    ok, why = q.check_qualified(reg, "box", "pr-review", ident["model_sha256"], ident["args_sha256"],
                                now=NOW - timedelta(days=3650))
    assert not ok and "future" in why


@pytest.mark.parametrize("bad", [
    {"version": 1, "records": ["x"]},
    {"version": 1, "records": [{"history": "x"}]},
    {"version": 1, "records": [{"history": ["x"]}]},
])
def test_malformed_registry_refuses_cleanly(tmp_path, bad):
    p = tmp_path / "reg.json"
    p.write_text(json.dumps(bad))
    with pytest.raises(q.QualError):
        q.load_registry(p)
    ok, why = q.gate_for_env("pr-review", {"SWARM_MODEL_URL": "http://127.0.0.1:18999",
                                           "FAMILIA_QUALIFIED_MODELS": str(p)})
    assert not ok


def test_visible_server_with_unreadable_argv_does_not_use_declared(model, monkeypatch):
    monkeypatch.setattr(q, "server_pid_for_port", lambda port: 4242)

    def boom(pid):
        raise OSError("gone")

    monkeypatch.setattr(q, "pid_argv", boom)
    with pytest.raises(q.QualError, match="visible"):
        q.identity_for_url("http://127.0.0.1:18999", {"SWARM_MODEL_FILE": str(model),
                                                     "SWARM_MODEL_SERVER_ARGS": "-c 4096"})


def test_file_valued_args_change_identity(tmp_path):
    lora = tmp_path / "a.lora"
    lora.write_bytes(b"one")
    a1 = q.file_arg_hashes(["--lora", str(lora)])
    lora.write_bytes(b"two")
    assert a1 != q.file_arg_hashes(["--lora", str(lora)])


def test_log_strips_control_chars():
    assert q._printable("a\x1b[31mb\n") == "a?[31mb?"
