"""Phone-worker serve scripts turn server tools on without a manual name or node type.

Llama Chat agent mode stays off until llama-server is started with a tools grant
(GET /tools is feature_disabled otherwise). The worker writes one script per role.
Swapping the text primary starts the other script; both must already carry the grant.
familia-start still grants nothing when FAMILIA_NODE_TYPE is unset. This path does
not use that variable: the catalog role is the type.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import validate_graph as VG  # noqa: E402

READ_ONLY = ",".join(VG.READ_ONLY_TOOLS)
TIER = ROOT / "install/lib/model-tier.sh"
SETUP = ROOT / "install/termux/worker/setup.sh"


def _sh(script, extra=None):
    env = os.environ.copy()
    env.pop("FAMILIA_NODE_TYPE", None)
    env.pop("FW_NAME", None)
    env.pop("FAMILIA_HOST", None)
    env["MODEL_TIER_SH"] = str(TIER)
    env["FW_SKIP_REMOTE_NAMES"] = "1"
    if extra:
        env.update(extra)
    return subprocess.run(
        ["sh", "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def launch_flags(key):
    r = _sh('. "$MODEL_TIER_SH"; launch_flags "$KEY"', {"KEY": key})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def tools_flags(key, bind):
    r = _sh('. "$MODEL_TIER_SH"; tools_flags "$KEY" "$BIND"', {"KEY": key, "BIND": bind})
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def extra_line(script):
    for line in Path(script).read_text(encoding="utf-8").splitlines():
        if line.startswith('EXTRA="') and line.endswith('"'):
            return line[len('EXTRA="'):-1]
    raise AssertionError("no EXTRA assignment in %s" % script)


def test_read_only_grant_matches_graph_policy():
    assert VG.READ_ONLY_TOOLS == ["read_file", "file_glob_search", "grep_search", "get_info"]
    for banned in ("exec_shell_command", "write_file", "edit_file"):
        assert banned not in READ_ONLY


def test_text_primaries_get_jinja_and_read_only_tools_without_node_type():
    for key in ("minicpm5", "lfm3"):
        flags = launch_flags(key).split()
        assert "--jinja" in flags
        assert flags[flags.index("--tools") + 1] == READ_ONLY
        assert "--reasoning-budget" not in flags
    # The swapped-in text primary keeps the grant on its own script, not by inheritance.
    assert "--reasoning" in launch_flags("lfm3").split()
    assert "on" in launch_flags("lfm3").split()


def test_vision_audio_and_sidecar_get_no_server_tools():
    vl = launch_flags("lfm3vl").split()
    assert "--jinja" in vl and "--tools" not in vl
    audio = launch_flags("lfm3audio").split()
    assert "--tools" not in audio and "--jinja" not in audio and "--no-jinja" not in audio
    assert "--tools" not in launch_flags("sidecar-router").split()
    assert tools_flags("minicpm5", "example.invalid") == ""
    assert tools_flags("minicpm5", "localhost").endswith(READ_ONLY)


def test_swarm_pull_chat_request_sends_neither_tools_nor_tool_choice():
    text = (ROOT / "scripts/swarm/swarm-pull").read_text(encoding="utf-8")
    start = text.index("def model_http")
    chunk = text[start:text.index("body = json.dumps", start)]
    assert '"tools"' not in chunk
    assert "tool_choice" not in chunk


def test_swap_scripts_exec_the_generated_file_rather_than_a_new_argv():
    for name in ("start.sh", "ensure-role.sh"):
        body = (ROOT / "install/termux/worker" / name).read_text(encoding="utf-8")
        assert 'nohup "$_script"' in body
        assert "llama-server -m" not in body


@pytest.mark.skipif(not shutil.which("git") or not shutil.which("sh"), reason="needs git and sh")
def test_setup_writes_tool_grants_for_both_text_scripts_without_a_name(tmp_path):
    home = tmp_path / "home"
    state = tmp_path / "state"
    repo = tmp_path / "familia" / "repo"
    bindir = tmp_path / "bin"
    home.mkdir()
    state.mkdir()
    bindir.mkdir()
    (repo / "scripts" / "swarm").mkdir(parents=True)
    (repo / "scripts" / "swarm" / "swarm-pull").write_text("#!/usr/bin/env python3\nVERSION = 'test'\n", encoding="utf-8")
    # The worker sources install/lib from the familia checkout when that tree has it.
    shutil.copytree(ROOT / "install" / "lib", repo / "install" / "lib")
    (bindir / "gh").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (bindir / "llama-server").write_text("#!/bin/sh\necho 'version: test'\n", encoding="utf-8")
    os.chmod(bindir / "gh", 0o755)
    os.chmod(bindir / "llama-server", 0o755)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "scripts/swarm/swarm-pull"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=dev@example.com", "-c", "user.name=worker-test",
         "commit", "-q", "-m", "stub"],
        check=True,
    )
    env = os.environ.copy()
    env.pop("FAMILIA_NODE_TYPE", None)
    env.pop("FW_NAME", None)
    env.pop("FAMILIA_HOST", None)
    env.update({
        "HOME": str(home),
        "FW_HOME": str(home),
        "XDG_STATE_HOME": str(state),
        "FAMILIA_ROOT": str(tmp_path / "familia"),
        "FW_ALLOW_NON_TERMUX": "1",
        "FW_SKIP_REMOTE_NAMES": "1",
        "FW_NAME_NOPERSIST": "0",
        "PATH": str(bindir) + os.pathsep + env.get("PATH", ""),
        "GIT_TERMINAL_PROMPT": "0",
    })
    r = subprocess.run(
        ["sh", str(SETUP), "--no-pkg", "--no-model", "--no-start", "--cpu"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    assert "--name" not in r.args
    swarm = home / "swarm"
    mini = extra_line(swarm / "serve-text-minicpm5.sh")
    lfm = extra_line(swarm / "serve-text-lfm3.sh")
    assert "--jinja" in mini.split() and mini.split()[mini.split().index("--tools") + 1] == READ_ONLY
    assert "--jinja" in lfm.split() and lfm.split()[lfm.split().index("--tools") + 1] == READ_ONLY
    assert "--reasoning-budget" not in mini and "--reasoning-budget" not in lfm
    for role in ("vision", "audio"):
        assert "--tools" not in extra_line(swarm / ("serve-%s.sh" % role)).split()
    link = swarm / "serve-text.sh"
    assert link.is_symlink()
    assert link.resolve() == (swarm / "serve-text-minicpm5.sh").resolve()
    # A saved name exists after a nameless setup, so the next start does not ask.
    assert (home / ".config" / "familia-worker" / "name").is_file()
