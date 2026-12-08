"""allow_elevated_tools: the router opt-in and its menu toggle (#199). Off by default, typed confirmation."""
import os
import pty
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "elevated_tools.py"
sys.path.insert(0, str(ROOT / "scripts"))
import elevated_tools as ET  # noqa: E402


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("FAMILIA_ALLOW_ELEVATED_TOOLS", raising=False)
    return tmp_path


def run_tty(args, typed, home):
    """Run the script with a real pseudo-terminal as stdin; `typed` is what the user types."""
    master, slave = pty.openpty()
    os.write(master, typed.encode())
    env = dict(os.environ, XDG_CONFIG_HOME=str(home))
    env.pop("FAMILIA_ALLOW_ELEVATED_TOOLS", None)
    try:
        r = subprocess.run([sys.executable, str(SCRIPT), *args], stdin=slave, capture_output=True, text=True,
                           timeout=30, env=env)
    finally:
        os.close(master)
        os.close(slave)
    return r


def test_off_by_default(home):
    assert ET.source() is None and not ET.enabled()
    assert "OFF" in subprocess.run([sys.executable, str(SCRIPT), "status"], capture_output=True, text=True,
                                   env=dict(os.environ, XDG_CONFIG_HOME=str(home))).stdout


def test_enable_shows_the_plain_warning_and_needs_the_typed_word(home):
    r = run_tty(["enable"], "ENABLE\n", home)
    assert r.returncode == 0, r.stderr
    for phrase in ("RUN COMMANDS or WRITE FILES", "valid key", "any text a model reads", "off by default"):
        assert phrase in r.stdout, phrase
    p = Path(ET.setting_path({"XDG_CONFIG_HOME": str(home)}))
    assert p.read_text().startswith("enabled") and (p.stat().st_mode & 0o777) == 0o600
    assert ET.source({"XDG_CONFIG_HOME": str(home)}).startswith("file ")


@pytest.mark.parametrize("typed", ["\n", "yes\n", "enable\n", "ENABLE now\n", "y\n"])
def test_anything_but_the_exact_word_cancels(home, typed):
    r = run_tty(["enable"], typed, home)
    assert r.returncode == 1 and "Cancelled" in r.stdout
    assert not Path(ET.setting_path({"XDG_CONFIG_HOME": str(home)})).exists()


def test_enable_without_a_terminal_changes_nothing(home):
    r = subprocess.run([sys.executable, str(SCRIPT), "enable"], input="ENABLE\n", capture_output=True, text=True,
                       env=dict(os.environ, XDG_CONFIG_HOME=str(home)))
    assert r.returncode == 2 and "needs a terminal" in r.stderr
    assert not Path(ET.setting_path({"XDG_CONFIG_HOME": str(home)})).exists()


def test_no_bypass_flag(home):
    for flag in ("--yes", "-y", "--force", "--assume-yes"):
        r = run_tty(["enable", flag], "", home)
        assert not Path(ET.setting_path({"XDG_CONFIG_HOME": str(home)})).exists(), flag


def test_disable_removes_the_file_and_reports_other_sources(home):
    run_tty(["enable"], "ENABLE\n", home)
    r = run_tty(["disable"], "", home)
    assert r.returncode == 0 and "OFF" in r.stdout and ET.source({"XDG_CONFIG_HOME": str(home)}) is None
    assert "Restart the router" in r.stdout          # a running router keeps its compiled policy (Systems R3)
    run_tty(["enable"], "ENABLE\n", home)
    env = dict(os.environ, XDG_CONFIG_HOME=str(home), FAMILIA_ALLOW_ELEVATED_TOOLS="1")
    r = subprocess.run([sys.executable, str(SCRIPT), "disable"], capture_output=True, text=True, env=env)
    assert r.returncode == 1 and "still ON" in r.stdout and "Restart the router" in r.stdout


def test_toggle_on_then_off(home):
    assert run_tty(["toggle"], "ENABLE\n", home).returncode == 0
    assert ET.enabled({"XDG_CONFIG_HOME": str(home)})
    r = run_tty(["toggle"], "y\n", home)
    assert r.returncode == 0 and not ET.enabled({"XDG_CONFIG_HOME": str(home)})


def test_sources(home):
    assert ET.source({"XDG_CONFIG_HOME": str(home)}, {"allow_elevated_tools": True}) == "routes.yaml"
    assert "FAMILIA_ALLOW_ELEVATED_TOOLS" in ET.source({"XDG_CONFIG_HOME": str(home), "FAMILIA_ALLOW_ELEVATED_TOOLS": "1"})
    assert ET.source({"XDG_CONFIG_HOME": str(home)}, {"allow_elevated_tools": False}) is None
