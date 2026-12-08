import os, re, subprocess, sys, shutil, yaml
import pytest
from types import SimpleNamespace
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HM = os.path.join(ROOT, "scripts", "host_measure.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import host_measure
from graph_types import validate_types
import validate_graph

import tempfile
# host_measure pins the measured host as this machine's graph host. Keep that pin in a
# throwaway state dir: running the suite once wrote "shalom" into real pins on
# miryam, angel and the box (2026-11-23).
_STATE = tempfile.mkdtemp(prefix="familia-test-state-")


def _run(*a):
    env = dict(os.environ, XDG_STATE_HOME=_STATE, LOCALAPPDATA=_STATE)
    return subprocess.run([sys.executable, HM, *a], capture_output=True, text=True, env=env)


def test_host_measure_pin_stays_out_of_real_state(tmp_path):
    g = tmp_path / "graph.yaml"; shutil.copy(os.path.join(ROOT, "graph.yaml"), g)
    assert _run("--name", "pinprobe", "--graph", str(g), "--kind", "laptop").returncode == 0
    assert open(os.path.join(_STATE, "familia", "hostname")).read() == "pinprobe\n"

def test_host_measure_insert_and_idempotent(tmp_path):
    g = tmp_path / "graph.yaml"; shutil.copy(os.path.join(ROOT, "graph.yaml"), g)
    before = yaml.safe_load(open(g))
    assert _run("--name", "newhost", "--graph", str(g), "--kind", "laptop").returncode == 0
    after = yaml.safe_load(open(g))
    h = after["hosts"]["newhost"]
    assert h["measured"] is True and h["ram_mib"] > 0 and h["reserve_ram_mib"] >= 3072
    assert {k: v for k, v in after.items() if k != "hosts"} == {k: v for k, v in before.items() if k != "hosts"}
    snap = g.read_text()
    assert _run("--name", "newhost", "--graph", str(g), "--kind", "laptop").returncode == 0
    assert g.read_text() == snap  # existing host untouched without --force

def test_host_measure_dry_run_and_force(tmp_path):
    g = tmp_path / "graph.yaml"; shutil.copy(os.path.join(ROOT, "graph.yaml"), g)
    snap = g.read_text()
    assert _run("--name", "x1", "--graph", str(g), "--kind", "laptop", "--dry-run").returncode == 0
    assert g.read_text() == snap
    assert _run("--name", "godslove", "--graph", str(g), "--force", "--kind", "phone").returncode == 0
    d = yaml.safe_load(open(g))["hosts"]
    assert d["godslove"]["measured"] is True and set(d) == set(yaml.safe_load(snap)["hosts"])

def test_host_measure_freebsd_sysctl_facts_are_graph_schema_compatible(tmp_path, monkeypatch):
    monkeypatch.setattr(host_measure, "sys", SimpleNamespace(platform="freebsd14"))
    monkeypatch.setattr(host_measure.os, "cpu_count", lambda: 4)

    def check_output(command, **kwargs):
        if command[-1] == "-lv":
            return ""
        return {"hw.physmem": "8589934592", "hw.model": "FreeBSD Test CPU"}[command[-1]]

    monkeypatch.setattr(host_measure.subprocess, "check_output", check_output)
    fields = host_measure.measure("laptop", 3072)
    measured = yaml.safe_load(host_measure.render("angel", fields))["angel"]
    assert measured["os"] == "freebsd"
    assert measured["cpu"] == "FreeBSD Test CPU"
    assert measured["threads"] == 4
    assert measured["ram_mib"] == 8192

    text = open(os.path.join(ROOT, "graph.yaml")).read()
    updated = host_measure.upsert(text, "angel", host_measure.render("angel", fields), True)
    graph_path = tmp_path / "graph.yaml"
    graph_path.write_text(updated)
    candidate = validate_graph.load(str(graph_path))
    assert validate_types(candidate) == []

def test_existing_unknown_host_kind_requires_explicit_choice(tmp_path):
    # shalom (the fleet's kind: unknown host) retired 2026-11-23; use a synthetic one.
    text = open(os.path.join(ROOT, "graph.yaml")).read()
    text = text.replace("\nhosts:\n", "\nhosts:\n  unknownhost:\n    kind: unknown\n    measured: false\n    gpus: null\n", 1)
    g = tmp_path / "graph.yaml"; g.write_text(text)
    assert host_measure.existing_kind(text, "angel") == "desktop"
    assert host_measure.existing_kind(text, "unknownhost") == "unknown"
    result = _run("--name", "unknownhost", "--graph", str(g), "--dry-run")
    assert result.returncode != 0
    assert "specify --kind" in result.stderr

def test_bad_name(tmp_path):
    assert _run("--name", "Bad Name", "--graph", os.path.join(ROOT, "graph.yaml"), "--dry-run").returncode != 0

def test_installer_shapes():
    for p in ("install/linux/install.sh", "install/termux/install.sh"):
        s = open(os.path.join(ROOT, p)).read()
        assert "--uninstall" in s and "--dry-run" in s and "host_measure.py" in s
        assert subprocess.run(["sh", "-n", os.path.join(ROOT, p)]).returncode == 0
    lin = open(os.path.join(ROOT, "install/linux/install.sh")).read()
    assert "digest" in lin and "sha256 mismatch" in lin and "refusing unverified" in lin
    assert 'git -C "$SOURCE_ROOT" branch --show-current' in lin
    assert 'git -C "$PREFIX/repo" pull --ff-only' in lin
    assert '--set-upstream-to="origin/$BRANCH"' in lin
    assert '--branch) shift; [ -n "${1:-}" ] || die "--branch needs a branch name"; BRANCH=$1; SELECT_BRANCH=1 ;;' in lin
    assert "FreeBSD is source-build-only" in lin
    assert not re.search(r"\b[0-9a-f]{64}\b", lin)  # no hardcoded hashes
    termux = open(os.path.join(ROOT, "install/termux/install.sh")).read()
    assert 'git -C "$SOURCE_ROOT" branch --show-current' in termux
    assert '--set-upstream-to="origin/$BRANCH"' in termux
    assert '--branch) shift; [ -n "${1:-}" ] || die "--branch needs a branch name"; BRANCH=$1; SELECT_BRANCH=1 ;;' in termux
    ps = open(os.path.join(ROOT, "install/windows/install.ps1")).read()
    assert "SupportsShouldProcess" in ps and "Get-FileHash" in ps and "refusing unverified" in ps
    assert "branch --show-current" in ps and "--set-upstream-to=origin/$Branch" in ps
    assert "-Uninstall" in ps or "$Uninstall" in ps
    assert not re.search(r"\b[0-9a-f]{64}\b", ps)
    assert not re.search(r"-Verb\s+RunAs|RunAs", ps)  # never elevates

def test_first_time_setup_routes_freebsd_into_source_build(tmp_path):
    shim = tmp_path / "bin"
    shim.mkdir()
    uname = shim / "uname"
    uname.write_text("#!/bin/sh\necho FreeBSD\n")
    uname.chmod(0o755)
    env = dict(os.environ, PATH=f"{shim}:{os.environ['PATH']}", FAMILIA_NO_TTY="1")
    r = subprocess.run(["sh", os.path.join(ROOT, "scripts/setup_goals.sh"),
                        "first-time", "--dry-run"], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"[dry-run] one-pass: sh {ROOT}/install/freebsd/install-familia.sh --dry-run" in r.stdout
    assert "Skipped install" not in r.stdout
    assert "tier confirm" in r.stdout

@pytest.mark.skipif(sys.platform.startswith("freebsd"),
                    reason="install/linux/install.sh refuses FreeBSD by design (source-build only)")
def test_linux_installer_accepts_branch_and_dry_runs_clone(tmp_path):
    env = dict(os.environ, FAMILIA_PREFIX=str(tmp_path / "prefix"),
               FAMILIA_BIN_DIR=str(tmp_path / "bin"),
               FAMILIA_RAM_MIB="8192", FAMILIA_BACKEND="cpu")
    r = subprocess.run(["sh", os.path.join(ROOT, "install/linux/install.sh"),
                        "--dry-run", "--no-runtime", "--name", "testhost",
                        "--branch", "feat/llama.cpp-0.7.0"],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "[dry-run] git clone -q --branch feat/llama.cpp-0.7.0" in r.stderr

def test_freebsd_gpu_pci_inventory_is_explicit_and_measured_only_for_inventory():
    pciconf = '''vgapci0@pci0:0:2:0: class=0x030000 rev=0x00 hdr=0x00 vendor=0x8086 device=0x0412
  vendor     = 'Intel Corporation'
  device     = '4th Gen Core Processor Integrated Graphics Controller'
vgapci1@pci0:1:0:0: class=0x030000 rev=0x00 hdr=0x00 vendor=0x10de device=0x0402
  vendor     = 'NVIDIA Corporation'
  device     = 'G84 [GeForce 8600 GT]'
vgapci2@pci0:2:0:0: class=0x030000 rev=0x00 hdr=0x00 vendor=0x10de device=0x2684
    vendor     = 'NVIDIA Corporation'
    device     = 'GeForce RTX 4090'
'''
    cards = host_measure._parse_freebsd_pci(pciconf)
    assert [card["model"] for card in cards] == [
        "4th Gen Core Processor Integrated Graphics Controller",
        "G84 [GeForce 8600 GT]",
        "GeForce RTX 4090",
    ]
    assert cards[0]["backend"] == "vulkan"
    assert cards[1]["backend"] == "cuda-sm11-ptx"
    assert cards[2]["backend"] == "cuda"
    assert all(card["vram_mib"] is None and not card["measured"] for card in cards)


def test_gpu_probe_unknown_does_not_guess(monkeypatch):
    monkeypatch.setattr(host_measure, "sys", SimpleNamespace(platform="plan9"))
    assert host_measure._gpu_inventory() is None
