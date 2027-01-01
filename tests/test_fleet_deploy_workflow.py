from pathlib import Path
import importlib.util
import json
import os
import subprocess
import sys

import yaml


def load_controller():
    path = Path(__file__).resolve().parents[1] / "scripts/swarm/deploy_fleet.py"
    spec = importlib.util.spec_from_file_location("deploy_fleet", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_enroll(tmp_path, text):
    path = tmp_path / "enroll.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_timed_out_command_preserves_partial_output():
    controller = load_controller()
    rc, output = controller.run(
        [sys.executable, "-u", "-c",
         "import sys, time; sys.stdout.buffer.write(b'partial\\xff'); sys.stdout.flush(); time.sleep(10)"],
        timeout=1,
    )
    assert rc == 124
    assert output == "partial\ufffd\nTIMEOUT\n"


def test_fleet_deploy_only_uses_its_deployment_triggers():
    path = Path(__file__).resolve().parents[1] / ".github/workflows/fleet-deploy.yml"
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    triggers = workflow.get("on", workflow.get(True))
    assert set(triggers) == {"workflow_run", "workflow_dispatch"}
    assert triggers["workflow_run"] == {"workflows": ["tests"], "types": ["completed"]}
    condition = workflow["jobs"]["deploy"]["if"]
    assert "github.event.workflow_run.conclusion == 'success'" in condition
    assert "github.event.workflow_run.head_branch == 'main'" in condition


def test_workflow_reports_controller_failure(tmp_path):
    path = Path(__file__).resolve().parents[1] / ".github/workflows/fleet-deploy.yml"
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    run = next(s["run"] for s in workflow["jobs"]["deploy"]["steps"]
               if s.get("name") == "Deploy enrolled fleet through graph launchers")
    stub = tmp_path / "python3"
    stub.write_text("#!/bin/sh\nprintf 'refused\\n'\nprintf 'diagnostic\\n' >&2\nexit 2\n", encoding="utf-8")
    stub.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", REF="main",
               RUNNER_TEMP=str(tmp_path), RUNNER_ENVIRONMENT="self-hosted")
    result = subprocess.run(["bash", "-c", run], env=env, capture_output=True, text=True)
    assert result.returncode == 2
    assert result.stdout == "refused\n"
    assert result.stderr == "diagnostic\n"
    assert (tmp_path / "fleet-deploy.jsonl").read_text(encoding="utf-8") == "refused\n"


def test_workflow_refuses_hosted_runner_before_executing_checked_out_code(tmp_path):
    path = Path(__file__).resolve().parents[1] / ".github/workflows/fleet-deploy.yml"
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    run = next(s["run"] for s in workflow["jobs"]["deploy"]["steps"]
               if s.get("name") == "Deploy enrolled fleet through graph launchers")
    stub = tmp_path / "python3"
    stub.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
    stub.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path}:{os.environ['PATH']}", REF="old-ref",
               RUNNER_TEMP=str(tmp_path), RUNNER_ENVIRONMENT="github-hosted")
    result = subprocess.run(["bash", "-c", run], env=env, capture_output=True, text=True)
    assert result.returncode == 2
    assert json.loads(result.stdout)["status"] == "refused"
    assert (tmp_path / "fleet-deploy.jsonl").read_text(encoding="utf-8") == result.stdout


def test_angel_controller_identity_uses_graph_hostnames(monkeypatch):
    controller = load_controller()
    for hostname, expected in [("angel", True), ("gabriel", True), ("hosted-runner", False)]:
        monkeypatch.setattr(controller.socket, "gethostname", lambda hostname=hostname: hostname)
        assert controller.machine_matches_host("angel") is expected
        if hostname == "hosted-runner":
            assert controller.is_angel_controller() is False
        else:
            assert controller.is_angel_controller() is True


def test_wrong_controller_refuses_before_any_deployment_or_retry(monkeypatch, capsys, tmp_path):
    controller = load_controller()
    enroll = write_enroll(tmp_path, "hosts:\n  angel:\n    target: local\n  miryam:\n    root: ~/familia\n")
    monkeypatch.setenv("FAMILIA_ENROLL_FILE", str(enroll))
    monkeypatch.setenv("FAMILIA_DEPLOY_LEDGER", str(tmp_path / "ledger.jsonl"))
    monkeypatch.setattr(controller, "machine_matches_host", lambda host: False)
    monkeypatch.setattr(controller, "deploy", lambda *a, **k: (_ for _ in ()).throw(AssertionError()))
    monkeypatch.setattr(sys, "argv", ["deploy_fleet.py", "--apply", "--retry"])
    assert controller.main() == 2
    result = json.loads(capsys.readouterr().out)
    assert result["host"] == "angel" and result["status"] == "refused"
    assert not (tmp_path / "ledger.jsonl").exists()


def test_wrong_controller_can_dry_run_and_deploy_remote_only(monkeypatch, tmp_path):
    controller = load_controller()
    enroll = write_enroll(tmp_path, "hosts:\n  angel:\n    target: local\n  miryam:\n    root: ~/familia\n")
    monkeypatch.setenv("FAMILIA_ENROLL_FILE", str(enroll))
    monkeypatch.setattr(controller, "machine_matches_host", lambda host: False)
    monkeypatch.setattr(controller, "record", lambda result: None)
    calls = []
    monkeypatch.setattr(controller, "deploy", lambda host, ref, **kw: (
        calls.append((host, kw["apply"])) or {"status": "healthy"}
    ))
    monkeypatch.setattr(sys, "argv", ["deploy_fleet.py"])
    assert controller.main() == 0
    assert ("angel", False) in calls
    calls.clear()
    monkeypatch.setattr(sys, "argv", ["deploy_fleet.py", "--apply", "--hosts", "miryam"])
    assert controller.main() == 0
    assert calls == [("miryam", True)]


def test_angel_controller_can_deploy_angel(monkeypatch, tmp_path):
    controller = load_controller()
    enroll = write_enroll(tmp_path, "hosts:\n  angel:\n    target: local\n")
    monkeypatch.setenv("FAMILIA_ENROLL_FILE", str(enroll))
    monkeypatch.setattr(controller, "machine_matches_host", lambda host: host == "angel")
    monkeypatch.setattr(controller, "record", lambda result: None)
    calls = []
    monkeypatch.setattr(controller, "deploy", lambda host, ref, **kw: (
        calls.append((host, kw["apply"])) or {"status": "healthy"}
    ))
    monkeypatch.setattr(sys, "argv", ["deploy_fleet.py", "--apply", "--hosts", "angel"])
    assert controller.main() == 0
    assert calls == [("angel", True)]
