"""hosts.local.yaml connection overlay + privacy lint (#104)."""
import os, sys, textwrap
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import hosts_overlay as ho  # noqa: E402
import yaml  # noqa: E402


def test_tracked_graph_has_no_private_literals():
    path = os.path.join(ROOT, "graph.yaml")
    errs = ho.privacy_lint_path(path)
    assert errs == [], errs


def test_privacy_lint_warns_rfc1918_and_termux(tmp_path):
    g = tmp_path / "g.yaml"
    g.write_text(textwrap.dedent("""\
        version: 2
        hosts:
          phone7:
            kind: phone
            measured: false
            gpus: null
            addr: 192.168.1.7
            user: u0_a439
            port: 8022
        meshes: {}
    """), encoding="utf-8")
    warns = ho.privacy_lint_path(g)
    assert any("192.168.1.7" in e and "#104" in e for e in warns), warns
    assert any("u0_a439" in e and "#104" in e for e in warns), warns
    import subprocess
    r = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "hosts_overlay.py"), "lint", str(g)],
        capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr
    assert "privacy: WARNING:" in r.stderr and "192.168.1.7" in r.stderr and "#104" in r.stderr
    assert "privacy: ERROR:" not in r.stderr


def test_generated_graph_allows_wildcard_bind_with_relative_path():
    graph = {"hosts": {"note9": {"addr": "REPLACE_ME", "user": "REPLACE_ME"}}}
    text = "nodes:\n  coder: {bind: 0.0.0.0}\n"
    assert ho.privacy_lint_graph(graph, "generated/graph-note9.yaml", text) == []
    assert ho.privacy_lint_graph(graph, "graph.yaml", text)


def test_merge_overlay_fills_placeholders(tmp_path, monkeypatch):
    graph = {
        "_path": str(tmp_path / "graph.yaml"),
        "hosts": {
            "phone7": {"kind": "phone", "addr": "REPLACE_ME", "user": "REPLACE_ME", "port": 8022},
            "miryam": {"kind": "laptop", "addr": "REPLACE_ME", "user": "REPLACE_ME", "port": 22},
        },
        "meshes": {
            "lan-bt": {"type": "bittorrent", "tracker": "miryam", "bind": "REPLACE_ME",
                       "port": 6969, "private": True, "client": "aria2c",
                       "members": ["miryam", "phone7"]},
        },
    }
    overlay = {
        "hosts": {
            "phone7": {"addr": "10.0.0.7", "user": "u0_a1", "port": 8022},
            "miryam": {"addr": "10.0.0.9", "user": "op", "port": 22},
        }
    }
    ho.merge_connection_overlay(graph, overlay=overlay)
    assert graph["hosts"]["phone7"]["addr"] == "10.0.0.7"
    assert graph["hosts"]["phone7"]["user"] == "u0_a1"
    assert graph["meshes"]["lan-bt"]["bind"] == "10.0.0.9"  # from tracker addr


def test_resolve_overlay_env_and_xdg(tmp_path, monkeypatch):
    overlay = tmp_path / "custom.yaml"
    overlay.write_text("hosts:\n  x: {addr: 10.0.0.1}\n", encoding="utf-8")
    monkeypatch.setenv("FAMILIA_HOSTS_OVERLAY", str(overlay))
    assert ho.resolve_overlay_path(environ=os.environ) == overlay
    monkeypatch.delenv("FAMILIA_HOSTS_OVERLAY")
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "hosts.local.yaml").write_text("hosts: {}\n", encoding="utf-8")
    env = {"XDG_CONFIG_HOME": str(cfg.parent), "HOME": str(tmp_path)}
    # config_dir uses XDG_CONFIG_HOME/familia — put file there
    fam = tmp_path / "familia"
    fam.mkdir()
    (fam / "hosts.local.yaml").write_text("hosts: {}\n", encoding="utf-8")
    env = {"XDG_CONFIG_HOME": str(tmp_path)}
    assert ho.resolve_overlay_path(environ=env) == fam / "hosts.local.yaml"


def test_resolve_overlay_unreadable_home_is_missing(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can still read mode 000 directories")
    blocked = tmp_path / "blocked"
    overlay = blocked / ".config" / "familia" / "hosts.local.yaml"
    overlay.parent.mkdir(parents=True)
    overlay.write_text("hosts: {}\n", encoding="utf-8")
    blocked.chmod(0)
    try:
        env = {
            "HOME": str(blocked),
            "FAMILIA_HOSTS_OVERLAY": str(overlay),
        }
        assert ho.resolve_overlay_path(environ=env) is None
        assert ho.load_overlay(environ=env) == {}
    finally:
        blocked.chmod(0o755)


def test_android_target_uses_overlay(tmp_path, monkeypatch):
    import subprocess
    graph = tmp_path / "graph.yaml"
    graph.write_text(textwrap.dedent("""\
        hosts:
          phone7:
            kind: phone
            addr: REPLACE_ME
            user: REPLACE_ME
            port: 8022
    """), encoding="utf-8")
    overlay = tmp_path / "hosts.local.yaml"
    overlay.write_text(textwrap.dedent("""\
        hosts:
          phone7:
            addr: 10.0.0.5
            user: u0_a9
            port: 2222
    """), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANDROID_")}
    env["FAMILIA_HOSTS_OVERLAY"] = str(overlay)
    script = os.path.join(ROOT, "scripts", "android_target.py")
    r = subprocess.run([sys.executable, script, "phone7", "--graph", str(graph)],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == ["10.0.0.5", "u0_a9", "2222"]


def test_android_target_without_overlay_fails(tmp_path, monkeypatch):
    import subprocess
    graph = tmp_path / "graph.yaml"
    graph.write_text(textwrap.dedent("""\
        hosts:
          phone7:
            kind: phone
            addr: REPLACE_ME
            user: REPLACE_ME
            port: 8022
    """), encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANDROID_")}
    env["FAMILIA_HOSTS_OVERLAY"] = str(tmp_path / "missing.yaml")
    script = os.path.join(ROOT, "scripts", "android_target.py")
    r = subprocess.run([sys.executable, script, "phone7", "--graph", str(graph)],
                       capture_output=True, text=True, env=env)
    assert r.returncode != 0


# --- Keel P4 / Sentinel N7 (#788): the generated exemption is the real, untracked generated dir ---

WILDCARD = "nodes:\n  coder: {bind: 0.0.0.0}\n"
GRAPH = {"hosts": {"note9": {"addr": "REPLACE_ME", "user": "REPLACE_ME"}}}


def test_exemption_applies_to_the_configured_generated_dir(tmp_path, monkeypatch):
    gen = tmp_path / "gen"; gen.mkdir()
    monkeypatch.setenv("FAMILIA_GENERATED_DIR", str(gen))
    f = gen / "graph-note9.yaml"; f.write_text(WILDCARD)
    assert ho.privacy_lint_graph(GRAPH, str(f), WILDCARD) == []
    assert ho.privacy_lint_path(f) == []


def test_a_directory_merely_named_generated_gets_no_exemption(tmp_path, monkeypatch):
    monkeypatch.setenv("FAMILIA_GENERATED_DIR", str(tmp_path / "real-generated"))
    other = tmp_path / "somewhere" / "generated"; other.mkdir(parents=True)
    f = other / "graph.yaml"; f.write_text(WILDCARD)
    assert ho.privacy_lint_graph(GRAPH, str(f), WILDCARD)
    assert ho.privacy_lint_graph(GRAPH, "x/generated/graph.yaml", WILDCARD)


def test_dotdot_and_symlink_escapes_from_the_generated_dir_get_no_exemption(tmp_path, monkeypatch):
    gen = tmp_path / "gen"; gen.mkdir()
    outside = tmp_path / "outside"; outside.mkdir()
    (outside / "g.yaml").write_text(WILDCARD)
    (gen / "link").symlink_to(outside)
    monkeypatch.setenv("FAMILIA_GENERATED_DIR", str(gen))
    assert ho.privacy_lint_graph(GRAPH, str(gen / ".." / "outside" / "g.yaml"), WILDCARD)
    assert ho.privacy_lint_graph(GRAPH, str(gen / "link" / "g.yaml"), WILDCARD)


def test_a_git_tracked_file_in_the_generated_dir_gets_no_exemption(tmp_path, monkeypatch):
    """The exemption is for untracked host-local output only: a tracked file under the
    generated dir is still scanned and warned (#104), not exempt."""
    import subprocess, shutil
    if not shutil.which("git"):
        pytest.skip("git not installed")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    gen = ho.Path(root) / "generated"
    tracked = subprocess.run(["git", "-C", root, "ls-files", "--", "generated"], capture_output=True, text=True)
    if tracked.returncode != 0 or not tracked.stdout.strip():
        pytest.skip("no tracked file under generated/ in this checkout")
    monkeypatch.delenv("FAMILIA_GENERATED_DIR", raising=False)
    first = tracked.stdout.split()[0]
    assert ho.privacy_lint_graph(GRAPH, os.path.join(root, first), WILDCARD)


def test_tracked_file_detection_uses_git_ls_files(tmp_path, monkeypatch):
    """Simulate 'git says tracked' and 'git says untracked' for a file inside the generated dir."""
    gen = tmp_path / "gen"; gen.mkdir()
    monkeypatch.setenv("FAMILIA_GENERATED_DIR", str(gen))
    f = gen / "graph-x.yaml"; f.write_text(WILDCARD)

    class R:
        def __init__(self, rc): self.returncode = rc
    import subprocess
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: R(0))
    assert ho.privacy_lint_graph(GRAPH, str(f), WILDCARD)            # tracked: scanned, wildcard warned
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: R(1))
    assert ho.privacy_lint_graph(GRAPH, str(f), WILDCARD) == []      # untracked: exempt
    def boom(*a, **k): raise OSError("no git")
    monkeypatch.setattr(subprocess, "run", boom)
    assert ho.privacy_lint_graph(GRAPH, str(f), WILDCARD) == []      # no git: nothing can be tracked
