"""The bootstrap installer follows the selected branch, not origin/main."""
import os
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
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    git(seed, "config", "user.name", "Installer test")
    git(seed, "config", "user.email", "installer@example.invalid")
    (seed / "scripts").mkdir()
    (seed / "scripts/licenses.py").write_text("raise SystemExit(0)\n")
    (seed / "scripts/configure.sh").write_text("#!/bin/sh\nexit 0\n")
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
               HOME=str(home), FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu")
    env.pop("XDG_CONFIG_HOME", None)
    env.pop("FAMILIA_ONESHOT_OUT", None)
    first = _run_installer(["sh", INSTALLER, "--branch", "feature"], env)
    assert first.returncode == 0, first.stdout + first.stderr
    assert "tier=small" in (home / ".config" / "familia" / "tier.conf").read_text(encoding="ascii")
    assert git(prefix, "branch", "--show-current").stdout.strip() == "feature"
    assert git(prefix, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}").stdout.strip() == "origin/feature"

    (seed / "feature-only").write_text("feature v2\n")
    git(seed, "add", "feature-only")
    git(seed, "commit", "-qm", "feature v2")
    git(seed, "push", "-q", "origin", "feature")
    second = _run_installer(["sh", INSTALLER, "--no-start", "--no-path"], env)
    assert second.returncode == 0, second.stdout + second.stderr
    assert git(prefix, "branch", "--show-current").stdout.strip() == "feature"
    assert (prefix / "feature-only").read_text() == "feature v2\n"
