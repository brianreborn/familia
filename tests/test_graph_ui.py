"""scripts/graph_ui.py: render, summaries, CLI, validated edits, interactive menu (no launches)."""
import json, os, shutil, subprocess, sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import graph_ui as u  # noqa: E402

G = ROOT / "examples" / "graphs" / "unencumbered.yaml"


def run(*a):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "graph_ui.py"), *a], capture_output=True, text=True, cwd=ROOT)


def test_summary_hosts_and_no_phones():
    s = u.summary(u.load(G))
    assert set(s["hosts"]) == {"angel", "qodesh", "sysrescue"}
    assert s["nodes"]["sr_coder"]["host"] == "sysrescue"
    assert s["hosts"]["sysrescue"]["nodes"] == ["sr_coder"]  # one model only (no swap)
    assert not any("phone" in h or "note9" in h for h in s["hosts"])
    assert "router" in s["routers"]


def test_render_boxes_fanout_ssh():
    out = u.render(u.load(G))
    for h in ("angel", "qodesh", "sysrescue"):
        assert f"+- {h} " in out
    assert "router fan-out: router @angel" in out
    assert "=ssh=   --> sr_coder @sysrescue" in out
    assert "angel ==ssh==> sysrescue" in out
    widths = {}
    cur = None
    for line in out.splitlines():
        if line.startswith("+-") and not line.startswith("+--"): cur = line; widths[cur] = {len(line)}
        elif cur and line and line[0] in "|+": widths[cur].add(len(line))
        else: cur = None
    assert widths and all(len(w) == 1 for w in widths.values()), "box edges line up"


def test_render_marks_missing_link():
    g = u.load(G); g["transports"] = {}
    assert "NO LINK" in u.render(g)


@pytest.mark.parametrize("cmd", ["show", "hosts", "nodes", "routes", "plan"])
def test_cli_json(cmd):
    r = run(cmd, str(G), "--json")
    assert r.returncode == 0, r.stderr
    json.loads(r.stdout)


def test_cli_validate_and_unknown_flag():
    assert run("validate", str(G)).returncode == 0
    assert run("show", str(G), "--bogus").returncode == 2


def test_start_defaults_to_dry_run():
    r = run("start", str(G), "--host", "sysrescue")
    assert r.returncode == 0, r.stderr
    assert "dry run" in r.stdout and "active local nodes: sr_coder" in r.stdout


def test_launch_needs_host():
    assert run("start", str(G), "--launch").returncode == 2


def test_status_remote_skipped():
    rows = u.cmd_status(u.load(G))
    assert rows and all(str(r["health"]).startswith("skip") for r in rows)


def test_stop_needs_host_and_is_dry_by_default():
    assert run("stop", str(G)).returncode == 2
    r = run("stop", str(G), "--host", "angel")
    assert r.returncode == 0


def test_edit_host_dry_run_and_write(tmp_path):
    p = tmp_path / "g.yaml"; shutil.copy(G, p)
    before = p.read_text()
    r = run("edit", str(p), "--node", "math", "--host", "angel")
    assert r.returncode == 0 and "+    host: angel" in r.stdout and p.read_text() == before
    r = run("edit", str(p), "--node", "math", "--host", "angel", "--write")
    assert r.returncode == 0 and u.load(p)["nodes"]["math"]["host"] == "angel"
    assert "# Example graph" in p.read_text()  # comments kept


def test_edit_rejects_bad_host_and_invalid(tmp_path):
    p = tmp_path / "g.yaml"; shutil.copy(G, p)
    assert run("edit", str(p), "--node", "math", "--host", "phone7", "--write").returncode == 1
    # alias pointing at a missing node is refused before save
    assert run("edit", str(p), "--node", "math", "--alias-target", "math=nope", "--write").returncode == 1
    assert p.read_text() == G.read_text()


def test_edit_alias_rename_and_retarget():
    g = u.load(G); text = G.read_text()
    t = u.edit_text(text, g, "math", alias="tools=toolbox")
    assert "  toolbox: {node: extract, gateway: gw}" in t
    t = u.edit_text(text, g, "math", alias_target="secops=math")
    assert "  secops: {node: math, gateway: gw}" in t


def test_interactive_diagram_edit_cancel(tmp_path):
    p = tmp_path / "g.yaml"; shutil.copy(G, p)
    answers = iter(["1", "7", "math", "angel", "n", "7", "math", "nohost", "q"])
    out = []
    assert u.interactive(p, inp=lambda _: next(answers), out=out.append) == 0
    joined = "\n".join(map(str, out))
    assert "router fan-out" in joined and "not saved" in joined and "no host 'nohost'" in joined
    assert p.read_text() == G.read_text()


def test_interactive_save(tmp_path):
    p = tmp_path / "g.yaml"; shutil.copy(G, p)
    answers = iter(["7", "math", "angel", "y", "q"])
    u.interactive(p, inp=lambda _: next(answers), out=lambda *_: None)
    assert u.load(p)["nodes"]["math"]["host"] == "angel"


def test_familia_front_door():
    r = subprocess.run(["sh", str(ROOT / "familia"), "graph", "routes", str(G)], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    assert "sr-coder" in r.stdout


def test_unencumbered_runtime_is_pinned():
    import yaml
    rt = yaml.safe_load(G.read_text())["runtimes"]["rt"]
    assert rt["build"] == "b12023" and rt["commit"] == "f3586e66b" and "TODO" not in str(rt)
