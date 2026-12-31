"""Entry points stay callable, and one installer invocation includes the one-shot step."""
import os
import platform
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run(args, **env):
    e = os.environ.copy()
    e.update(env)
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, env=e, timeout=60)


def _text(rel):
    return open(os.path.join(ROOT, rel), encoding="utf-8").read()


def test_help_and_unknown_flags():
    scripts = [
        "install.sh",
        "install/unix/install.sh",
        "install/linux/install.sh",
        "install/termux/install.sh",
        "install/freebsd/install-familia.sh",
        "install/lib/oneshot.sh",
        "install/termux/bootstrap.sh",
    ]
    for rel in scripts:
        if rel.endswith("bootstrap.sh"):
            continue
        ok = _run(["sh", rel, "--help"])
        assert ok.returncode == 0, (rel, ok.stderr)
        bad = _run(["sh", rel, "--not-a-real-flag"])
        assert bad.returncode != 0, rel


def test_bootstrap_stays_download_then_run():
    text = _text("install/termux/bootstrap.sh")
    assert "curl -fsSLo" in text or 'curl -fL' in text
    assert "exec sh" in text
    assert "| sh" not in text and "|sh" not in text


def test_prefixes_are_unchanged():
    assert "INSTALL_PREFIX:-$HOME/familia" in _text("install.sh")
    assert "FAMILIA_PREFIX:-$HOME/.local/share/familia" in _text("install/linux/install.sh")
    assert "FAMILIA_PREFIX:-$HOME/familia" in _text("install/termux/install.sh")
    assert "FAMILIA_PREFIX:-$HOME/.local/share/familia" in _text("install/freebsd/install-familia.sh")
    assert "LOCALAPPDATA" in _text("install/windows/install.ps1")
    unix = _text("install/unix/install.sh")
    assert "--prefix" in unix and "DEFAULT_PREFIX=" in unix


def test_legacy_flags_still_parsed():
    unix = _text("install/unix/install.sh")
    for flag in ("--prefix", "--uninstall", "--purge", "--name", "--build", "--no-runtime",
                 "--no-pgo", "--no-hermes", "--systemd", "--no-wakelock", "--sshd",
                 "--force-host", "--allow-root", "--yes", "--no-path", "--no-start"):
        assert flag in unix
    linux = _text("install/linux/install.sh")
    for flag in ("--dry-run", "--uninstall", "--name", "--build", "--no-runtime", "--systemd",
                 "--force-host", "--yes", "--allow-root", "--no-path", "--channel"):
        assert flag in linux
    win = _text("install/windows/install.ps1")
    for flag in ("DryRun", "Uninstall", "Purge", "Prefix", "Name", "NoRuntime", "ForceHost",
                 "LogonTask", "Yes", "NoPath"):
        assert flag in win
    bat = _text("scripts/windows/start.bat")
    for flag in ("--host", "--port", "--api-key", "--api-key-file", "FAMILIA_BIND", "FAMILIA_PORT"):
        assert flag in bat
    assert "refuses argv overrides" in bat


def test_unix_no_start_still_prepares_runtime_and_fails_closed_on_freebsd():
    unix = _text("install/unix/install.sh")
    assert 'if [ "$RUNTIME" = 1 ]; then' in unix
    assert 'if [ "$RUNTIME" = 1 ] && [ "$NO_START" != 1 ]; then' not in unix
    assert "FreeBSD llama.cpp source build failed" in unix
    assert "FreeBSD llama.cpp build did not produce an executable llama-server" in unix
    assert 'die "code-bootstraps-llama.cpp/scripts/build-linux.sh is missing' in unix
    assert "familia_generate_host_graph_checked" in unix
    assert "FAMILIA_START_GRAPH" in unix
    assert "would start the resolved host graph after install" in unix
    top = _text("install.sh")
    assert '"$(uname -s 2>/dev/null || echo unknown)" = FreeBSD' in top
    assert 'sh "$PREFIX/install/unix/install.sh" --yes --no-start --no-path' in top


def test_explicit_graph_generation_failures_are_shared_across_installers():
    shared = _text("install/lib/auto-install.sh")
    assert "familia_generate_host_graph_checked()" in shared
    assert 'if [ -n "${FAMILIA_HOST:-}" ]; then' in shared
    for rel in ("install/unix/install.sh", "install/linux/install.sh", "install/termux/install.sh"):
        assert "familia_generate_host_graph_checked" in _text(rel), rel


def test_angel_reinstall_script_uses_unix_installer_and_checks_real_graph():
    script = _text("scripts/reinstall-angel-lfm3-dflash2.sh")
    assert "install/unix/install.sh" in script
    assert "FAMILIA_HOST=angel FAMILIA_BACKEND=auto" in script
    assert "FAMILIA_START_GRAPH=yes" in script
    assert "--yes --no-path" in script
    assert "generated/graph-angel.yaml" in script
    assert "http://127.0.0.1:18080/health" in script
    assert "authenticated graph inference failed" in script


def test_installers_call_the_one_shot_step():
    for rel in ("install.sh", "install/unix/install.sh", "install/linux/install.sh",
                "install/termux/install.sh", "install/freebsd/install-familia.sh",
                "install/termux/worker/setup.sh"):
        assert "call_oneshot" in _text(rel), rel
    assert "oneshot.py" in _text("install/windows/install.ps1")
    assert "HERMES_ACCEPT_LICENSES:-1" in _text("install/lib/call-oneshot.sh")
    goals = _text("scripts/setup_goals.sh")
    assert 'exec sh "$inst"' in goals
    assert "Skipped install" not in goals


def test_linux_dry_run_is_one_pass(tmp_path):
    if platform.system() != "Linux":
        import pytest
        pytest.skip("the legacy Linux installer intentionally refuses non-Linux hosts")
    env_prefix = str(tmp_path / "prefix")
    r = _run(["sh", "install/linux/install.sh", "--dry-run", "--no-runtime", "--name", "testhost",
              "--branch", "feat/llama.cpp-0.7.0"],
             FAMILIA_PREFIX=env_prefix, FAMILIA_BIN_DIR=str(tmp_path / "bin"),
             FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "[dry-run] git clone -q --branch feat/llama.cpp-0.7.0" in r.stderr
    assert "[dry-run] one-shot graph:" in r.stderr
    assert "type yes" not in r.stdout and "type yes" not in r.stderr


def test_root_and_unix_dry_run_mention_the_one_shot(tmp_path):
    r = _run(["sh", "install.sh", "--dry-run"], HOME=str(tmp_path),
             FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "one-shot graph" in r.stderr
    r = _run(["sh", "install/unix/install.sh", "--dry-run", "--no-start", "--name", "angel"], HOME=str(tmp_path),
             FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "[dry-run] one-shot graph:" in r.stderr
    if platform.system() == "FreeBSD":
        assert "[dry-run] FreeBSD runtime source build uses FAMILIA_BACKEND=cpu even with --no-start" in r.stderr


def test_menu_is_a_front_end():
    items = _text("scripts/menu-items.txt")
    assert "setup.first-time|Set up|" in items
    assert "sh scripts/setup_goals.sh first-time" in items
    assert "sh install/lib/oneshot.sh" in items
    assert "sh install/termux/worker/setup.sh" in items
    assert "model_pick.py menu" not in items
    assert "configure.sh --interactive" not in items
