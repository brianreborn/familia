from pathlib import Path

import yaml


def test_fleet_deploy_only_uses_its_deployment_triggers():
    path = Path(__file__).resolve().parents[1] / ".github/workflows/fleet-deploy.yml"
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    triggers = workflow.get("on", workflow.get(True))
    assert set(triggers) == {"workflow_run", "workflow_dispatch"}
    assert triggers["workflow_run"] == {"workflows": ["tests"], "types": ["completed"]}
    condition = workflow["jobs"]["deploy"]["if"]
    assert "github.event.workflow_run.conclusion == 'success'" in condition
    assert "github.event.workflow_run.head_branch == 'main'" in condition
