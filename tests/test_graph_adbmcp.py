"""graph.yaml declares hermes-lab adb MCP (docs/android-adb-mcp.md)."""
import copy
import os
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import hermes_harness as hh  # noqa: E402
from graph_types import validate_types  # noqa: E402

GRAPH = yaml.safe_load(open(os.path.join(ROOT, "graph.yaml")))


def test_stock_graph_adb_mcp_schema():
    errs = [e for e in validate_types(GRAPH) if ".mcp.adb" in e or "hermes-lab.mcp" in e]
    assert not errs, errs


def test_render_hermes_lab_keeps_mcp_adb_toolset(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ADB_PATH", "/opt/android/platform-tools/adb")
    monkeypatch.setenv("ADBMCP_ALLOWED_DEVICES", "emulator-5554")
    g = copy.deepcopy(GRAPH)
    g["agents"]["hermes-lab"]["prompt_profile"] = "lean"
    home, *_ = hh.render(g, "hermes-lab", user_cfg_path=str(tmp_path / "none.yaml"))
    cfg = yaml.safe_load(open(os.path.join(home, "config.yaml")))
    assert "adb" in (cfg.get("mcp_servers") or {})
    cli = (cfg.get("platform_toolsets") or {}).get("cli") or []
    assert "mcp-adb" in cli
    allow = hh.mcp_env_allowlist(g["agents"]["hermes-lab"])
    assert set(allow) == {"ADB_PATH", "ADBMCP_ALLOWED_DEVICES"}