"""#848 items 4-5: role ids only in tracked graphs; operator inventory out of git.

Item 4: no tracked node, alias, gateway, agent, or unit name may carry a fleet host
string, and node_role has no built-in machine-name table.
Item 5: deploy and the reconnect/offline-improve fallbacks carry no fleet-name
literals; a missing enroll file is a clean error (deploy) or an empty peer list,
never a built-in list. The registry host map is untracked.
"""
from __future__ import annotations

import ast
import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:  # scripts/enroll.py is new in #848 item 5; on older trees each test fails, not collection
    import enroll  # noqa: E402
except ImportError:  # pragma: no cover
    enroll = None
import familia_yaml  # noqa: E402
import node_role as nr  # noqa: E402

# Machine names that have appeared in this repo's fleet. Tests may name them; tracked
# graph ids and deploy/self-heal code may not.
FORMER_FLEET = (
    "angel", "gabriel", "uriel", "miryam", "qodesh", "galaxy1", "galaxy2", "phone7", "phone8",
    "godslove", "shalom", "surface1", "surface7", "note9", "centos10",
)
NAMED_SECTIONS = ("nodes", "aliases", "gateways", "agents", "units")


def _tracked_graphs():
    files = [ROOT / "graph.yaml"]
    files += sorted(Path(p) for p in glob.glob(str(ROOT / "generated" / "graph-*.yaml")))
    files += sorted(Path(p) for p in glob.glob(str(ROOT / "examples" / "graphs" / "**" / "*.yaml"), recursive=True))
    return [f for f in files if not f.name.endswith(".local.yaml")]


def _fleet_strings():
    g = familia_yaml.loads((ROOT / "graph.yaml").read_text(encoding="utf-8"))
    return sorted({str(h).lower() for h in (g.get("hosts") or {})} | set(FORMER_FLEET), key=len, reverse=True)


def _has_token(name: str, host: str) -> bool:
    return re.search(r"(^|[-_.])" + re.escape(host) + r"($|[-_.])", name.lower()) is not None


def test_tracked_graph_names_carry_no_fleet_host_string():
    hosts = _fleet_strings()
    bad = []
    for f in _tracked_graphs():
        g = familia_yaml.loads(f.read_text(encoding="utf-8"))
        if not isinstance(g, dict):
            continue
        for section in NAMED_SECTIONS:
            for name in (g.get(section) or {}):
                hit = next((h for h in hosts if _has_token(str(name), h)), None)
                if hit:
                    bad.append(f"{f.relative_to(ROOT)}:{section}.{name} ({hit})")
    assert bad == []


def test_freebsd_coder_is_the_role_id_for_the_small_freebsd_coder():
    g = familia_yaml.loads((ROOT / "graph.yaml").read_text(encoding="utf-8"))
    assert "angel-coder" not in g["nodes"]
    node = g["nodes"]["freebsd-coder"]
    assert node["role"] == "coder"
    # Placement and listener are unchanged; only the id moved (no live service rename).
    assert node["port"] == 18200


def test_node_role_has_no_builtin_host_table():
    assert not hasattr(nr, "_DEFAULT_HOST_PREFIXES")
    assert nr.host_prefixes({"hosts": {}}) == ()
    assert nr.host_prefixes({"hosts": {"ab": {}, "abc": {}}}) == ("abc", "ab")
    # A machine name the graph does not declare is not stripped as a prefix.
    assert nr.infer_role("angel-coder", {}, {"hosts": {}}) == "angel-coder"
    assert not nr.is_host_prefixed("miryam-coder", {"hosts": {"worker-a": {}}})
    # A declared host still is (legacy ids in an operator's own graph keep working).
    assert nr.infer_role("worker-a-coder", {}, {"hosts": {"worker-a": {}}}) == "coder"


def _string_literals(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)]


@pytest.mark.parametrize("rel", [
    "scripts/swarm/deploy_fleet.py",
    "scripts/reconnect_selfheal.py",
    "scripts/offline_improve.py",
    "scripts/enroll.py",
])
def test_deploy_and_reconnect_code_has_no_fleet_name_literals(rel):
    bad = sorted({h for s in _string_literals(ROOT / rel) for h in FORMER_FLEET
                  if re.search(r"(?<![a-z0-9])" + h + r"(?![a-z0-9])", s.lower())})
    assert bad == [], f"{rel} names fleet hosts {bad}"


def _deploy(tmp_path, *args, enroll_file=None):
    env = dict(os.environ)
    env["FAMILIA_ENROLL_FILE"] = str(enroll_file or (tmp_path / "missing.enroll.yaml"))
    env["FAMILIA_DEPLOY_LEDGER"] = str(tmp_path / "ledger.jsonl")
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "swarm" / "deploy_fleet.py"), *args],
                          cwd=str(tmp_path), env=env, capture_output=True, text=True, timeout=60)


def test_deploy_without_enroll_file_is_a_clean_error(tmp_path):
    r = _deploy(tmp_path)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "no enroll file" in r.stderr
    assert "Traceback" not in r.stderr
    assert r.stdout == ""
    assert not (tmp_path / "ledger.jsonl").exists()


def test_deploy_plans_exactly_the_enrolled_hosts(tmp_path):
    f = tmp_path / "enroll.yaml"
    f.write_text("hosts:\n  worker-b:\n    root: ~/familia\n  worker-a:\n    target: local\n", encoding="utf-8")
    r = _deploy(tmp_path, enroll_file=f)
    assert r.returncode == 0, r.stderr
    rows = [json.loads(line) for line in r.stdout.splitlines()]
    assert [(x["host"], x["target"], x["status"]) for x in rows] == [
        ("worker-b", "worker-b", "dry-run"), ("worker-a", "local", "dry-run")]


def test_deploy_explicit_hosts_need_no_enroll_file(tmp_path):
    r = _deploy(tmp_path, "--hosts", "worker-c")
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)["target"] == "worker-c"


def test_deploy_commands_come_from_the_enroll_entry(monkeypatch):
    sys.path.insert(0, str(ROOT / "scripts" / "swarm"))
    import deploy_fleet as df
    seen = []
    monkeypatch.setattr(df, "run", lambda cmd, timeout: (seen.append(cmd), (0, ""))[1])
    df.deploy("worker-a", "abc1234", apply=True, timeout=5, entry={"target": "local", "health_port": 18081})
    df.deploy("worker-b", "abc1234", apply=True, timeout=5, entry={"root": "~/src/familia", "health_port": 9932})
    df.deploy("worker-c", "abc1234", apply=True, timeout=5)
    local, remote, plain = seen
    assert local[:2] == ["sh", "-c"]
    assert "generate_graph.py worker-a" in local[2] and "127.0.0.1:18081/health" in local[2]
    assert remote[0] == "ssh" and remote[-2] == "worker-b"
    assert remote[-1].startswith("cd ~/src/familia ") and "127.0.0.1:9932/health" in remote[-1]
    assert plain[-2] == "worker-c" and plain[-1].startswith("cd ~/familia ") and ":9931/health" in plain[-1]


def test_enroll_peers_missing_file_is_empty_not_a_builtin_list(tmp_path, monkeypatch):
    assert enroll is not None, "scripts/enroll.py missing"
    monkeypatch.setenv("FAMILIA_ENROLL_FILE", str(tmp_path / "none.yaml"))
    assert enroll.peers("worker-a") == []
    with pytest.raises(enroll.EnrollError, match="no enroll file"):
        enroll.hosts()


def test_enroll_peers_exclude_self_and_parse_without_pyyaml(tmp_path, monkeypatch):
    assert enroll is not None, "scripts/enroll.py missing"
    f = tmp_path / "enroll.yaml"
    f.write_text("# local\nhosts:\n  Worker-A:\n    health_port: 18080  # local\n  worker-b:\n  worker-c: {target: hub}\n",
                 encoding="utf-8")
    monkeypatch.setattr(enroll, "_parse", lambda text: familia_yaml.loads(text, force_stdlib=True))
    assert enroll.peers("worker-a", f) == ["worker-b", "worker-c"]
    assert enroll.load(f)["Worker-A"]["health_port"] == 18080


@pytest.mark.parametrize("body, msg", [
    ("hosts:\n  'a;reboot':\n", "plain host token"),
    ("hosts:\n  w:\n    root: '~/x && rm'\n", "plain path"),
    ("hosts:\n  w:\n    root: ../../etc\n", "plain path"),
    ("hosts:\n  w:\n    target: 'a b'\n", "ssh alias"),
    ("hosts:\n  w:\n    health_port: 0\n", "1..65535"),
    ("hosts:\n  w:\n    user: me\n", "unknown keys"),
    ("hosts: [a, b]\n", "must be a mapping"),
])
def test_enroll_rejects_values_that_would_reach_a_shell(tmp_path, body, msg):
    assert enroll is not None, "scripts/enroll.py missing"
    f = tmp_path / "enroll.yaml"
    f.write_text(body, encoding="utf-8")
    with pytest.raises(enroll.EnrollError, match=re.escape(msg)):
        enroll.load(f)


@pytest.mark.parametrize("mod", ["reconnect_selfheal", "offline_improve"])
def test_reconnect_fallback_uses_enroll_file_only(mod):
    src = (ROOT / "scripts" / f"{mod}.py").read_text(encoding="utf-8")
    assert "enroll.peers(args.host)" in src


def test_reconnect_probe_without_graph_peers_or_enroll_file_reports_no_peers(tmp_path, monkeypatch):
    import reconnect_selfheal as rs
    graph = tmp_path / "g.yaml"
    graph.write_text("version: 2\nhosts:\n  worker-a: {}\n", encoding="utf-8")
    monkeypatch.setenv("FAMILIA_ENROLL_FILE", str(tmp_path / "none.yaml"))
    seen = {}

    def fake_probe(**kw):
        seen.update(kw)
        raise SystemExit(0)

    monkeypatch.setattr(rs, "run_probe", fake_probe)
    with pytest.raises(SystemExit):
        rs.main(["--probe-only", "--host", "worker-a", "--graph", str(graph), "--state-dir", str(tmp_path)])
    assert seen["peers"] == []


def test_registry_host_map_is_untracked(tmp_path, monkeypatch):
    r = subprocess.run(["git", "ls-files", "--", "registry/hosts.yaml", "registry/hosts.local.yaml"],
                       cwd=str(ROOT), capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip("not a git checkout")
    assert r.stdout.strip() == ""
    import registry
    monkeypatch.setenv("FAMILIA_REGISTRY_HOSTS", str(tmp_path / "none.yaml"))
    assert registry.host_map() == {}
    f = tmp_path / "hosts.yaml"
    f.write_text("worker-a: intel-kbl-i5-7200u-hd620-linux\n", encoding="utf-8")
    monkeypatch.setenv("FAMILIA_REGISTRY_HOSTS", str(f))
    assert registry.host_map() == {"worker-a": "intel-kbl-i5-7200u-hd620-linux"}


def test_inventory_files_are_gitignored():
    ignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "/local.enroll.yaml" in ignore
    assert "/registry/hosts.local.yaml" in ignore


def test_fleet_deploy_workflow_reads_enroll_from_secret_or_variable_safely():
    wf = (ROOT / ".github" / "workflows" / "fleet-deploy.yml").read_text(encoding="utf-8")
    assert "secrets.FAMILIA_ENROLL_YAML" in wf and "vars.FAMILIA_ENROLL_YAML" in wf
    assert "umask 077" in wf and 'mktemp -d "$RUNNER_TEMP/' in wf
    assert "FAMILIA_ENROLL_FILE=" in wf
    # Skip with a notice, never fail, when nothing is configured.
    assert "::notice" in wf and "ready=false" in wf and "exit 0" in wf
    assert wf.count("steps.enroll.outputs.ready == 'true'") >= 3  # deploy, cleanup, ledger
    # The content is never echoed or traced.
    assert "set -x" not in wf and "echo \"$ENROLL" not in wf and "cat \"$d/local.enroll" not in wf
    assert "rm -f --" in wf
