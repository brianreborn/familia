"""#848 item 3: sample graph types are valid, host-neutral, and selected without the OS hostname."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import familia_yaml  # noqa: E402
import validate_graph  # noqa: E402

TYPES = ("minimal", "small", "medium", "large")


def _sample(t):
    return ROOT / "generated" / f"graph-{t}.yaml"


@pytest.mark.parametrize("t", TYPES)
def test_sample_exists_and_validates(t):
    assert _sample(t).is_file(), f"generated/graph-{t}.yaml missing"
    errs, _ = validate_graph.validate(validate_graph.load(str(_sample(t))), check_files=False)
    assert errs == []


def _fleet_names():
    g = familia_yaml.loads((ROOT / "graph.yaml").read_text(encoding="utf-8"))
    names = set()
    for k, h in (g.get("hosts") or {}).items():
        names.add(str(k).lower())
        names.update(str(n).lower() for n in (h or {}).get("local_names") or [])
    return sorted(names)


@pytest.mark.parametrize("t", TYPES)
def test_sample_carries_one_placeholder_host_and_no_fleet_names(t):
    text = _sample(t).read_text(encoding="utf-8")
    g = familia_yaml.loads(text)
    assert list(g["hosts"]) == ["local"]
    assert {n["host"] for n in g["nodes"].values()} == {"local"}
    import re
    low = text.lower()
    hit = [n for n in _fleet_names() if re.search(r"(?<![a-z0-9_])" + re.escape(n) + r"(?![a-z0-9_])", low)]
    assert hit == []


def test_sample_roles_grow_with_the_type():
    roles = {t: set(familia_yaml.loads(_sample(t).read_text(encoding="utf-8"))["nodes"]) for t in TYPES}
    assert roles["minimal"] == {"coder"}
    assert roles["small"] == {"coder", "chat", "vision", "omni"}
    assert roles["minimal"] < roles["small"] < roles["medium"]


def test_samples_are_current_with_graph_yaml(tmp_path):
    """Regenerate and compare the nodes; a stale sample says how to refresh it."""
    import graph_samples
    g = familia_yaml.loads((ROOT / "graph.yaml").read_text(encoding="utf-8"))
    for t, src in (("minimal", _src("minimal")), ("medium", _src("medium"))):
        fresh = graph_samples.build(g, src, t)
        have = familia_yaml.loads(_sample(t).read_text(encoding="utf-8"))
        assert have["nodes"] == fresh["nodes"], (
            f"generated/graph-{t}.yaml is stale: python3 scripts/graph_samples.py --type {t} --from <HOST>")


def _src(t):
    """The seed host is recorded nowhere in the sample, so recover it as the host that reproduces it."""
    import graph_samples
    g = familia_yaml.loads((ROOT / "graph.yaml").read_text(encoding="utf-8"))
    have = familia_yaml.loads(_sample(t).read_text(encoding="utf-8"))
    for h in g["hosts"]:
        try:
            if graph_samples.build(g, h, t)["nodes"] == have["nodes"]:
                return h
        except ValueError:
            continue
    pytest.fail(f"no host in graph.yaml reproduces generated/graph-{t}.yaml; regenerate it")


def test_builder_rejects_bad_input():
    import graph_samples
    g = familia_yaml.loads((ROOT / "graph.yaml").read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="unknown sample type"):
        graph_samples.build(g, next(iter(g["hosts"])), "huge")
    with pytest.raises(ValueError, match="no host"):
        graph_samples.build(g, "nope", "minimal")


def test_builder_writes_the_requested_type(tmp_path):
    g = familia_yaml.loads((ROOT / "graph.yaml").read_text(encoding="utf-8"))
    src = _src("small")
    env = dict(os.environ, FAMILIA_GENERATED_DIR=str(tmp_path))
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "graph_samples.py"), "--type", "small", "--from", src],
                       cwd=str(ROOT), env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = tmp_path / "graph-small.yaml"
    assert out.is_file()
    assert set(familia_yaml.loads(out.read_text(encoding="utf-8"))["nodes"]) == {"coder", "chat", "vision", "omni"}
    bad = subprocess.run([sys.executable, str(ROOT / "scripts" / "graph_samples.py"), "--type", "small", "--from", "nope"],
                         cwd=str(ROOT), env=env, capture_output=True, text=True)
    assert bad.returncode == 2 and "no host" in bad.stderr and "Traceback" not in bad.stderr
    assert g
