"""swarm-pull refuses to draft with a model that has no current PASS for this
host and purpose (scripts/models/qualify.py, config/qualified-models.json)."""
import importlib.machinery
import importlib.util
from datetime import datetime, timedelta, timezone
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "swarm" / "swarm-pull"


def load(home, monkeypatch):
    monkeypatch.setenv("SWARM_HOME", str(home))
    monkeypatch.delitem(sys.modules, "familia_model_qualify", raising=False)
    loader = importlib.machinery.SourceFileLoader("sp_gate", str(SCRIPT))
    spec = importlib.util.spec_from_loader("sp_gate", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    model = tmp_path / "rev-Q4_K_M.gguf"
    model.write_bytes(b"GGUF")
    reg = tmp_path / "reg.json"
    monkeypatch.setenv("FAMILIA_QUALIFIED_MODELS", str(reg))
    monkeypatch.setenv("SWARM_HOST", "box")
    monkeypatch.setenv("SWARM_MODEL_URL", "http://127.0.0.1:18999")
    monkeypatch.delenv("SWARM_MODEL_GGUF", raising=False)
    monkeypatch.setenv("SWARM_MODEL_FILE", str(model))
    monkeypatch.setenv("SWARM_MODEL_SERVER_ARGS", "-c 4096 --reasoning-budget 0")
    serving = tmp_path / "serving.json"
    prof = {"server_args": ["-c", "4096", "--reasoning-budget", "0"], "client": {}}
    serving.write_text(json.dumps({"version": 1, "profiles": {p: prof for p in (
        "pr-review", "triage", "chat", "code")}, "hosts": {}}))
    monkeypatch.setenv("FAMILIA_MODEL_SERVING", str(serving))
    sp = load(tmp_path / "home", monkeypatch)
    q = sp._qualify_module()
    monkeypatch.setattr(q, "server_pid_for_port", lambda port: None)
    return sp, q, model, reg


def qualify(q, model, reg, purpose, verdict="PASS", args=("-c", "4096", "--reasoning-budget", "0"),
            client=None, think_lead=True):
    ident = q.identity_from_argv(["llama-server", "-m", str(model)] + list(args))
    res = [{"id": "t", "pass": verdict == "PASS", "fails": [], "latency_s": 1.0, "tok_s": 5.0}]
    rec = q.make_record("box", purpose, ident, res, commit="abc", now=datetime.now(timezone.utc),
                        client=client, think_lead=think_lead)
    for hours in (2, 1):
        r2 = dict(rec, date=(datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        q.save_registry(q.upsert(q.load_registry(reg), r2), reg)


def test_review_refuses_without_qualification(setup, monkeypatch):
    sp, q, model, reg = setup
    monkeypatch.setenv("SWARM_MODE", "review")
    monkeypatch.setattr(sp, "require_model_server", lambda what="lease": None)
    calls = []
    monkeypatch.setattr(sp, "_review_targets", lambda repo: calls.append(repo) or [])
    logs = []
    monkeypatch.setattr(sp, "log", logs.append)
    assert sp.cmd_review() == 3
    assert calls == []
    assert len(logs) == 1 and "not qualified for pr-review" in logs[0]


def test_review_runs_with_a_current_pass(setup, monkeypatch):
    sp, q, model, reg = setup
    qualify(q, model, reg, "pr-review")
    monkeypatch.setenv("SWARM_MODE", "review")
    monkeypatch.setattr(sp, "require_model_server", lambda what="lease": None)
    monkeypatch.setattr(sp, "_review_targets", lambda repo: [])
    monkeypatch.setattr(sp, "log", lambda m: None)
    assert sp.cmd_review() == 0


def test_fail_record_or_changed_args_refuse(setup, monkeypatch):
    sp, q, model, reg = setup
    qualify(q, model, reg, "pr-review", verdict="FAIL")
    assert not sp.model_qualified("pr-review")[0]
    qualify(q, model, reg, "pr-review")
    assert sp.model_qualified("pr-review")[0]
    monkeypatch.setenv("SWARM_MODEL_SERVER_ARGS", "-c 16384 --reasoning-budget 0")
    ok, why = sp.model_qualified("pr-review")
    assert not ok and "differ from config/model-serving.json" in why


def test_server_off_profile_refused_even_with_a_pass(setup, monkeypatch):
    # The box echo: a server started by hand with other flags than the profile.
    sp, q, model, reg = setup
    qualify(q, model, reg, "pr-review", args=("-c", "16384", "--cache-reuse", "256"))
    monkeypatch.setenv("SWARM_MODEL_SERVER_ARGS", "-c 16384 --cache-reuse 256")
    ok, why = sp.model_qualified("pr-review")
    assert not ok and "differ from config/model-serving.json" in why


def test_client_fields_come_from_the_profile(setup, monkeypatch, tmp_path):
    sp, q, model, reg = setup
    serving = json.loads((tmp_path / "serving.json").read_text())
    serving["profiles"]["pr-review"]["client"] = {"temperature": 0}
    (tmp_path / "serving.json").write_text(json.dumps(serving))
    qualify(q, model, reg, "pr-review")  # qualified without the field
    ok, why = sp.model_qualified("pr-review")
    assert not ok and "request fields changed" in why
    sp.set_model_purpose("pr-review")
    assert sp.serving_client_fields("pr-review") == {"temperature": 0}
    sent = []

    class R(object):
        def __init__(self, b):
            self.b = b
        def read(self):
            return self.b
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False

    def fake(req, timeout=0):
        sent.append(json.loads(req.data.decode()))
        return R(json.dumps({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}).encode())
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    monkeypatch.setattr(sp, "model_key", lambda: "")
    sp.model_http("http://127.0.0.1:18999", "p", 10)
    assert sent[0]["temperature"] == 0 and "tools" not in sent[0]


def test_model_file_change_refuses(setup, monkeypatch):
    sp, q, model, reg = setup
    qualify(q, model, reg, "pr-review")
    model.write_bytes(b"GGUF but a different model")
    ok, why = sp.model_qualified("pr-review")
    assert not ok and "model file not qualified" in why


def test_pass_for_one_purpose_is_not_another(setup):
    sp, q, model, reg = setup
    qualify(q, model, reg, "chat")
    assert not sp.model_qualified("pr-review")[0]
    assert not sp.model_qualified("triage")[0]


def test_triage_refuses_without_qualification(setup, monkeypatch):
    sp, q, model, reg = setup
    monkeypatch.setenv("SWARM_MODE", "triage")
    monkeypatch.setattr(sp, "require_model_server", lambda what="lease": None)
    seen = []
    monkeypatch.setattr(sp, "iter_swarm_drafts", lambda repo: seen.append(repo) or [])
    logs = []
    monkeypatch.setattr(sp, "log", logs.append)
    assert sp.cmd_triage() == 3
    assert seen == [] and len(logs) == 1 and "not qualified for triage" in logs[0]


def test_mode_loop_refuses_to_start(setup, monkeypatch):
    sp, q, model, reg = setup
    ran = []
    logs = []
    monkeypatch.setattr(sp, "log", logs.append)
    assert sp.cmd_mode_loop(lambda: ran.append(1), "review") == 3
    assert ran == [] and len(logs) == 1 and "refusing to start" in logs[0]


def test_mode_loop_stops_when_a_pass_reports_unqualified(setup, monkeypatch):
    sp, q, model, reg = setup
    qualify(q, model, reg, "pr-review")
    ran = []
    monkeypatch.setattr(sp, "log", lambda m: None)
    assert sp.cmd_mode_loop(lambda: ran.append(1) or 3, "review") == 3
    assert ran == [1]


def test_model_draft_refuses_before_any_model_call(setup, monkeypatch):
    sp, q, model, reg = setup
    sp.set_model_purpose("pr-review")
    called = []
    monkeypatch.setattr(sp, "_model_draft_once", lambda *a, **k: called.append(1) or ("x", "y"))
    with pytest.raises(sp.ModelNotQualified):
        sp.model_draft("prompt")
    assert called == []


def test_once_and_live_loop_refuse_for_code(setup, monkeypatch):
    sp, q, model, reg = setup
    monkeypatch.setenv("SWARM_PIN_ISSUE", "5")
    monkeypatch.setattr(sp, "pin_issue", lambda: 5)
    claimed = []
    monkeypatch.setattr(sp, "claim_issue", lambda *a, **k: claimed.append(1))
    monkeypatch.setattr(sp, "log", lambda m: None)
    assert sp.cmd_once() == 3
    monkeypatch.setenv("SWARM_MODE", "live")
    monkeypatch.setattr(sp, "mode", lambda: "live")
    assert sp.cmd_loop() == 3
    assert claimed == []


def test_one_shot_gguf_and_missing_harness_refuse(setup, monkeypatch, tmp_path):
    sp, q, model, reg = setup
    monkeypatch.delenv("SWARM_MODEL_URL")
    monkeypatch.setenv("SWARM_MODEL_GGUF", str(model))
    ok, why = sp.model_qualified("code")
    assert not ok and "one-shot" in why
    monkeypatch.delitem(sys.modules, "familia_model_qualify")
    monkeypatch.setattr(sp, "Path", lambda *a: tmp_path / "nowhere" / "x" / "y")
    ok, why = sp.model_qualified("code")
    assert not ok


def test_gate_crash_is_a_refusal(setup, monkeypatch):
    sp, q, model, reg = setup
    reg.write_text("not json")
    ok, why = sp.model_qualified("pr-review")
    assert not ok


def test_profile_think_lead_off_drops_the_lead(setup, tmp_path):
    sp, q, model, reg = setup
    sp.set_model_purpose("pr-review")
    assert sp._think_lead(True) == sp.THINK_LEAD_TEXT
    serving = json.loads((tmp_path / "serving.json").read_text())
    serving["profiles"]["pr-review"]["think_lead"] = False
    (tmp_path / "serving.json").write_text(json.dumps(serving))
    assert sp._think_lead(True) == ""
    qualify(q, model, reg, "pr-review")  # recorded with the lead
    ok, why = sp.model_qualified("pr-review")
    assert not ok and "another prompt" in why


def test_no_cpu_fallback_when_server_is_down(setup, monkeypatch):
    """Sentinel S1: URL down + SWARM_MODEL_GGUF set => the draft fails and
    llama-cli is never started, even with SWARM_ALLOW_CPU_FALLBACK=1."""
    sp, q, model, reg = setup
    qualify(q, model, reg, "pr-review")
    monkeypatch.setenv("SWARM_MODEL_GGUF", str(model))
    monkeypatch.setenv("SWARM_ALLOW_CPU_FALLBACK", "1")
    calls = []

    def down(*a, **k):
        raise sp.ForgeError("model http unreachable/timeout: URLError")

    monkeypatch.setattr(sp, "model_http", down)
    monkeypatch.setattr(sp, "model_cli", lambda *a, **k: calls.append(a) or ("x", 1))
    sp.set_model_purpose("pr-review")
    with pytest.raises(sp.ForgeError):
        sp._model_draft_once("review this", 50)
    assert calls == []
