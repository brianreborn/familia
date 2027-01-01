"""On-demand MCP: skip download when the tool is already on PATH."""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import mcp_ondemand as mo


def test_satisfied_zword_when_on_path(monkeypatch, tmp_path):
    bind = tmp_path / "bin"
    bind.mkdir()
    exe = bind / "zword-mcp"
    exe.write_text("#!/bin/sh\ntrue\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(bind))
    ok, reason = mo.satisfied(mo.BUNDLES["zword"])
    assert ok and "PATH" in reason


def test_install_zword_skips_cargo_when_on_path(monkeypatch, tmp_path):
    bind = tmp_path / "bin"
    bind.mkdir()
    exe = bind / "zword-mcp"
    exe.write_text("#!/bin/sh\ntrue\n")
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(bind))
    monkeypatch.chdir(tmp_path)
    mcp_dir = tmp_path / "config" / "mcp"
    mcp_dir.mkdir(parents=True)
    (mcp_dir / "zword.json.orig").write_text(
        '{"mcpServers":{"zword":{"command":"zword-mcp","args":[]}}}\n'
    )
    monkeypatch.setattr(mo, "ROOT", str(tmp_path))
    monkeypatch.setattr(mo, "MCP_DIR", str(mcp_dir))
    monkeypatch.setattr(mo, "try_install", lambda *a, **k: pytest.fail("must not install"))

    assert mo.install_one("zword", dry=False) == 0
    cfg = tmp_path / "config" / "mcp" / "zword.json"
    assert cfg.is_file()
    assert "zword-mcp" in json.loads(cfg.read_text())["mcpServers"]["zword"]["command"]


@pytest.fixture
def fam(tmp_path):
    root = tmp_path / "familia"
    root.mkdir()
    return root


def test_sync_skips_ondemand_pin_by_default(fam, tmp_path):
    """agent-reach is ondemand in pins.txt; default sync must not clone it."""
    import subprocess

    sync = os.path.join(ROOT, "scripts", "sync_pins.py")
    up = tmp_path / "up"
    up.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(up)], check=True, env=os.environ)
    (up / "f").write_text("x")
    subprocess.run(["git", "-C", str(up), "add", "f"], check=True)
    subprocess.run(["git", "-C", str(up), "commit", "-qm", "c"], check=True)
    rev = subprocess.check_output(["git", "-C", str(up), "rev-parse", "HEAD"], text=True).strip()
    pins = fam / "pins.txt"
    pins.write_text(
        "agent-reach\t%s\t%s\tondemand\n" % (rev, up)
    )
    r = subprocess.run([sys.executable, sync, "--root", str(fam), "--dry-run"], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "on-demand" in r.stdout.lower() or "on-demand" in r.stderr.lower()
    assert not (fam / "agent-reach").exists()