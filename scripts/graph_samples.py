#!/usr/bin/env python3
"""Build the sample graph types (generated/graph-TYPE.yaml) from graph.yaml (#848 item 3).

A sample is a starting template, not a description of any machine: it carries one
placeholder host named ``local`` and no fleet inventory. The sample's nodes are chosen by
role. The source host (--from) only says which hardware facts and placements to start from;
its name never appears in the output.

  graph_samples.py --type minimal --from HOST   # one coder
  graph_samples.py --type small   --from HOST   # coder, chat, vision, omni
  graph_samples.py --type medium  --from HOST   # coder, chat, vision, omni, guardian
  graph_samples.py --type large   --from HOST   # every role the source host runs

Writes generated/graph-TYPE.yaml (honours FAMILIA_GENERATED_DIR). `full` is graph.yaml itself.
"""
from __future__ import annotations

import argparse
import copy
import pathlib
import re
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import config_paths  # noqa: E402
import familia_yaml  # noqa: E402
from node_role import private_topology  # noqa: E402
from graph_types import alias_nodes  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
LOCAL = "local"
TYPE_ROLES = {
    "minimal": ("coder",),
    "small": ("coder", "chat", "vision", "omni"),
    "medium": ("coder", "chat", "vision", "omni", "guardian"),
    "large": None,  # every role the source host runs
}


def build(graph: dict, host: str, gtype: str) -> dict:
    if gtype not in TYPE_ROLES:
        raise ValueError(f"unknown sample type {gtype!r}; choose from {', '.join(TYPE_ROLES)}")
    if host not in (graph.get("hosts") or {}):
        raise ValueError(f"no host {host!r} in the source graph")
    g = private_topology(graph, host)
    want = TYPE_ROLES[gtype]
    nodes = {r: n for r, n in g["nodes"].items() if want is None or r in want}
    if not nodes:
        raise ValueError(f"source host runs none of the roles for {gtype!r}")
    g["nodes"] = nodes
    for n in nodes.values():
        n["host"] = LOCAL
    # One placeholder host: the source host's hardware facts, minus its names.
    h = copy.deepcopy(g["hosts"][host])
    h.pop("local_names", None)
    h.pop("notes", None)
    g["hosts"] = {LOCAL: h}
    g["transports"] = {k: dict(v, **{"from": LOCAL, "to": LOCAL}) for k, v in (g.get("transports") or {}).items()
                       if isinstance(v, dict) and v.get("kind") == "local"}
    g["meshes"] = {}
    g["options"] = {}
    used = {n.get("runtime") for n in nodes.values()}
    g["runtimes"] = {k: dict(v, hosts=[LOCAL]) for k, v in (g.get("runtimes") or {}).items()
                     if k in used and isinstance(v, dict)}
    keep_models = {n.get("model") for n in nodes.values()}
    spec = {k: v for k, v in (g.get("speculative") or {}).items()
            if isinstance(v, dict) and v.get("target") in nodes}
    for v in spec.values():
        keep_models.add(v.get("draft"))
    # Speculative names such as laptop-chat-dflash2 must not carry the source host.
    g["speculative"] = {
        "%s-dflash2" % v.get("target"): v for v in spec.values()
    }
    g["models"] = {k: v for k, v in (g.get("models") or {}).items() if k in keep_models}
    for sec in ("gateways", "agents"):
        for v in (g.get(sec) or {}).values():
            if isinstance(v, dict) and "host" in v:
                v["host"] = LOCAL
    g["pentests"] = {k: v for k, v in (g.get("pentests") or {}).items()
                     if isinstance(v, dict) and v.get("node") in nodes}
    for v in g["pentests"].values():
        sc = v.get("scope")
        if isinstance(sc, dict) and "allow" in sc:
            sc["allow"] = [LOCAL]
    # Aliases and agent bindings only for roles the sample keeps.
    g["aliases"] = {k: v for k, v in (g.get("aliases") or {}).items()
                    if isinstance(v, dict) and all(x in nodes for x in alias_nodes(v))}
    for a in (g.get("agents") or {}).values():
        if isinstance(a, dict) and isinstance(a.get("aliases"), dict):
            a["aliases"] = {k: v for k, v in a["aliases"].items() if v in g["aliases"]}
    g["agents"] = {k: a for k, a in (g.get("agents") or {}).items()
                   if not (isinstance(a, dict) and "aliases" in a and not a["aliases"])}
    return _scrub(g, _fleet_names(graph))


def _fleet_names(graph: dict) -> list:
    """Every host key and local name the source graph declares, longest first."""
    names = set()
    for k, h in (graph.get("hosts") or {}).items():
        names.add(str(k))
        for n in (h or {}).get("local_names") or []:
            names.add(str(n))
    names.discard(LOCAL)
    return sorted((n for n in names if n), key=len, reverse=True)


def _scrub(obj, names):
    """Replace machine names in free text (notes, override reasons) with 'this host'."""
    if not names:
        return obj
    rx = re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z0-9_])", re.I)

    def go(o):
        if isinstance(o, dict):
            return {k: go(v) for k, v in o.items()}
        if isinstance(o, list):
            return [go(v) for v in o]
        if isinstance(o, str) and o != LOCAL:
            return rx.sub("this host", o)
        return o
    return go(obj)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--type", required=True, choices=sorted(TYPE_ROLES))
    ap.add_argument("--from", dest="src", required=True, help="graph.yaml host whose facts seed the sample")
    ap.add_argument("--graph", default=str(ROOT / "graph.yaml"))
    args = ap.parse_args(argv)
    try:
        g = build(familia_yaml.load(args.graph) or {}, args.src, args.type)
    except ValueError as e:
        print(f"graph_samples: {e}", file=sys.stderr)
        return 2
    out = pathlib.Path(config_paths.generated_dir())
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"graph-{args.type}.yaml"
    with path.open("w", encoding="utf-8") as f:
        f.write(f"# Sample graph type '{args.type}': a starting template, not tied to any machine.\n"
                "# Generated by scripts/graph_samples.py from graph.yaml; do not hand-edit.\n"
                f"# Placeholder host '{LOCAL}': set addr/user and measured facts for your machine.\n")
        yaml.safe_dump(g, f, sort_keys=False)
    print(f"graph_samples: wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
