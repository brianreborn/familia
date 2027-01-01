"""The bootstrap installer follows the selected branch, not origin/main."""
import os
import platform
import shutil
import select
import subprocess
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLER = os.path.join(ROOT, "install.sh")


def _run_installer(argv, env, timeout=60):
    """Run install.sh on a terminal and accept the one tier prompt."""
    import pty
    pid, fd = pty.fork()
    if pid == 0:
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
    code = os.waitstatus_to_exitcode(status)
    text = buf.decode("utf-8", errors="replace")
    return subprocess.CompletedProcess(argv, code, "", text)


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)


def test_existing_bootstrap_install_tracks_and_updates_selected_branch(tmp_path):
    seed = tmp_path / "seed"
    remote = tmp_path / "remote.git"
    prefix = tmp_path / "familia"
    bootstrap_dir = tmp_path / "bootstrap"
    bootstrap_lib = bootstrap_dir / "install" / "lib"
    bootstrap_lib.mkdir(parents=True)
    bootstrap_installer = bootstrap_dir / "install.sh"
    shutil.copyfile(INSTALLER, bootstrap_installer)
    (bootstrap_lib / "call-oneshot.sh").write_text(
        "call_oneshot() { mkdir -p \"$HOME/.config/familia\"; "
        "printf 'tier=small\\n' > \"$HOME/.config/familia/tier.conf\"; return 0; }\n"
    )
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    git(seed, "config", "user.name", "Installer test")
    git(seed, "config", "user.email", "installer@example.invalid")
    (seed / "scripts").mkdir()
    (seed / "scripts/licenses.py").write_text("raise SystemExit(0)\n")
    (seed / "scripts/configure.sh").write_text("#!/bin/sh\nexit 0\n")
    bootstrap_lib = seed / "install" / "lib"
    bootstrap_lib.mkdir(parents=True)
    (bootstrap_lib / "preliminary-stock.sh").write_text(
        "familia_preliminary_stock() { return 0; }\n"
    )
    (bootstrap_lib / "call-oneshot.sh").write_text(
        "call_oneshot() { return 0; }\n"
    )
    unified = seed / "install" / "unix" / "install.sh"
    unified.parent.mkdir(parents=True)
    unified.write_text('#!/bin/sh\nprintf "called\\n" >> "$INSTALL_PREFIX/unified-called"\n')
    (seed / "main-only").write_text("main\n")
    git(seed, "add", ".")
    git(seed, "commit", "-qm", "initial")
    git(seed, "switch", "-qc", "feature")
    (seed / "feature-only").write_text("feature v1\n")
    git(seed, "add", ".")
    git(seed, "commit", "-qm", "feature v1")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    git(seed, "remote", "add", "origin", str(remote))
    git(seed, "push", "-q", "--all", "origin")

    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ, INSTALL_PREFIX=str(prefix), FAMILIA_REPO_URL=str(remote),
               INSTALL_ACK="yes", INSTALL_NO_START="1", INSTALL_NO_PATH="1",
               HOME=str(home), FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu",
               FAMILIA_ONESHOT_DOWNLOAD="0")
    env.pop("XDG_CONFIG_HOME", None)
    env.pop("FAMILIA_ONESHOT_OUT", None)
    first = _run_installer(["sh", str(bootstrap_installer), "--branch", "feature"], env)
    assert first.returncode == 0, first.stdout + first.stderr
    if platform.system() == "FreeBSD":
        assert (prefix / "unified-called").read_text().splitlines() == ["called"]
    assert "tier=small" in (home / ".config" / "familia" / "tier.conf").read_text(encoding="ascii")
    assert git(prefix, "branch", "--show-current").stdout.strip() == "feature"
    assert git(prefix, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}").stdout.strip() == "origin/feature"

    (seed / "feature-only").write_text("feature v2\n")
    git(seed, "add", "feature-only")
    git(seed, "commit", "-qm", "feature v2")
    git(seed, "push", "-q", "origin", "feature")
    second = _run_installer(["sh", str(bootstrap_installer), "--no-start", "--no-path"], env)
    assert second.returncode == 0, second.stdout + second.stderr
    if platform.system() == "FreeBSD":
        assert (prefix / "unified-called").read_text().splitlines() == ["called", "called"]
    assert git(prefix, "branch", "--show-current").stdout.strip() == "feature"
    assert (prefix / "feature-only").read_text() == "feature v2\n"
