"""Box dogfood coder must emit --tools all when server_tools: all is set (H4 default is read-only)."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import validate_graph as vg


def test_dogfood_coder_server_tools_all():
    g = vg.load(os.path.join(ROOT, "graph.yaml"))
    n = g["nodes"]["dogfood-coder"]
    assert n["host"] == "box" and n["status"] == "active"
    assert n["server_tools"] == "all"
    assert vg.tool_policy(g, "dogfood-coder") == "all"
    argv = vg.tools_argv(g, "dogfood-coder")
    assert argv[:2] == ["--tools", "all"]
    # write and shell tools are not in the default read-only grant
    assert "exec_shell_command" not in ",".join(vg.READ_ONLY_TOOLS)
    assert "write_file" not in vg.READ_ONLY_TOOLS
    assert "edit_file" not in vg.READ_ONLY_TOOLS


def test_dogfood_decision_stays_without_server_tools():
    g = vg.load(os.path.join(ROOT, "graph.yaml"))
    assert "server_tools" not in g["nodes"]["dogfood-decision"]
    assert vg.tool_policy(g, "dogfood-decision") == []
    assert vg.tools_argv(g, "dogfood-decision") == []
