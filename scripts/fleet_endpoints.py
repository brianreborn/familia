#!/usr/bin/env python3
"""Print loose coupling endpoints for one graph host: SSH, IRC, optional fleet mail pointer.

Does not start sendmail, ircd, or ssh; does not read secrets. The sendmail fleet stack
lives in a separate repo — see docs/design/fleet-external-integration.md.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import hosts_overlay as ho  # noqa: E402


def default_graph():
    return os.path.join(ROOT, "graph.yaml")


def local_graph_host(graph):
    try:
        from start_graph import select_host
        return select_host(graph)
    except Exception:
        return socket.gethostname().split(".")[0]


def irc_endpoint(cfg_path):
    p = cfg_path or os.path.join(ho.config_dir(), "familia", "irc.yaml")
    if not os.path.isfile(p):
        return None
    try:
        import irc_nexus
        h = irc_nexus.pair_transcript(p)
        if not h:
            return None
        return {"host": h["host"], "port": h["port"], "tls": h["tls"], "channel": h["channel"]}
    except Exception:
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--graph", default=default_graph())
    ap.add_argument("--host", help="graph host to describe (default: this machine)")
    ap.add_argument("--peer", help="also show reach_addr from --host to this peer")
    ap.add_argument("--irc-config")
    ap.add_argument("--json", action="store_true")
    ap.add_argument(
        "--emit-dns",
        action="store_true",
        help="print NSD zone (same as scripts/emit_dns_zone.py zone)",
    )
    a = ap.parse_args(argv)

    overlay = ho.load_overlay(graph_path=a.graph)
    graph = ho.load_graph_with_overlay(a.graph, apply_overlay=True)
    if a.emit_dns:
        import emit_dns_zone as edz

        print(edz.emit_zone_text(graph, overlay), end="")
        return 0
    here = a.host or local_graph_host(graph)
    if here not in (graph.get("hosts") or {}):
        raise SystemExit("fleet_endpoints: unknown graph host %r" % here)

    ext = overlay.get("fleet_external") or {}
    mail = ext.get("mail") if isinstance(ext.get("mail"), dict) else {}
    h = graph["hosts"][here]
    out = {
        "graph_host": here,
        "ssh": {
            "addr": ho.reach_addr(here, graph, overlay, viewer=here, purpose="service") or h.get("addr"),
            "user": h.get("user"),
            "port": h.get("port"),
        },
        "irc": irc_endpoint(a.irc_config),
        "fleet_external": {
            "repo": ext.get("repo"),
            "mail_domain": mail.get("domain"),
            "ldap_uri": (ext.get("ldap") or {}).get("uri") if isinstance(ext.get("ldap"), dict) else None,
        },
        "networks": sorted(ho.host_networks(here, graph, overlay)),
    }
    if a.peer:
        out["peer"] = a.peer
        out["peer_addr"] = ho.reach_addr(a.peer, graph, overlay, viewer=here, purpose="peer")
        out["shared_networks"] = sorted(
            ho.host_networks(here, graph, overlay) & ho.host_networks(a.peer, graph, overlay)
        )

    if a.json:
        print(json.dumps(out, indent=2, sort_keys=True))
    else:
        print("host %s" % here)
        print("  ssh     %s@%s:%s" % (out["ssh"].get("user"), out["ssh"].get("addr"), out["ssh"].get("port")))
        if out["irc"]:
            print("  irc     %s:%s tls=%s %s" % (
                out["irc"]["host"], out["irc"]["port"], out["irc"]["tls"], out["irc"]["channel"]))
        if ext.get("repo"):
            print("  fleet   repo %s (mail/ldap in that tree)" % ext["repo"])
        if a.peer:
            print("  peer %s via %s networks=%s" % (
                a.peer, out.get("peer_addr"), ",".join(out.get("shared_networks") or []) or "-"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())