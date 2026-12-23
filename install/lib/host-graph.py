#!/usr/bin/env python3
"""Write this host's serve graph for familia-start. Reuses the generated graphs.

Usage:
  python3 install/lib/host-graph.py --repo DIR [--bin LLAMA_SERVER] [--host NAME] [--out DIR]

Picks generated/graph-HOST.yaml when the repo has one for this host (the
hostname pin, FAMILIA_HOST, or the OS name decides HOST). Otherwise it takes
the small sample (LFM3 coder and chat/general with DFlash2, plus VL and Omni;
placeholder host "local"), the same graph type
scripts/graph_samples.py writes. Active nodes are pointed at --bin, the
llama-server this install put on disk. Nothing else is changed: ports, model,
server_tools grants, opt-outs, and the fail-closed roles stay as the graph says.

Writes OUT/graph-STEM.yaml (default ~/.config/familia/generated) and prints STEM.
start_graph.py is then run with --graph OUT/graph-STEM.yaml --host STEM and
FAMILIA_GENERATED_DIR=OUT.
"""
import argparse
import os
import sys

import yaml


def pick(repo, host):
    gen = os.path.join(repo, "generated")
    for name in ("graph-%s.local.yaml" % host, "graph-%s.yaml" % host):
        if host and os.path.isfile(os.path.join(gen, name)):
            return os.path.join(gen, name), host
    small = os.path.join(gen, "graph-small.yaml")
    if os.path.isfile(small):
        return small, "local"
    return os.path.join(gen, "graph-minimal.yaml"), "local"


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--bin", default="")
    ap.add_argument("--host", default="")
    ap.add_argument("--out", default="")
    a = ap.parse_args(argv)
    repo = os.path.abspath(a.repo)
    sys.path.insert(0, os.path.join(repo, "scripts"))
    host = a.host or os.environ.get("FAMILIA_HOST", "")
    if not host:
        import hostname_pin
        host = hostname_pin.resolve_candidate()
    src, stem = pick(repo, host.strip().split(".", 1)[0])
    with open(src, encoding="utf-8") as fh:
        graph = yaml.safe_load(fh)
    if a.bin:
        for node in (graph.get("nodes") or {}).values():
            rt = (graph.get("runtimes") or {}).get(node.get("runtime"))
            if rt and rt.get("kind") == "llama-server" and node.get("status", "active") == "active":
                rt["bin"] = a.bin
    out = a.out or os.path.join(os.path.expanduser("~"), ".config", "familia", "generated")
    os.makedirs(out, exist_ok=True)
    dest = os.path.join(out, "graph-%s.yaml" % stem)
    tmp = dest + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# Written by install/lib/host-graph.py from %s; do not hand-edit.\n" % os.path.relpath(src, repo))
        yaml.safe_dump(graph, fh, sort_keys=False)
    os.replace(tmp, dest)
    print(stem)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
