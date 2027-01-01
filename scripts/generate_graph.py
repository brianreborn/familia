#!/usr/bin/env python3
"""generate_graph.py – Build a per-host graph (private topology by default).

Usage:
  ./scripts/generate_graph.py <host> [--set <node>=<model_key> ...]
  ./scripts/generate_graph.py <host> --fleet-merge   # legacy: full fleet dump + overrides

Default (--private): only nodes with host=<host>, renamed to type/role keys
(coder, chat, embed, …). Placement stays on node.host. Fleet graph.yaml uses
capability names (removed-large-coder, cuda-sm11-decision); this script collapses
them to the type name on the private graph. Host-prefixed ids are legacy.

Writes generated/graph-<host>.yaml (comments from fleet graph are not preserved;
edit graph.yaml then regenerate).

Host-local listener binds (all-interfaces or other private address literals)
are kept out of the published graph-HOST.yaml file (#104). The realized graph
is written next to it as untracked graph-HOST.local.yaml, which start_graph.py
prefers when present. The privacy lint already exempts that untracked file.
"""
import argparse
import pathlib
import sys
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from node_role import private_topology, resolve_model_assign  # noqa: E402
from box_archetypes import shape_for, shape_header_lines, merge_shape_roles  # noqa: E402

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
import familia_yaml  # DUP-01 loader owner
BASE_GRAPH = REPO_ROOT / "graph.yaml"
OVERrides_FILE = REPO_ROOT / "config" / "host-overrides.yaml"
import os
# FAMILIA_GENERATED_DIR redirects output (tests use tmp; CFG-FILE-007b)
import config_paths  # noqa: E402
OUTPUT_DIR = pathlib.Path(config_paths.generated_dir())


def _forbidden_listener_literal(value) -> bool:
    """True when a bind literal would fail the #104 raw-text privacy lint.

    Loopback listeners are allowed in tracked node binds; unspecified and
    private/link-local addresses are not.
    """
    if value is None:
        return False
    import hosts_overlay
    if hosts_overlay.is_placeholder(value):
        return False
    return hosts_overlay._private_ip_literal(str(value).strip()) is not None


def _concrete_ip(value) -> bool:
    if value is None:
        return False
    import hosts_overlay
    if hosts_overlay.is_placeholder(value):
        return False
    import ipaddress
    try:
        ipaddress.ip_address(str(value).strip())
        return True
    except ValueError:
        return False


def sanitize_graph_for_tracked(graph: dict) -> tuple:
    """Return (tracked-safe copy, True if any host-local literal was stripped)."""
    import copy
    import hosts_overlay
    g = copy.deepcopy(graph)
    changed = False

    def _set(dest, key, replacement, predicate):
        nonlocal changed
        if not isinstance(dest, dict) or key not in dest:
            return
        if predicate(dest.get(key)):
            dest[key] = replacement
            changed = True

    for _name, node in (g.get("nodes") or {}).items():
        _set(node, "bind", "127.0.0.1", _forbidden_listener_literal)
    for _name, gw in (g.get("gateways") or {}).items():
        _set(gw, "bind", "127.0.0.1", _forbidden_listener_literal)
    for _name, mesh in (g.get("meshes") or {}).items():
        _set(mesh, "bind", "REPLACE_ME", _concrete_ip)
    for _name, host in (g.get("hosts") or {}).items():
        _set(host, "addr", "REPLACE_ME", _concrete_ip)
        user = host.get("user") if isinstance(host, dict) else None
        if user is not None and not hosts_overlay.is_placeholder(user):
            host["user"] = "REPLACE_ME"
            changed = True
    return g, changed


def _write_graph_yaml(path: pathlib.Path, graph: dict, header_lines) -> None:
    with path.open("w", encoding="utf-8") as f:
        for line in header_lines:
            f.write(line + "\n")
        yaml.safe_dump(graph, f, sort_keys=False)



def load_yaml(path: pathlib.Path):
    return familia_yaml.load(str(path)) or {}  # DUP-01


def merge_dict(base: dict, overrides: dict):
    for k, v in overrides.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            merge_dict(base[k], v)
        else:
            base[k] = v
    return base


def parse_set_args(set_args, graph):
    """Parse node=model_key (models: keys only)."""
    result = {}
    for item in set_args:
        if "=" not in item:
            raise ValueError(f"Invalid --set argument: {item!r}")
        node, model = item.split("=", 1)
        model = resolve_model_assign(graph, model)
        result.setdefault("nodes", {})[node] = {"model": model}
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Write generated/graph-HOST.yaml (private type-named topology by default).",
        epilog="Example: ./scripts/generate_graph.py angel",
    )
    parser.add_argument("host", help="Name of the host defined in the graph's hosts section")
    parser.add_argument(
        "--set",
        dest="set_args",
        action="append",
        default=[],
        help="Override node model on the output graph: <node>=<models-key>",
    )
    parser.add_argument(
        "--fleet-merge",
        action="store_true",
        help="Legacy: copy full fleet graph + overrides (keeps host-prefixed keys)",
    )
    parser.add_argument(
        "--private",
        action="store_true",
        default=True,
        help="Private topology (default): type-named nodes for this host only",
    )
    parser.add_argument(
        "--no-private",
        action="store_true",
        help="Disable private topology (same as --fleet-merge)",
    )
    parser.add_argument(
        "--graph",
        default=None,
        help="Path to base graph.yaml (default: repo root graph.yaml)",
    )
    args = parser.parse_args(argv)
    private = not (args.fleet_merge or args.no_private)
    base_graph = pathlib.Path(args.graph) if args.graph else BASE_GRAPH

    hosts = (load_yaml(base_graph).get("hosts") or {}) if base_graph.is_file() else {}
    if hosts and args.host not in hosts:
        sys.exit(f"generate_graph: no host {args.host!r} in {base_graph.name}. Hosts: {', '.join(sorted(hosts))}")
    if not base_graph.is_file():
        sys.exit(f"Base graph not found at {base_graph}")

    base = load_yaml(base_graph)
    if OVERrides_FILE.is_file():
        all_overrides = load_yaml(OVERrides_FILE)
        host_overrides = all_overrides.get(args.host, {})
        if host_overrides:
            base = merge_dict(base, host_overrides)

    rename = {}
    if private:
        try:
            from node_role import infer_role, host_prefixes  # noqa: F401
            # Capture rename for the banner
            local = {
                n: d for n, d in (base.get("nodes") or {}).items()
                if isinstance(d, dict) and d.get("host") == args.host
            }
            for old, node in local.items():
                rename[old] = infer_role(old, node, base)
            base = private_topology(base, args.host)
        except ValueError as e:
            sys.exit(f"generate_graph: {e}")

    # Angel's measured LFM3 main-only throughput exceeds DFlash2. Keep
    # the draft available for explicit experiments on the generated graph.
    if args.host == "angel" and os.getenv("FAMILIA_DFLASH2") == "1":
        for key in ("freebsd-coder-dflash2", "freebsd-chat-dflash2"):
            spec = base.get("speculative", {}).get(key)
            if spec and spec.get("spec_type") == "draft-dflash2":
                spec["status"] = "experimental"

    if args.set_args:
        try:
            cli_overrides = parse_set_args(args.set_args, base)
        except ValueError as e:
            sys.exit(f"generate_graph: {e}")
        base = merge_dict(base, cli_overrides)

    out_dir = pathlib.Path(config_paths.generated_dir())
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"graph-{args.host}.yaml"
    local_path = out_dir / f"graph-{args.host}.local.yaml"
    # Never persist internal bookkeeping keys
    base.pop("_familia_private", None)

    host_meta = (base.get("hosts") or {}).get(args.host) or {}
    kind = host_meta.get("kind") or "unknown"
    shape = shape_for(kind)
    # Order private nodes by platform shape roles, then any extras (overrides stay as-is).
    nodes = base.get("nodes") or {}
    if isinstance(nodes, dict) and nodes:
        ordered = {}
        for role in merge_shape_roles(nodes, kind):
            if role in nodes:
                ordered[role] = nodes[role]
        for role, nd in nodes.items():
            if role not in ordered:
                ordered[role] = nd
        base["nodes"] = ordered

    implied = list(shape.get("roles") or [])
    present = list((base.get("nodes") or {}).keys())
    missing = [r for r in implied if r not in present]
    header = [
        "# Generated by scripts/generate_graph.py — do not hand-edit.",
        f"# host: {args.host}  private: {str(private).lower()}",
    ]
    if rename:
        header.append("# renamed: " + ", ".join(f"{a}->{b}" for a, b in sorted(rename.items())))
    header.append("# Source of truth: graph.yaml (regenerate after edits).")
    header.extend(shape_header_lines(kind, args.host))
    if missing:
        header.append(
            "# shape roles not yet placed on this host (add in graph.yaml or --set): "
            + ", ".join(missing)
        )

    tracked_graph, needs_local = sanitize_graph_for_tracked(base)
    _write_graph_yaml(out_path, tracked_graph, header)
    if needs_local:
        local_header = list(header)
        local_header.insert(
            1,
            "# Host-local realized graph (untracked). May contain listener binds "
            "that are warned in tracked config (#104). Do not commit.",
        )
        _write_graph_yaml(local_path, base, local_header)
    elif local_path.is_file():
        local_path.unlink()
    mode = "private type-named" if private else "fleet-merge"
    print(f"Generated {mode} graph for host '{args.host}' → {out_path}")
    if needs_local:
        print(f"Host-local realized graph (untracked) → {local_path}")
    print(f"Platform kind={kind!r} shape roles={shape.get('roles')}")
    if rename:
        print("Renamed:", ", ".join(f"{a}→{b}" for a, b in sorted(rename.items())))
    print("Nodes:", ", ".join(f"{n} (model={(base.get('nodes') or {}).get(n, {}).get('model')}, "
                              f"status={(base.get('nodes') or {}).get(n, {}).get('status')})"
                              for n in (base.get("nodes") or {})))



if __name__ == "__main__":
    main()
