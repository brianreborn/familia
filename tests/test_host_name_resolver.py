"""Installer host-name resolution (install/{unix,linux,termux}/install.sh).

The resolver block between the `familia-host-name` markers is identical in all three installers and is
exercised here in a POSIX sh with PATH shims. No --name is ever needed; the name never has to match a graph node.
"""
import os
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALLERS = [os.path.join(ROOT, "install", d, "install.sh") for d in ("unix", "linux", "termux")]
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")


def _block(path):
    text = open(path, encoding="utf-8").read()
    m = re.search(r"^# >>> familia-host-name\n.*?^# <<< familia-host-name\n", text, re.S | re.M)
    assert m, path
    return m.group(0)


def test_resolver_block_identical_in_all_installers():
    blocks = {p: _block(p) for p in INSTALLERS}
    assert len(set(blocks.values())) == 1


def _shim(d, name, body):
    p = os.path.join(d, name)
    with open(p, "w") as fh:
        fh.write("#!/bin/sh\n" + body + "\n")
    os.chmod(p, 0o755)


@pytest.fixture
def box(tmp_path):
    """Sandbox: private HOME/state, a shim dir first on PATH, hostname/getprop/ifconfig/ip all controllable."""
    shim = tmp_path / "shim"
    shim.mkdir()
    home = tmp_path / "home"
    home.mkdir()

    class Box:
        def __init__(self):
            self.shim, self.home = str(shim), str(home)
            self.state = str(tmp_path / "state")
            self.hostname("")
            self.model("")
            _shim(self.shim, "ifconfig", "exit 1")
            _shim(self.shim, "ip", "exit 1")

        def hostname(self, v):
            _shim(self.shim, "hostname", f"printf '%s\\n' '{v}'" if v is not None else "exit 1")

        def model(self, v):
            _shim(self.shim, "getprop", f"printf '%s\\n' '{v}'")

        def ip(self, v):
            _shim(self.shim, "ifconfig", f"echo '        inet {v}  netmask 255.255.255.0'")

        def pin(self, v):
            os.makedirs(os.path.join(self.state, "familia"), exist_ok=True)
            with open(os.path.join(self.state, "familia", "hostname"), "w") as fh:
                fh.write(v + "\n")

        def pinfile(self):
            p = os.path.join(self.state, "familia", "hostname")
            return open(p).read() if os.path.exists(p) else None

        def run(self, installer, override="", persist=False):
            script = _block(installer) + (
                'say() { echo "say: $*" >&2; }\n'
                'familia_resolve_host_name "$1" || { echo FAIL; exit 3; }\n'
                + ('familia_persist_host_name "$HOST_NAME"\n' if persist else "")
                + 'echo "$HOST_NAME $HOST_NAME_SRC"\n'
            )
            env = {"PATH": self.shim + ":" + os.environ["PATH"], "HOME": self.home, "XDG_STATE_HOME": self.state}
            r = subprocess.run(["sh", "-c", script, "sh", override], env=env, capture_output=True, text=True, timeout=30)
            return r.returncode, r.stdout.strip()

    return Box()


@pytest.fixture(params=INSTALLERS, ids=["unix", "linux", "termux"])
def installer(request):
    return request.param


def test_override_wins_over_pin_and_hostname(box, installer):
    box.pin("saved-one")
    box.hostname("realhost")
    assert box.run(installer, "My Phone!") == (0, "my-phone --name")


def test_saved_name_wins_over_hostname(box, installer):
    box.pin("saved-one")
    box.hostname("realhost")
    assert box.run(installer) == (0, "saved-one saved")


def test_invalid_saved_name_is_ignored(box, installer):
    box.pin("Bad Name")
    box.hostname("realhost")
    assert box.run(installer) == (0, "realhost hostname")


def test_system_hostname_shortened_and_sanitized(box, installer):
    box.hostname("Brians-Laptop.example.lan")
    assert box.run(installer) == (0, "brians-laptop hostname")
    box.hostname("my_host 1")
    assert box.run(installer) == (0, "my_host-1 hostname")


def test_hostname_matching_no_graph_node_is_fine(box, installer):
    # the name is only a label; it need not be a key in graph.yaml
    graph = yaml.safe_load(open(os.path.join(ROOT, "graph.yaml")))
    box.hostname("zz-not-in-any-graph")
    rc, out = box.run(installer)
    assert rc == 0 and out == "zz-not-in-any-graph hostname"
    assert "zz-not-in-any-graph" not in graph["hosts"]


def test_termux_model_fallback_when_hostname_useless(box, installer):
    box.hostname("localhost")
    box.model("SM-A576B")
    box.ip("192.0.2.57")
    assert box.run(installer) == (0, "sm-a576b-57 model")


def test_termux_model_sanitized_and_no_ip_uses_machine_id(box, installer):
    box.hostname("localhost")
    box.model("Pixel 8 Pro")
    rc, out = box.run(installer)
    name, src = out.split()
    assert rc == 0 and src == "model" and name.startswith("pixel-8-pro-") and NAME_RE.match(name)


def test_generated_fallback_when_nothing_usable(box, installer):
    box.hostname("localhost")
    rc, out = box.run(installer)
    name, src = out.split()
    assert rc == 0 and src == "generated" and name.startswith("node-") and NAME_RE.match(name)


def test_generated_fallback_when_hostname_command_fails(box, installer):
    box.hostname(None)
    rc, out = box.run(installer)
    assert rc == 0 and out.split()[1] in ("generated", "hostname", "model")


def test_override_with_no_usable_characters_fails_clearly(box, installer):
    assert box.run(installer, "!!!")[0] == 3


def test_resolved_names_always_valid_for_host_measure(box, installer):
    for h in ("UPPER", "a.b.c", "-lead-dash", "x" * 80, "ünï-cødé"):
        box.hostname(h)
        rc, out = box.run(installer)
        name = out.split()[0]
        assert rc == 0 and NAME_RE.match(name) and len(name) <= 40, (h, out)


def test_persist_saves_and_next_run_reuses_it(box, installer):
    box.hostname("firsthost")
    assert box.run(installer, persist=True) == (0, "firsthost hostname")
    assert box.pinfile() == "firsthost\n"
    box.hostname("renamed-later")
    assert box.run(installer) == (0, "firsthost saved")
    # the file is private
    p = os.path.join(box.state, "familia", "hostname")
    assert oct(os.stat(p).st_mode & 0o777) == "0o600"


def test_saved_format_matches_python_hostname_pin(box, installer):
    import sys
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import hostname_pin
    box.hostname("pinme")
    box.run(installer, persist=True)
    assert hostname_pin.read_pin({"XDG_STATE_HOME": box.state}) == "pinme"


def test_installers_have_no_name_required_error():
    for p in INSTALLERS:
        text = open(p, encoding="utf-8").read()
        assert "could not determine host name" not in text
        assert 'NAME="local-node"' not in text


def test_unmatched_name_measures_into_graph_and_validates(tmp_path):
    """host_measure (called by the installers) accepts a name that matches no example node."""
    g = tmp_path / "graph.yaml"
    shutil.copy(os.path.join(ROOT, "graph.yaml"), g)
    before = yaml.safe_load(open(g))
    name = "zz-unmatched-1"
    assert name not in before["hosts"]
    env = dict(os.environ, XDG_STATE_HOME=str(tmp_path / "st"))
    r = subprocess.run(["python3", os.path.join(ROOT, "scripts", "host_measure.py"), "--name", name,
                        "--kind", "desktop", "--graph", str(g)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    after = yaml.safe_load(open(g))
    assert after["hosts"][name]["measured"] is True
    assert set(after["hosts"]) == set(before["hosts"]) | {name}
    assert {k: v for k, v in after.items() if k != "hosts"} == {k: v for k, v in before.items() if k != "hosts"}


@pytest.mark.skipif(os.uname().sysname == "FreeBSD", reason="install/linux/install.sh refuses FreeBSD by design")
def test_linux_installer_dry_run_needs_no_name(tmp_path):
    shim = tmp_path / "shim"
    shim.mkdir()
    _shim(str(shim), "hostname", "echo Weird_Host.local")
    env = dict(os.environ, PATH=f"{shim}:{os.environ['PATH']}", HOME=str(tmp_path / "home"),
               XDG_STATE_HOME=str(tmp_path / "st"), FAMILIA_PREFIX=str(tmp_path / "p"),
               FAMILIA_BIN_DIR=str(tmp_path / "bin"))
    os.makedirs(env["HOME"])
    r = subprocess.run(["sh", os.path.join(ROOT, "install/linux/install.sh"), "--dry-run", "--no-runtime"],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "host weird_host," in r.stderr
    assert not (tmp_path / "st").exists()  # a dry run saves nothing
