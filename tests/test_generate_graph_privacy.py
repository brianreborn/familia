"""generate_graph must not write host-local wildcard binds into a tracked graph (#104)."""
import os
import sys
import textwrap
from pathlib import Path

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import hosts_overlay as ho  # noqa: E402


WILDCARD = "0.0.0.0"


def _overrides(path: Path) -> None:
    # host-overrides.yaml is merged as the per-host mapping (see generate_graph.py).
    path.write_text(
        textwrap.dedent(
            f"""            miryam:
              nodes:
                coder:
                  bind: {WILDCARD}
              gateways:
                roomz:
                  bind: {WILDCARD}
            """
        ),
        encoding="utf-8",
    )


def test_generate_graph_keeps_wildcard_bind_out_of_tracked_output(tmp_path, monkeypatch):
    """Regression: a miryam render that needs an all-interfaces listener must
    leave the published generated/graph-HOST.yaml free of private/unspecified
    address literals, and keep the realized bind on an untracked host-local
    file so start can still use it. On 68bc2d1 the realized bind is written
    into the tracked output and there is no .local.yaml sidecar."""
    monkeypatch.setenv("FAMILIA_GENERATED_DIR", str(tmp_path))
    overrides = tmp_path / "host-overrides.yaml"
    _overrides(overrides)

    import generate_graph as gg
    monkeypatch.setattr(gg, "OVERrides_FILE", overrides)
    monkeypatch.setattr(gg, "OUTPUT_DIR", Path(tmp_path))
    gg.main(["miryam"])

    tracked = tmp_path / "graph-miryam.yaml"
    local = tmp_path / "graph-miryam.local.yaml"
    assert tracked.is_file(), "generate_graph must still write graph-HOST.yaml"
    tracked_text = tracked.read_text(encoding="utf-8")
    assert WILDCARD not in tracked_text
    assert ho.privacy_lint_path(tracked) == [], ho.privacy_lint_path(tracked)

    assert local.is_file(), "realized wildcard bind must live in untracked graph-HOST.local.yaml"
    local_text = local.read_text(encoding="utf-8")
    assert WILDCARD in local_text
    realized = yaml.safe_load(local_text)
    assert realized["nodes"]["coder"]["bind"] == WILDCARD
    assert (realized.get("gateways") or {}).get("roomz", {}).get("bind") == WILDCARD
    # Untracked output under the configured generated dir is exempt (#788).
    assert ho.privacy_lint_path(local) == [], ho.privacy_lint_path(local)


def test_generate_graph_unlinks_stale_host_local_sidecar(tmp_path, monkeypatch):
    monkeypatch.setenv("FAMILIA_GENERATED_DIR", str(tmp_path))
    import generate_graph as gg
    overrides = tmp_path / "host-overrides.yaml"
    _overrides(overrides)
    monkeypatch.setattr(gg, "OVERrides_FILE", overrides)
    monkeypatch.setattr(gg, "OUTPUT_DIR", Path(tmp_path))
    gg.main(["miryam"])
    local = tmp_path / "graph-miryam.local.yaml"
    assert local.is_file()
    monkeypatch.setattr(gg, "OVERrides_FILE", tmp_path / "missing-overrides.yaml")
    gg.main(["miryam"])
    assert not local.is_file()


def test_tracked_wildcard_bind_warns_and_does_not_block_load_or_start(tmp_path):
    """A tracked graph with an all-interfaces bind must warn (#104) and still load/start."""
    import subprocess
    src = Path(ROOT) / "examples" / "graphs" / "two-host.yaml"
    graph = yaml.safe_load(src.read_text(encoding="utf-8"))
    graph["nodes"]["chat"]["bind"] = WILDCARD
    path = tmp_path / "graph.yaml"
    path.write_text(yaml.safe_dump(graph, sort_keys=False), encoding="utf-8")

    v = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "validate_graph.py"),
         "--graph", str(path), "--no-files"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert v.returncode == 0, v.stderr
    assert "graph: WARNING:" in v.stderr
    assert WILDCARD in v.stderr and "#104" in v.stderr
    assert "graph.yaml" in v.stderr
    assert not any("ERROR" in line and WILDCARD in line for line in v.stderr.splitlines())

    s = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "start_graph.py"),
         "--graph", str(path), "--host", "h1", "--dry-run", "--fleet"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert s.returncode == 0, s.stderr
    assert "familia-graph: WARNING:" in s.stderr
    assert WILDCARD in s.stderr and "#104" in s.stderr

