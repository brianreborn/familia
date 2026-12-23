"""Phone-worker serve scripts turn server tools on without a manual name or node type.

Llama Chat agent mode stays off until llama-server is started with a tools grant
(GET /tools is feature_disabled otherwise). The worker writes one script per role.
Swapping the text primary starts the other script; both must already carry the grant.
familia-start still grants nothing when FAMILIA_NODE_TYPE is unset. This path does
not use that variable: the catalog role is the type.
"""
import os
import select
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import validate_graph as VG  # noqa: E402

FULL = ",".join(VG.DEFAULT_SERVER_TOOLS)
TIER = ROOT / "install/lib/model-tier.sh"
SETUP = ROOT / "install/termux/worker/setup.sh"


def _answer_tier(argv, env, timeout=60):
    """Run setup on a terminal and accept the one tier prompt."""
    import pty
    env = dict(env)
    env.setdefault("FAMILIA_ONESHOT_DOWNLOAD", "0")
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(ROOT)
        os.execvpe(argv[0], argv, env)
    buf = b""
    sent = False
    deadline = time.time() + timeout
    try:
        while time.time() < deadline:
            ready, _, _ = select.select([fd], [], [], 0.2)
            if fd not in ready:
                continue
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            if not sent and b"type yes to accept" in buf:
                os.write(fd, b"yes\n")
                sent = True
        else:
            os.kill(pid, 15)
    finally:
        try:
            _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            status = 1
        try:
            os.close(fd)
        except OSError:
            pass
    text = buf.decode("utf-8", errors="replace")
    return subprocess.CompletedProcess(argv, os.waitstatus_to_exitcode(status), "", text)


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


def test_default_grant_is_the_full_server_tool_set():
    assert VG.DEFAULT_SERVER_TOOLS == [
        "read_file", "file_glob_search", "grep_search",
        "exec_shell_command", "write_file", "edit_file", "get_info",
    ]
    for name in ("exec_shell_command", "write_file", "edit_file"):
        assert name in FULL


def test_text_primaries_get_jinja_and_read_only_tools_without_node_type():
    for key in ("minicpm5", "lfm3"):
        flags = launch_flags(key).split()
        assert "--jinja" in flags
        assert flags[flags.index("--tools") + 1] == FULL
        assert "--reasoning-budget" not in flags
    # The swapped-in text primary keeps the grant on its own script, not by inheritance.
    assert "--reasoning" in launch_flags("lfm3").split()
    assert "on" in launch_flags("lfm3").split()


def test_vision_and_audio_get_the_full_grant_audio_disables_jinja():
    vl = launch_flags("lfm3vl").split()
    assert "--jinja" in vl
    assert vl[vl.index("--tools") + 1] == FULL
    audio = launch_flags("lfm3audio").split()
    assert "--no-jinja" in audio and "--jinja" not in audio
    assert audio[audio.index("--tools") + 1] == FULL
    assert "--tools" not in launch_flags("sidecar-router").split()
    assert tools_flags("minicpm5", "example.invalid") == ""
    assert tools_flags("lfm3vl", "localhost").endswith(FULL)
    assert tools_flags("lfm3audio", "example.invalid") == ""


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
    argv = ["sh", str(SETUP), "--no-pkg", "--no-model", "--no-start", "--cpu"]
    env["FAMILIA_RAM_MIB"] = "8192"
    env["FAMILIA_BACKEND"] = "cpu"
    # Small device tier: LFM3 is the default text link too (Brian 2026-12-09). Without this
    # the box's own MemTotal picks the tier.
    env["FW_DEVICE_TIER"] = "small"
    env.pop("XDG_CONFIG_HOME", None)
    env.pop("FAMILIA_ONESHOT_OUT", None)
    r = _answer_tier(argv, env)
    assert r.returncode == 0, r.stderr
    assert "--name" not in argv
    swarm = home / "swarm"
    mini = extra_line(swarm / "serve-text-minicpm5.sh")
    lfm = extra_line(swarm / "serve-text-lfm3.sh")
    assert "--jinja" in mini.split() and mini.split()[mini.split().index("--tools") + 1] == FULL
    assert "--jinja" in lfm.split() and lfm.split()[lfm.split().index("--tools") + 1] == FULL
    assert "--reasoning-budget" not in mini and "--reasoning-budget" not in lfm
    vis = extra_line(swarm / "serve-vision.sh").split()
    aud = extra_line(swarm / "serve-audio.sh").split()
    assert vis[vis.index("--tools") + 1] == FULL and "--jinja" in vis
    assert aud[aud.index("--tools") + 1] == FULL and "--no-jinja" in aud
    for script in swarm.glob("serve-*.sh"):
        text = script.read_text(encoding="utf-8")
        assert "--ui-config-file" in text
        assert "enableMcp" in (swarm / "llama-chat.json").read_text(encoding="utf-8")
    link = swarm / "serve-text.sh"
    assert link.is_symlink()
    assert link.resolve() == (swarm / "serve-text-lfm3.sh").resolve()
    # A saved name exists after a nameless setup, so the next start does not ask.
    assert (home / ".config" / "familia-worker" / "name").is_file()


def _git_commit(path, paths):
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "add", "--", *paths], check=True)
    subprocess.run(
        ["git", "-C", str(path), "-c", "user.email=dev@example.com", "-c", "user.name=worker-test",
         "commit", "-q", "-m", "stub"],
        check=True,
    )


def _worker_env(home, bindir):
    env = os.environ.copy()
    for key in ("FAMILIA_NODE_TYPE", "FW_NAME", "FAMILIA_HOST", "FW_TIER", "FW_MEM_AVAIL_MIB",
                "FAMILIA_RAM_MIB", "FAMILIA_BACKEND", "XDG_CONFIG_HOME", "FAMILIA_ONESHOT_OUT",
                "FW_TIER_LIB", "FW_HOST_LIB"):
        env.pop(key, None)
    env.update({
        "HOME": str(home),
        "FW_HOME": str(home),
        "FAMILIA_ROOT": str(home / "familia"),
        "FW_ALLOW_NON_TERMUX": "1",
        "FW_SKIP_REMOTE_NAMES": "1",
        "FW_NAME_NOPERSIST": "0",
        "FW_ANDROID_ID": "0123456789abcdef",
        "PATH": str(bindir) + os.pathsep + env.get("PATH", ""),
        "GIT_TERMINAL_PROMPT": "0",
        "FAMILIA_RAM_MIB": "2081",
        "FW_MEM_AVAIL_MIB": "2081",
        "FAMILIA_BACKEND": "cpu",
    })
    return env


def _installed_phone(tmp_path, checkout=False):
    """~/familia-worker with lib/, a stale nested checkout, and an overlay that has install/lib.

    checkout=True also puts install/lib and swarm-pull on the parent tree, which is
    what a fresh install needs in order to clone-or-use a full familia tree.
    """
    home = tmp_path / "home"
    home.mkdir()
    worker = home / "familia-worker"
    shutil.copytree(ROOT / "install" / "termux" / "worker", worker)
    shutil.copytree(ROOT / "install" / "lib", worker / "lib")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "gh").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    (bindir / "llama-server").write_text("#!/bin/sh\necho 'version: test'\n", encoding="utf-8")
    os.chmod(bindir / "gh", 0o755)
    os.chmod(bindir / "llama-server", 0o755)
    familia = home / "familia"
    stale = familia / "repo"
    stale.mkdir(parents=True)
    (stale / "README").write_text("old checkout\n", encoding="utf-8")
    _git_commit(stale, ["README"])
    if checkout:
        shutil.copytree(ROOT / "install" / "lib", familia / "install" / "lib")
        swarm_src = familia / "scripts" / "swarm"
        swarm_src.mkdir(parents=True)
        (swarm_src / "swarm-pull").write_text("#!/usr/bin/env python3\nVERSION = 'test'\n", encoding="utf-8")
        _git_commit(familia, ["install", "scripts"])
    overlay = home / ".cache" / "familia-worker-overlay"
    shutil.copytree(ROOT / "install" / "lib", overlay / "install" / "lib")
    _git_commit(overlay, ["install"])
    model_dir = home / ".local" / "share" / "gguf" / "models" / "general"
    model_dir.mkdir(parents=True)
    stub = model_dir / "MiniCPM5-1B-Q4_K_M.gguf"
    stub.write_bytes(b"stub-minicpm")
    (model_dir / "LFM3-1.7B-Uncensored-AD-Q4_K_M.gguf").write_bytes(b"stub-lfm")
    return home, worker, _worker_env(home, bindir), stub


def _repo_dir(env):
    lib = ROOT / "install" / "termux" / "worker" / "lib.sh"
    run_env = os.environ.copy()
    run_env.update(env)
    run_env["LIB"] = str(lib)
    return subprocess.run(
        ["sh", "-c", '. "$LIB"; repo_dir'],
        env=run_env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def test_repo_dir_skips_a_stale_nested_checkout(tmp_path):
    home, _worker, env, _stub = _installed_phone(tmp_path)
    overlay = home / ".cache" / "familia-worker-overlay"
    got = _repo_dir(env)
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == str(overlay)
    assert "fw: repo: %s\n" % overlay in got.stderr
    assert "fw: repo: %s\n" % (home / "familia" / "repo") not in got.stderr


def test_repo_dir_errors_when_no_checkout_has_install_lib(tmp_path):
    home = tmp_path / "home"
    stale = home / "familia" / "repo"
    stale.mkdir(parents=True)
    (stale / "README").write_text("old checkout\n", encoding="utf-8")
    _git_commit(stale, ["README"])
    env = {
        "HOME": str(home),
        "FW_HOME": str(home),
        "FAMILIA_ROOT": str(home / "familia"),
        "FW_OVERLAY_CACHE": str(home / ".cache" / "familia-worker-overlay"),
    }
    got = _repo_dir(env)
    assert got.returncode != 0
    assert got.stdout.strip() == ""
    assert "install/lib" in got.stderr
    assert "no familia checkout" in got.stderr


def test_repo_dir_names_the_clone_target_when_nothing_exists(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {
        "HOME": str(home),
        "FW_HOME": str(home),
        "FAMILIA_ROOT": str(home / "familia"),
        "FW_OVERLAY_CACHE": str(home / ".cache" / "missing-overlay"),
    }
    got = _repo_dir(env)
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == str(home / "familia" / "repo")
    assert "not cloned yet" in got.stderr


@pytest.mark.skipif(not shutil.which("git") or not shutil.which("sh"), reason="needs git and sh")
def test_installed_update_rewrites_serve_scripts_on_low_memory(tmp_path):
    home, worker, env, stub = _installed_phone(tmp_path)
    kept = home / ".config" / "familia" / "tier.conf"
    kept.parent.mkdir(parents=True)
    kept.write_text("tier=small\nkept=1\n", encoding="ascii")
    argv = ["sh", str(worker / "setup.sh"), "--update", "--no-pkg", "--no-model", "--cpu"]
    proc = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    blob = proc.stdout + proc.stderr
    assert "type yes" not in blob
    assert "no official tier" not in blob
    assert "can't cd" not in blob
    assert "keeping the installed models and tier" in blob
    overlay = home / ".cache" / "familia-worker-overlay"
    assert "fw: repo: %s\n" % overlay in blob
    assert "fw: repo: %s\n" % (home / "familia" / "repo") not in blob
    swarm = home / "swarm"
    mini = extra_line(swarm / "serve-text-minicpm5.sh")
    assert "--jinja" in mini.split()
    assert mini.split()[mini.split().index("--tools") + 1] == FULL
    assert "--reasoning-budget" not in mini
    assert kept.read_text(encoding="ascii") == "tier=small\nkept=1\n"
    assert stub.read_bytes() == b"stub-minicpm"


@pytest.mark.skipif(not shutil.which("git") or not shutil.which("sh"), reason="needs git and sh")
def test_installed_fresh_setup_offers_the_phone_tier(tmp_path):
    home, worker, env, stub = _installed_phone(tmp_path, checkout=True)
    argv = ["sh", str(worker / "setup.sh"), "--no-pkg", "--no-model", "--no-start", "--cpu"]
    proc = _answer_tier(argv, env)
    assert proc.returncode == 0, proc.stderr
    assert "type yes" in proc.stderr
    assert "tier=phone" in proc.stderr
    assert "LFM3-coder" in proc.stderr and "LFM3-Omni" in proc.stderr
    conf = (home / ".config" / "familia" / "tier.conf").read_text(encoding="ascii")
    assert "tier=phone" in conf
    assert "stack=LFM3-coder,LFM3-chat,LFM3-DFlash2,LFM3-VL,LFM3-Omni" in conf
    mini = extra_line(home / "swarm" / "serve-text-minicpm5.sh")
    assert "--jinja" in mini.split()
    assert mini.split()[mini.split().index("--tools") + 1] == FULL
    assert stub.read_bytes() == b"stub-minicpm"


def test_update_reports_a_stale_checkout_instead_of_exiting_quietly(tmp_path):
    home = tmp_path / "home"
    worker = home / "familia-worker"
    worker.mkdir(parents=True)
    for name in ("update.sh", "setup.sh", "lib.sh", "doctor.sh"):
        shutil.copy(ROOT / "install" / "termux" / "worker" / name, worker / name)
    stale = home / "familia" / "repo"
    stale.mkdir(parents=True)
    (stale / "README").write_text("old checkout\n", encoding="utf-8")
    _git_commit(stale, ["README"])
    bindir = tmp_path / "bin"
    bindir.mkdir()
    env = _worker_env(home, bindir)
    proc = subprocess.run(
        ["sh", str(worker / "update.sh"), "--no-fetch"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode != 0
    assert proc.stderr.strip() != ""
    assert "install/lib" in proc.stderr
    assert "source_tier 2>/dev/null" not in (worker / "update.sh").read_text(encoding="utf-8")


def test_phone_role_graph_reproduces_worker_flags(tmp_path):
    """The serve scripts exec start_graph.py: the role graph yields today's sampler, tuning and tools."""
    import subprocess, sys
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = tmp_path / "graph-phone.yaml"
    flags = ("--jinja --temp 0.1 --top-p 1.0 --top-k 50 --min-p 0.0 --repeat-penalty 1.1 --repeat-last-n 64 "
             "--no-reasoning-preserve -ctk f16 -ctv f16 --tools read_file,get_info --reasoning off -b 512 -ub 256 -t 3")
    subprocess.run([sys.executable, os.path.join(repo, "install/termux/worker/phone_graph.py"), "--repo", repo, "--out", str(out),
                    "--role", "text-lfm3", "--key", "lfm3", "--model", str(tmp_path / "m.gguf"), "--port", "18114",
                    "--ctx", "16384", "--ngl", "0", "--bin", "/usr/bin/llama-server", "--flags", flags], check=True,
                   env=dict(os.environ, HOME=str(tmp_path)))
    r = subprocess.run([sys.executable, os.path.join(repo, "scripts/validate_graph.py"), "--no-files", "--graph", str(out),
                        "--host", "phone", "--args", "text-lfm3"], capture_output=True, text=True, env=dict(os.environ, HOME=str(tmp_path)))
    argv = r.stdout.split()
    assert r.returncode == 0, r.stderr
    for want in ("--repeat-last-n", "64", "--tools", "read_file,get_info", "-ub", "256", "--reasoning", "off", "--repeat-penalty", "1.1", "-t", "3", "--alias", "text-lfm3"):
        assert want in argv, want
