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
    # A host without its own graph falls back to the small sample graph, whose
    # host is "local". Its persistent override must win over that sample.
    local = os.path.join(gen, "graph-local.local.yaml")
    if os.path.isfile(local):
        return local, "local"
    small = os.path.join(gen, "graph-small.yaml")
    if os.path.isfile(small):
        return small, "local"
    return os.path.join(gen, "graph-minimal.yaml"), "local"



def apply_cpu_threads(graph, stem):
    """CPU thread default for x86 hosts with AMX or AVX-512.

    The sample graphs carry threads: 2 on every node (copied from the phone and
    laptop profiles). On an 8-core Xeon with AMX + AVX-512, llama-bench on
    LFM3-1.7B Q4_K_M gave tg 9.1 t/s at 2 threads, 17.4 at 4, 25.2 at 6 and
    29.3 at 8, so CPU nodes get every CPU the host has. Only nodes that run on
    the CPU (offload ngl 0) and whose threads are below that count change; GPU
    nodes, phones and hosts without AMX/AVX-512 keep the graph's value.
    FAMILIA_CPU_THREADS overrides the count; FAMILIA_CPU_THREADS=graph keeps the graph.
    """
    import platform
    override = os.environ.get("FAMILIA_CPU_THREADS", "").strip()
    if override == "graph":
        return
    if platform.machine().lower() not in ("x86_64", "amd64", "i386", "i686"):
        return
    if not override and not _x86_cpu_accel():
        return
    try:
        want = int(override) if override else (os.cpu_count() or 0)
    except ValueError:
        return
    if want < 1:
        return
    hosts = graph.get("hosts") or {}
    for node in (graph.get("nodes") or {}).values():
        if not isinstance(node, dict):
            continue
        # Only the placeholder host "local" of the sample graphs describes the machine
        # running this script. Named fleet hosts (angel, box, ...) may be other machines,
        # so their graphs keep their own thread values.
        if node.get("host") != "local" or stem != "local":
            continue
        host = hosts.get(node.get("host")) or {}
        kind = str(host.get("kind", ""))
        osname = str(host.get("os", ""))
        if kind in ("phone", "tablet", "watch") or osname.startswith("android"):
            continue
        offload = node.get("offload") or {}
        if str(offload.get("backend", "cpu")) != "cpu" or int(offload.get("ngl") or 0) != 0:
            continue
        current = node.get("threads")
        if current is None or int(current) < want:
            node["threads"] = want


def _x86_cpu_accel():
    path = os.environ.get("FAMILIA_CPUINFO", "/proc/cpuinfo")
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("flags") or line.startswith("Features"):
                    flags = set(line.split(":", 1)[1].split())
                    return "amx_tile" in flags or "avx512f" in flags
    except OSError:
        return False
    return False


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
    apply_cpu_threads(graph, stem)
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
