"""Updating the running installer continues once with the updated script."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHELLS = [s for s in ("/bin/sh", "/bin/bash") if os.path.exists(s)]


class Fixture:
    def __init__(self, tmp_path, rel, shell):
        self.tmp = tmp_path
        self.rel = rel
        self.shell = shell
        self.unix = rel == "install/unix/install.sh"
        self.flag = "FAMILIA_UNIX_INSTALLER_REEXEC" if self.unix else "FAMILIA_INSTALLER_REEXEC"
        home = tmp_path / "home"
        home.mkdir()
        self.env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("FAMILIA_", "INSTALL_", "FEELD_", "GIT_"))
            and k != "AUTO_DEPS"
        }
        self.env.update({
            "HOME": str(home),
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "TMPDIR": str(tmp_path),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
            "TEST_LOG": str(tmp_path / "log"),
            "TEST_RESULT": str(tmp_path / "result.json"),
        })

        self.hermes_origin = tmp_path / "hermes-origin"
        self.init(self.hermes_origin)
        self.old_pin = self.commit(self.hermes_origin, "old")
        self.new_pin = self.commit(self.hermes_origin, "new")

        self.origin = tmp_path / "origin"
        self.init(self.origin)
        deps = self.origin / "install" / "deps.sh"
        deps.parent.mkdir(parents=True)
        deps.write_text("#!/bin/sh\nexit 0\n")
        self.write_version("old", self.old_pin)
        self.commit(self.origin, "initial installer")

        self.prefix = tmp_path / "scratch prefix"
        if self.unix:
            self.repo = self.prefix / "src" / "familia"
            self.repo.parent.mkdir(parents=True)
        else:
            self.repo = self.prefix
        self.git(tmp_path, "clone", "-q", str(self.origin), str(self.repo))
        self.hermes = self.prefix / "src" / "hermes-agent"
        self.hermes.parent.mkdir(parents=True, exist_ok=True)
        self.git(tmp_path, "clone", "-q", str(self.hermes_origin), str(self.hermes))
        self.git(self.hermes, "checkout", "-q", "--detach", self.old_pin)

    def git(self, cwd, *args):
        return subprocess.run(
            ["git", *args], cwd=cwd, env=self.env, text=True,
            capture_output=True, check=True, timeout=30,
        ).stdout.strip()

    def init(self, path):
        path.mkdir()
        self.git(path, "init", "-q", "-b", "main")

    def commit(self, path, message):
        if path == getattr(self, "hermes_origin", None):
            (path / "version").write_text(message)
        self.git(path, "add", "-A")
        self.git(path, "commit", "-q", "-m", message)
        return self.git(path, "rev-parse", "HEAD")

    def write_version(self, version, pin):
        source = (ROOT / self.rel).read_text()
        end_marker = "# Installer reexecution: end\n"
        head = source[:source.index(end_marker) + len(end_marker)]
        first, rest = head.split("\n", 1)
        record = (
            "echo " + version + ' >> "$TEST_LOG"\n'
            + r"""python3 - "$@" <<'ARGS'""" + "\n"
            + "import json, os, sys\n"
            + "with open(os.environ['TEST_RESULT'] + '.args', 'w') as f:\n"
            + "    json.dump(sys.argv[1:], f)\n"
            + "ARGS\n"
        )
        head = first + "\n" + record + rest
        if version == "new":
            # Shift byte offsets before the update, as a real release can do.
            head = head.replace(
                "# Installer reexecution: begin\n",
                ("# updated release padding " + "x" * 80 + "\n") * 100
                + "# Installer reexecution: begin\n",
                1,
            )
        tail = ["VERSION_SEEN=" + version]
        if self.unix:
            start = source.index("# Auto-install Hermes Agent")
            end = source.index("# Generate API key at ", start)
            tail.extend(["RUNTIME=1", source[start:end], "TEST_NAME=$NAME"])
        else:
            tail.extend(["TEST_NAME=$FAMILIA_CHANNEL"])
        tail.append(
            'python3 - "$PREFIX" "$VERSION_SEEN" "$TEST_NAME" "${'
            + self.flag + ':-}" "${INSTALL_ACK:-}" "$@" <<\'PY\'\n'
            'import json, os, sys\n'
            'with open(os.environ["TEST_RESULT"], "w") as f:\n'
            '    json.dump(sys.argv[1:], f)\n'
            'PY\n'
        )
        script = self.origin / self.rel
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(head + "\n".join(tail) + "\n")
        pins = self.origin / "config" / "hermes-agent.pins.json"
        pins.parent.mkdir(parents=True, exist_ok=True)
        pins.write_text(json.dumps({"channels": {"bleeding": {"commit": pin}}}))

    def update(self):
        self.write_version("new", self.new_pin)
        return self.commit(self.origin, "updated installer")

    def args(self):
        args = ["--yes", "--no-start", "--no-path", "--branch", "main"]
        if self.unix:
            args += [
                "--prefix", str(self.prefix),
                "--name", "quote's \"double\" $HOME * " + chr(92) + " end\n",
                "--force-host",
                "--build", "",
            ]
        else:
            args += ["--channel", "stable"]
        return args

    def run(self, script=None, extra_env=None):
        env = dict(self.env)
        env["INSTALL_PREFIX"] = str(self.prefix)
        env["FAMILIA_HERMES_WEBAPP"] = "0"
        if extra_env:
            env.update(extra_env)
        target = script or self.rel
        return subprocess.run(
            [self.shell, str(target), *self.args()],
            cwd=self.repo, env=env, text=True, capture_output=True,
            stdin=subprocess.DEVNULL, timeout=60,
        )

    def result(self, run):
        assert run.returncode == 0, run.stdout + "\n" + run.stderr
        return json.loads(Path(self.env["TEST_RESULT"]).read_text())

    def log(self):
        p = Path(self.env["TEST_LOG"])
        return p.read_text().splitlines() if p.exists() else []


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("rel", ["install/unix/install.sh", "install.sh"])
def test_single_run_reexecutes_updated_installer(tmp_path, rel, shell):
    f = Fixture(tmp_path, rel, shell)
    updated = f.update()
    run = f.run()
    result = f.result(run)
    assert f.log() == ["old", "new"], run.stderr
    assert run.stderr.count("restarting with the new installer") == 1
    name = f.args()[f.args().index("--name") + 1] if f.unix else "stable"
    assert result[:3] == [str(f.prefix), "new", name]
    assert result[3] == ""  # The guard must not leak into child processes.
    actual_args = json.loads(Path(f.env["TEST_RESULT"] + ".args").read_text())
    assert actual_args == f.args()
    assert f.git(f.repo, "rev-parse", "HEAD") == updated
    if f.unix:
        assert f.git(f.hermes, "rev-parse", "HEAD") == f.new_pin


@pytest.mark.parametrize("rel", ["install/unix/install.sh", "install.sh"])
def test_unchanged_checkout_does_not_reexecute(tmp_path, rel):
    f = Fixture(tmp_path, rel, "/bin/sh")
    result = f.result(f.run())
    assert f.log() == ["old"]
    assert result[1] == "old"


@pytest.mark.parametrize("rel", ["install/unix/install.sh", "install.sh"])
def test_reexecution_guard_prevents_another_restart(tmp_path, rel):
    f = Fixture(tmp_path, rel, "/bin/sh")
    initial = f.git(f.repo, "rev-parse", "HEAD")
    f.update()
    run = f.run(extra_env={f.flag: "1"})
    result = f.result(run)
    assert f.log() == ["old"]
    assert "restarting with the new installer" not in run.stderr
    assert result[3] == ""
    assert f.git(f.repo, "rev-parse", "HEAD") == initial


@pytest.mark.parametrize("rel", ["install/unix/install.sh", "install.sh"])
def test_standalone_installer_continues_after_updating(tmp_path, rel):
    f = Fixture(tmp_path, rel, "/bin/sh")
    standalone = tmp_path / "downloaded.sh"
    shutil.copyfile(f.repo / rel, standalone)
    updated = f.update()
    result = f.result(f.run(script=standalone))
    assert f.log() == ["old"]
    assert result[1] == "old"
    assert f.git(f.repo, "rev-parse", "HEAD") == updated
