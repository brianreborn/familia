"""Startup tool-set regressions (lessons-learned: tools missing at startup). Other Grok Bot ASSIST."""
import os, sys, yaml
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import hermes_harness as hh


def test_env_refs_survive_strip():
    d = []
    out = hh.strip_secrets({"gh": {"command": "x", "env": {"GITHUB_TOKEN": "${GITHUB_TOKEN}"},
                                   "headers": {"Authorization": "Bearer ${T}"}, "api_key": "sk-real"}}, d, "mcp_servers.")
    assert out["gh"]["env"] == {"GITHUB_TOKEN": "${GITHUB_TOKEN}"}
    assert out["gh"]["headers"] == {"Authorization": "Bearer ${T}"}
    assert "api_key" not in out["gh"] and d == ["mcp_servers.gh.api_key"]


def test_literal_secret_still_stripped():
    assert hh.strip_secrets({"token": "abc", "headers": {"Authorization": "Bearer abc"}}) == {"headers": {}}


def test_lean_keeps_inherited_mcp_toolsets():
    cfg = {"platform_toolsets": {"cli": ["terminal", "browser"]}, "mcp_servers": {"x": {"command": "y"}}}
    assert hh.lean_toolsets(cfg, keep=["mcp-x"]) == ["terminal", "mcp-x"]


def test_preflight_names_missing_env_without_values():
    cfg = {"platform_toolsets": {"cli": ["terminal"]},
           "mcp_servers": {"gh": {"command": "g", "env": {"TOK": "${TOK}"}}}}
    p = hh.mcp_startup_problems(cfg, ["mcp_servers.gh.password"], environ={})
    assert any("TOK is unset" in m for m in p)
    assert any("mcp-gh not in" in m for m in p)
    assert any("password stripped" in m for m in p)
    assert hh.mcp_startup_problems({"mcp_servers": {"gh": {"command": "g", "env": {"TOK": "${TOK}"}}}},
                                   environ={"TOK": "1"}) == []
