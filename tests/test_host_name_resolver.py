"""Installer host identity (#848/#849 track): install/lib/host-name.sh and the three graph installers.

Fresh names are <model-or-hostname>-<6 hex> (the lib never hands out a bare hostname); a saved name always wins.

The name only labels THIS machine under hosts: in graph.yaml. It is resolved with no --name, saved in the
untracked local binding (the hostname pin) and reused, and it never has to match a tracked graph node.
"""
import os
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "install", "lib", "host-name.sh")
INSTALLERS = {d: os.path.join(ROOT, "install", d, "install.sh") for d in ("unix", "linux", "termux")}
GRAPH = yaml.safe_load(open(os.path.join(ROOT, "graph.yaml"), encoding="utf-8"))
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")


def _shim(d, name, body):
    p = os.path.join(d, name)
    with open(p, "w") as fh:
        fh.write("#!/bin/sh\n" + body + "\n")
    os.chmod(p, 0o755)


class Box:
    """Sandbox with a private HOME/state dir and shimmed hostname/getprop; nothing touches the real home."""

    def __init__(self, tmp_path):
        self.shim = str(tmp_path / "shim")
        os.makedirs(self.shim)
        self.home = str(tmp_path / "home")
        os.makedirs(self.home)
        self.state = str(tmp_path / "state")
        self.hostname("")
        self.model = ""

    def hostname(self, v):
        _shim(self.shim, "hostname", "printf '%%s\\n' '%s'" % v)

    def env(self, **extra):
        env = {"PATH": self.shim + ":" + os.environ["PATH"], "HOME": self.home, "FW_SKIP_REMOTE_NAMES": "1",
               "XDG_STATE_HOME": self.state, "FW_STATE": os.path.join(self.home, ".config", "familia-worker")}
        if self.model:
            env["FW_PRODUCT_MODEL"] = self.model
        env.update(extra)
        return env

    def pin(self):
        p = os.path.join(self.state, "familia", "hostname")
        return open(p).read() if os.path.exists(p) else None

    def write_pin(self, v):
        os.makedirs(os.path.join(self.state, "familia"), exist_ok=True)
        with open(os.path.join(self.state, "familia", "hostname"), "w") as fh:
            fh.write(v + "\n")

    def resolve(self, override="", persist=True, **extra):
        if not persist:
            extra["FW_NAME_NOPERSIST"] = "1"
        script = '. "$LIB"; host_name_resolve "$1"'
        r = subprocess.run(["sh", "-eu", "-c", script, "sh", override], env=self.env(LIB=LIB, **extra),
                           capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout.strip()


@pytest.fixture
def box(tmp_path):
    return Box(tmp_path)


def test_lib_present():
    assert os.path.isfile(LIB)


def test_override_wins_and_is_saved(box):
    box.write_pin("saved-one")
    box.hostname("realhost")
    assert box.resolve("My Phone!") == (0, "myphone")
    assert box.pin() == "myphone\n"


def _fresh(prefix, out):
    return re.match(r"^%s-[a-f0-9]{6}$" % re.escape(prefix), out) is not None


def test_saved_name_wins_and_second_run_needs_no_name(box):
    box.hostname("firsthost")
    rc, first = box.resolve()
    assert rc == 0 and _fresh("firsthost", first)
    assert box.pin() == first + "\n"
    box.hostname("renamed-later")
    assert box.resolve() == (0, first)  # second run, no --name: last name reused


def test_saved_name_beats_hostname(box):
    box.write_pin("saved-one")
    box.hostname("realhost")
    assert box.resolve() == (0, "saved-one")


def test_unusable_saved_name_is_ignored(box):
    box.write_pin("!!!")
    box.hostname("realhost")
    rc, out = box.resolve()
    assert rc == 0 and _fresh("realhost", out)


def test_hostname_shortened_and_sanitized(box):
    box.hostname("Brians-Laptop.example.lan")
    rc, out = box.resolve(persist=False)
    assert rc == 0 and _fresh("brians-laptop", out)


def test_hostname_matching_no_graph_node_is_fine(box):
    box.hostname("zz-not-in-any-graph")
    rc, out = box.resolve(persist=False)
    assert rc == 0 and _fresh("zz-not-in-any-graph", out)
    assert out not in GRAPH["hosts"] and out not in GRAPH["nodes"]


def test_device_model_prefix_when_hostname_useless(box):
    box.hostname("localhost")
    box.model = "SM-A576B"
    rc, out = box.resolve(persist=False)
    assert rc == 0 and _fresh("a57", out)


@pytest.mark.parametrize("model,prefix", [("SM-N960F", "note9"), ("crownlte", "note9"), ("A576", "a57")])
def test_known_device_models_keep_their_prefix(box, model, prefix):
    """The shorter case arms are the ones a broader pattern does not already cover."""
    box.hostname("localhost")
    box.model = model
    rc, out = box.resolve(persist=False)
    assert rc == 0 and _fresh(prefix, out)


def test_nameless_host_gets_fresh_default_never_copied_from_graph(box):
    box.hostname("localhost")
    rc, out = box.resolve()
    assert rc == 0 and NAME_RE.match(out) and _fresh("linux", out)
    assert out not in GRAPH["hosts"] and out not in GRAPH["nodes"] and out not in (GRAPH.get("aliases") or {})
    assert box.pin() == out + "\n"
    assert box.resolve() == (0, out)  # stable across runs


def test_nopersist_writes_nothing(box):
    box.hostname("somehost")
    rc, out = box.resolve(persist=False)
    assert rc == 0 and _fresh("somehost", out)
    assert box.pin() is None


def test_long_hostname_still_resolves_to_a_valid_name(box):
    box.hostname("a-very-long-laptop-hostname-for-testing-names")
    rc, out = box.resolve(persist=False)
    assert rc == 0 and NAME_RE.match(out), out


@pytest.mark.parametrize("h", ["UPPER", "a.b.c", "-lead-dash", "x" * 80, "ünï-cødé"])
def test_resolved_names_always_valid_for_host_measure(box, h):
    box.hostname(h)
    rc, out = box.resolve(persist=False)
    assert rc == 0 and NAME_RE.match(out), (h, out)


def _extract_resolver(path):
    text = open(path, encoding="utf-8").read()
    m = re.search(r"^# Host name: shared resolver.*?^resolve_host_name\(\) \{.*?^\}\n", text, re.S | re.M)
    assert m, path
    return m.group(0)


@pytest.mark.parametrize("which", sorted(INSTALLERS))
def test_installer_resolves_name_with_no_name_flag(box, which):
    """The resolve_host_name step in each installer: no --name, nothing matching a graph node, then a rerun."""
    func = _extract_resolver(INSTALLERS[which])
    script = ('set -eu\nsay() { echo "say: $*" >&2; }\ndie() { echo "die: $*" >&2; exit 1; }\n'
              + func + 'DRY="$DRYV"; NAME="$NAMEV"; SOURCE_ROOT="$ROOT"\n'
              'resolve_host_name "$TMPD/none"\necho "NAME=$NAME"\n')

    def run(name="", dry="0"):
        r = subprocess.run(["sh", "-c", script], env=box.env(NAMEV=name, DRYV=dry, ROOT=ROOT, TMPD=box.home),
                           capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout.strip(), r.stderr

    box.hostname("zz-unmatched-host")
    rc, out, err = run()
    first = out.split("=", 1)[1]
    assert rc == 0 and _fresh("zz-unmatched-host", first), err
    assert box.pin() == first + "\n"
    box.hostname("other-name")
    assert run()[:2] == (0, "NAME=" + first)  # second run: reuse, no --name
    assert run(name="override1")[:2] == (0, "NAME=override1")
    assert run()[:2] == (0, "NAME=override1")  # the override became the saved name
    rc, out, err = run(name="!!!")
    assert rc == 1 and "no usable characters" in err


@pytest.mark.parametrize("which", sorted(INSTALLERS))
def test_installer_dry_run_saves_nothing_and_picks_fresh_name(box, which):
    func = _extract_resolver(INSTALLERS[which])
    script = ('set -eu\nsay() { :; }\ndie() { echo "die: $*" >&2; exit 1; }\n' + func +
              'DRY=1; NAME=""; SOURCE_ROOT="$ROOT"\nresolve_host_name "$TMPD/none"\necho "$NAME"\n')
    box.hostname("localhost")
    r = subprocess.run(["sh", "-c", script], env=box.env(ROOT=ROOT, TMPD=box.home), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert _fresh("linux", r.stdout.strip()) and box.pin() is None
    assert not os.path.exists(os.path.join(box.state, "familia"))  # not even an install-id


def test_installers_have_no_name_required_error():
    for p in INSTALLERS.values():
        text = open(p, encoding="utf-8").read()
        assert "could not determine host name" not in text
        assert 'NAME="local-node"' not in text
        assert "install/lib/host-name.sh" in text
        assert "Host name for graph.yaml [" not in text  # no prompt: the name is resolved, not asked


@pytest.mark.skipif(os.uname().sysname == "FreeBSD", reason="install/linux/install.sh refuses FreeBSD by design")
def test_linux_installer_dry_run_needs_no_name(box):
    _shim(box.shim, "hostname", "echo Weird_Host.local")
    env = box.env(FAMILIA_PREFIX=os.path.join(box.home, "p"), FAMILIA_BIN_DIR=os.path.join(box.home, "bin"))
    r = subprocess.run(["sh", INSTALLERS["linux"], "--dry-run", "--no-runtime"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stdout + r.stderr
    assert re.search(r"host weird_host-[a-f0-9]{6}\b", r.stderr), r.stderr
    assert box.pin() is None  # a dry run saves nothing


def test_unmatched_local_name_installs_and_starts(box, tmp_path):
    """A name found nowhere in the tracked graphs: host_measure accepts it and start falls back, no host-id match."""
    g = tmp_path / "graph.yaml"
    shutil.copy(os.path.join(ROOT, "graph.yaml"), g)
    name = "zz-unmatched-1"
    assert name not in GRAPH["hosts"]
    env = box.env()
    r = subprocess.run(["python3", os.path.join(ROOT, "scripts", "host_measure.py"), "--name", name,
                        "--kind", "desktop", "--graph", str(g)], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    after = yaml.safe_load(open(g))
    assert after["hosts"][name]["measured"] is True
    assert {k: v for k, v in after.items() if k != "hosts"} == {k: v for k, v in GRAPH.items() if k != "hosts"}
    # the measure step saved the same binding the installers read
    assert box.pin() == name + "\n"
    # start path: no --host needed; the saved name selects the host, which has no nodes yet
    s = subprocess.run(["python3", os.path.join(ROOT, "scripts", "start_graph.py"), "--graph", str(g), "--dry-run"],
                       env=dict(env, FAMILIA_HOST=""), capture_output=True, text=True, timeout=60)
    # exit 3 is the "no local topology" code start.sh turns into the single-node default start
    assert s.returncode == 3, s.stdout + s.stderr
    out = s.stdout + s.stderr
    assert f"host {name}" in out and "nothing would start" in out
