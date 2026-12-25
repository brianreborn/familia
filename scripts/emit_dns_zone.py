#!/usr/bin/env python3
"""Emit NSD zone data and resolver templates from graph.yaml + hosts overlay.

Authoritative names default to the internal zone **familia** (FQDN host.familia.).
Familia routing still uses overlay literals; this output is for other apps and krb5 SRV.

See docs/design/dns-fleet.md and config/dns/*.template.
"""
from __future__ import annotations

import argparse
import datetime
import ipaddress
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import hosts_overlay as ho  # noqa: E402

DEFAULT_ZONE = "familia"
DNS_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", re.I)
CONFIG_DNS = ROOT / "config" / "dns"
ADVISORY_HOSTS_PATH = CONFIG_DNS / "advisory-hosts.yaml"


def normalize_zone(name: str | None) -> str:
    z = (name or DEFAULT_ZONE).strip().strip(".")
    if not z or not DNS_LABEL_RE.match(z.split(".")[-1] if "." in z else z):
        raise ValueError("invalid dns zone %r" % name)
    # Single-label internal TLD by default (familia); allow home.familia style if set.
    labels = z.split(".")
    for label in labels:
        if not DNS_LABEL_RE.match(label):
            raise ValueError("invalid dns zone label %r in %r" % (label, name))
    return z


def dns_config(overlay: dict | None) -> dict:
    """Overlay `dns:` block with defaults."""
    raw = (overlay or {}).get("dns") if isinstance((overlay or {}).get("dns"), dict) else {}
    zone = normalize_zone(raw.get("zone"))
    realm = raw.get("krb5_realm") or zone.split(".")[-1].upper()
    soa_host = raw.get("soa_host") or raw.get("primary") or "miryam"
    ns_hosts = raw.get("ns_hosts")
    if not isinstance(ns_hosts, list) or not ns_hosts:
        ns_hosts = [soa_host]
    kdc_hosts = raw.get("kdc_hosts")
    if not isinstance(kdc_hosts, list) or not kdc_hosts:
        kdc_hosts = [soa_host]
    upstream = raw.get("upstream_dns") or "127.0.0.53"
    auth_addr = raw.get("authoritative_addr")
    return {
        "zone": zone,
        "krb5_realm": str(realm).strip(),
        "soa_host": str(soa_host).strip(),
        "ns_hosts": [str(x).strip() for x in ns_hosts if x],
        "kdc_hosts": [str(x).strip() for x in kdc_hosts if x],
        "upstream_dns": str(upstream).strip(),
        "authoritative_addr": str(auth_addr).strip() if auth_addr else None,
    }


def fqdn(host: str, zone: str) -> str:
    return "%s.%s." % (host, zone)


def _parse_ip(addr: str):
    host = str(addr).strip().split("%", 1)[0]
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def host_service_addr(host: str, graph: dict, overlay: dict | None) -> str | None:
    a = ho.listen_addr(host, graph, overlay)
    if a:
        return a
    a = ho.reach_addr(host, graph, overlay, purpose="service")
    if a and ho._literal_non_loopback(a):
        return a
    return None


def iter_dns_hosts(graph: dict) -> list[str]:
    hosts = graph.get("hosts") or {}
    names = []
    for name, spec in sorted(hosts.items()):
        if not isinstance(spec, dict):
            continue
        if spec.get("alias_of"):
            continue
        names.append(name)
    return names


def authoritative_hub_ip(cfg: dict, graph: dict, overlay: dict | None) -> str | None:
    if cfg.get("authoritative_addr"):
        ip = _parse_ip(cfg["authoritative_addr"])
        if ip:
            return str(ip)
    for h in cfg["ns_hosts"]:
        a = host_service_addr(h, graph, overlay)
        if a:
            return a.split("%", 1)[0]
    return None


def zone_serial(when: datetime.date | None = None) -> int:
    d = when or datetime.date.today()
    return d.year * 10000 + d.month * 100 + d.day


def emit_zone_text(
    graph: dict,
    overlay: dict | None,
    *,
    zone: str | None = None,
    include_loopback: bool = False,
    serial: int | None = None,
) -> str:
    cfg = dns_config(overlay)
    if zone:
        cfg["zone"] = normalize_zone(zone)
    z = cfg["zone"]
    origin = z + "."
    ser = serial if serial is not None else zone_serial()
    soa_fqdn = fqdn(cfg["soa_host"], z)
    lines = [
        "; familia emit_dns_zone — graph + overlay (do not edit; regenerate)",
        "$ORIGIN %s" % origin,
        "$TTL 3600",
        "@\tIN\tSOA\t%s hostmaster.%s (\n\t\t%010d ; serial\n\t\t3600 ; refresh\n\t\t600 ; retry\n\t\t604800 ; expire\n\t\t3600 ; minimum\n\t\t)"
        % (soa_fqdn, origin, ser),
    ]
    for ns in cfg["ns_hosts"]:
        if ns in (graph.get("hosts") or {}):
            lines.append("@\tIN\tNS\t%s" % fqdn(ns, z))
    for h in iter_dns_hosts(graph):
        addr = host_service_addr(h, graph, overlay)
        if not addr:
            continue
        ip = _parse_ip(addr)
        if not ip:
            continue
        if ip.is_loopback and not include_loopback:
            continue
        if ip.version == 4:
            lines.append("%s\tIN\tA\t%s" % (h, ip))
        else:
            lines.append("%s\tIN\tAAAA\t%s" % (h, ip))
    # Static krb5 discovery (optional for clients; see docs/design/dns-fleet.md).
    realm = cfg["krb5_realm"]
    lines.append("_kerberos\tIN\tTXT\t\"%s\"" % realm.replace('"', ""))
    for kdc in cfg["kdc_hosts"]:
        if kdc not in (graph.get("hosts") or {}):
            continue
        target = fqdn(kdc, z)
        lines.append("_kerberos._udp\tIN\tSRV\t0 0 88 %s" % target)
        lines.append("_kerberos._tcp\tIN\tSRV\t0 0 88 %s" % target)
    if len(cfg["kdc_hosts"]) == 1 and cfg["kdc_hosts"][0] in (graph.get("hosts") or {}):
        primary = fqdn(cfg["kdc_hosts"][0], z)
        lines.append("_kerberos-master._udp\tIN\tSRV\t0 0 88 %s" % primary)
        lines.append("_kpasswd._udp\tIN\tSRV\t0 0 464 %s" % primary)
    lines.append("")
    return "\n".join(lines)


def emit_hosts_fragment(graph: dict, overlay: dict | None, *, zone: str | None = None) -> str:
    cfg = dns_config(overlay)
    if zone:
        cfg["zone"] = normalize_zone(zone)
    z = cfg["zone"]
    lines = ["# familia emit_dns_zone (zone %s)" % z]
    for h in iter_dns_hosts(graph):
        addr = host_service_addr(h, graph, overlay)
        if not addr or not ho._literal_non_loopback(addr.split("%", 1)[0]):
            continue
        ip = addr.split("%", 1)[0]
        name = "%s.%s" % (h, z)
        lines.append("%s\t%s %s" % (ip, name, h))
    lines.append("")
    return "\n".join(lines)


def _load_template(name: str) -> str:
    path = CONFIG_DNS / name
    if not path.is_file():
        raise FileNotFoundError(path)
    return path.read_text(encoding="utf-8")


def _substitute(template: str, mapping: dict) -> str:
    out = template
    for key, val in mapping.items():
        out = out.replace("@" + key + "@", str(val))
    return out


def emit_unbound_local(
    graph: dict,
    overlay: dict | None,
    *,
    zone: str | None = None,
    nsd_addr: str | None = None,
    upstream: str | None = None,
) -> str:
    cfg = dns_config(overlay)
    if zone:
        cfg["zone"] = normalize_zone(zone)
    hub = nsd_addr or authoritative_hub_ip(cfg, graph, overlay)
    if not hub:
        raise SystemExit("emit_dns_zone: need NSD hub IP (dns.authoritative_addr or reachable ns_hosts)")
    up = upstream or cfg["upstream_dns"]
    tpl = _load_template("unbound-local.conf.template")
    return _substitute(
        tpl,
        {
            "ZONE": cfg["zone"],
            "ZONE_DOT": cfg["zone"] + ".",
            "NSD_ADDR": hub,
            "UPSTREAM_DNS": up,
        },
    )


def emit_unbound_stub(
    graph: dict,
    overlay: dict | None,
    *,
    zone: str | None = None,
    nsd_addr: str | None = None,
) -> str:
    """Stub-zone fragment only (FreeBSD local-unbound conf.d; no second listener)."""
    cfg = dns_config(overlay)
    if zone:
        cfg["zone"] = normalize_zone(zone)
    hub = nsd_addr or authoritative_hub_ip(cfg, graph, overlay)
    if not hub:
        raise SystemExit("emit_dns_zone: need NSD hub IP (dns.authoritative_addr or reachable ns_hosts)")
    tpl = _load_template("unbound-stub-zone.conf.template")
    return _substitute(
        tpl,
        {
            "ZONE": cfg["zone"],
            "ZONE_DOT": cfg["zone"] + ".",
            "NSD_ADDR": hub,
        },
    )


def nsd_deploy_paths() -> tuple[Path, Path, Path, Path]:
    """(etcdir, main_nsd.conf, familia fragment, zonefile)."""
    try:
        sysname = os.uname().sysname
    except AttributeError:
        sysname = sys.platform
    if sysname == "FreeBSD":
        etcdir = Path("/usr/local/etc/nsd")
        return (
            etcdir,
            etcdir / "nsd.conf",
            etcdir / "familia-nsd.conf",
            etcdir / "familia.zone",
        )
    etcdir = Path("/etc/nsd")
    return (
        etcdir,
        etcdir / "nsd.conf",
        etcdir / "nsd.conf.d" / "familia.conf",
        etcdir / "familia.zone",
    )


def emit_nsd_conf(
    graph: dict,
    overlay: dict | None,
    *,
    zone: str | None = None,
    listen: str | None = None,
    zonefile: Path | str | None = None,
    nsd_addr: str | None = None,
) -> str:
    """NSD fragment: LAN-bound authoritative server for the familia zone."""
    cfg = dns_config(overlay)
    if zone:
        cfg["zone"] = normalize_zone(zone)
    lip = listen or nsd_addr or authoritative_hub_ip(cfg, graph, overlay)
    if not lip:
        raise SystemExit("emit_dns_zone: need --listen, --nsd-addr, or dns.authoritative_addr / ns_hosts")
    lip = str(lip).split("%", 1)[0]
    _, _, _, default_zone = nsd_deploy_paths()
    zpath = Path(zonefile) if zonefile else default_zone
    zname = cfg["zone"]
    return (
        "# familia emit_dns_zone nsd-conf — authoritative only, no recursion\n"
        "server:\n"
        "    ip-address: %s@53\n"
        "    hide-version: yes\n"
        "\n"
        'zone:\n'
        '    name: "%s"\n'
        '    zonefile: "%s"\n'
    ) % (lip, zname, zpath)


def dns_status_lines(
    graph: dict,
    overlay: dict | None,
    *,
    zone: str | None = None,
    nsd_addr: str | None = None,
) -> list[str]:
    cfg = dns_config(overlay)
    if zone:
        cfg["zone"] = normalize_zone(zone)
    hub = nsd_addr or authoritative_hub_ip(cfg, graph, overlay) or "?"
    z = cfg["zone"]
    _, _, frag, zpath = nsd_deploy_paths()
    host = iter_dns_hosts(graph)[0] if iter_dns_hosts(graph) else "miryam"
    lines = [
        "familia DNS (advisory; graph router uses overlay IPs)",
        "  zone suffix:   %s  (e.g. %s.%s)" % (z, host, z),
        "  NSD hub IP:    %s" % hub,
        "  zone file:     %s" % zpath,
        "  NSD fragment:  %s" % frag,
        "  user bundle:   %s" % user_dns_dir(),
        "",
        "Top-level commands:",
        "  familia dns emit          print zone file",
        "  familia dns apply         write ~/.config/familia/dns/",
        "  sudo familia dns nsd      install/configure NSD on this hub",
        "  familia dns status        this summary",
        "",
        "Query:",
        "  drill @%s %s.%s A" % (hub, host, z),
        "  dig @%s _kerberos._udp.%s SRV" % (hub, z),
    ]
    return lines


def emit_resolved_dropin(
    graph: dict,
    overlay: dict | None,
    *,
    zone: str | None = None,
    nsd_addr: str | None = None,
    upstream: str | None = None,
) -> str:
    cfg = dns_config(overlay)
    if zone:
        cfg["zone"] = normalize_zone(zone)
    hub = nsd_addr or authoritative_hub_ip(cfg, graph, overlay)
    if not hub:
        raise SystemExit("emit_dns_zone: need NSD hub IP (dns.authoritative_addr or reachable ns_hosts)")
    up = upstream or cfg["upstream_dns"]
    tpl = _load_template("resolved-familia.conf.template")
    return _substitute(
        tpl,
        {
            "ZONE": cfg["zone"],
            "NSD_ADDR": hub,
            "UPSTREAM_DNS": up,
        },
    )


def default_graph() -> str:
    return str(ROOT / "graph.yaml")


DNS_SUBCOMMANDS = frozenset(
    {
        "zone",
        "hosts",
        "unbound",
        "unbound-stub",
        "resolved",
        "nsd-conf",
        "status",
        "apply",
        "all",
    }
)
DNS_GLOBAL_OPTS = frozenset(
    {"--graph", "--zone", "--nsd-addr", "--upstream", "--out-dir", "--include-loopback"}
)
DNS_GLOBAL_VALUE_OPTS = frozenset({"--graph", "--zone", "--nsd-addr", "--upstream", "--out-dir"})


def normalize_cli_argv(argv: list[str] | None) -> list[str]:
    """Move global flags before the subcommand (familia menu passes graph after status)."""
    if not argv:
        return []
    out: list[str] = []
    argv = list(argv)
    sub_idx = next((i for i, a in enumerate(argv) if a in DNS_SUBCOMMANDS), None)
    if sub_idx is None:
        return argv
    pre = argv[:sub_idx]
    sub = argv[sub_idx]
    tail = argv[sub_idx + 1 :]
    moved: list[str] = []
    rest: list[str] = []
    i = 0
    while i < len(tail):
        a = tail[i]
        if a == "--include-loopback":
            moved.append(a)
            i += 1
            continue
        if a.startswith("--") and "=" in a:
            opt = a.split("=", 1)[0]
            if opt in DNS_GLOBAL_VALUE_OPTS:
                moved.append(a)
            else:
                rest.append(a)
            i += 1
            continue
        if a in DNS_GLOBAL_VALUE_OPTS:
            if i + 1 < len(tail):
                moved.extend([a, tail[i + 1]])
                i += 2
            else:
                rest.append(a)
                i += 1
            continue
        if a in DNS_GLOBAL_OPTS:
            moved.append(a)
            i += 1
            continue
        rest.append(a)
        i += 1
    return pre + moved + [sub] + rest


def _load_advisory_mapping(path: Path) -> dict:
    """Load advisory-hosts.yaml with PyYAML, else the stdlib familia_yaml reader."""
    try:
        import familia_yaml

        data = familia_yaml.load(path) or {}
    except Exception:
        try:
            import yaml

            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except Exception:
            return {}
    return data if isinstance(data, dict) else {}


def merge_advisory_dns_hosts(overlay: dict | None) -> dict:
    """Fill overlay host addrs from config/dns/advisory-hosts.yaml when not set locally."""
    out = dict(overlay or {})
    if not ADVISORY_HOSTS_PATH.is_file():
        return out
    data = _load_advisory_mapping(ADVISORY_HOSTS_PATH)
    if not data:
        return out
    adv = data.get("hosts")
    if isinstance(adv, dict):
        out_hosts = dict(out.get("hosts") or {})
        for name, spec in adv.items():
            if not isinstance(spec, dict):
                continue
            cur = dict(out_hosts.get(name) or {})
            if spec.get("addr") and not cur.get("addr"):
                cur["addr"] = spec["addr"]
            if spec.get("addrs") and not cur.get("addrs"):
                cur["addrs"] = spec["addrs"]
            if cur:
                out_hosts[name] = cur
        out["hosts"] = out_hosts
    adv_dns = data.get("dns")
    if isinstance(adv_dns, dict):
        out_dns = dict(out.get("dns") or {})
        for key, val in adv_dns.items():
            if key not in out_dns and val is not None:
                out_dns[key] = val
        out["dns"] = out_dns
    return out


def user_dns_dir(environ=None) -> Path:
    env = environ if environ is not None else os.environ
    base = env.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "familia" / "dns"


def _bundle_bytes(
    graph: dict,
    overlay: dict | None,
    *,
    zone: str | None,
    include_loopback: bool,
    zone_kw: dict,
) -> dict[str, bytes]:
    return {
        "familia.zone": emit_zone_text(
            graph, overlay, zone=zone, include_loopback=include_loopback
        ).encode("utf-8"),
        "hosts.familia": emit_hosts_fragment(graph, overlay, zone=zone).encode("utf-8"),
        "unbound-local.conf": emit_unbound_local(**zone_kw).encode("utf-8"),
        "resolved-familia.conf": emit_resolved_dropin(**zone_kw).encode("utf-8"),
    }


def write_dns_bundle(
    dest: Path,
    graph: dict,
    overlay: dict | None,
    *,
    zone: str | None = None,
    include_loopback: bool = False,
    zone_kw: dict | None = None,
) -> list[Path]:
    """Write generated DNS artifacts into dest (created if missing)."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    zk = zone_kw or dict(
        graph=graph,
        overlay=overlay,
        zone=zone,
        nsd_addr=None,
        upstream=None,
    )
    written = []
    for name, data in _bundle_bytes(
        graph, overlay, zone=zone, include_loopback=include_loopback, zone_kw=zk
    ).items():
        path = dest / name
        path.write_bytes(data)
        written.append(path)
    cfg = dns_config(overlay)
    if zone:
        cfg["zone"] = normalize_zone(zone)
    readme = dest / "README.txt"
    readme.write_text(
        "\n".join(
            [
                "familia dns apply — generated files (safe to regenerate)",
                "",
                "User install (this directory):",
                "  - familia.zone → copy to NSD hub zonefile, then: nsd-control reload",
                "  - unbound-local.conf → /etc/unbound/conf.d/ or include from unbound.conf",
                "  - resolved-familia.conf → /etc/systemd/resolved.conf.d/ (Linux)",
                "  - hosts.familia → append or merge into /etc/hosts (optional)",
                "",
                "Local Unbound: point resolv.conf nameserver at 127.0.0.1 after enabling unbound-local.conf.",
                "systemd-resolved: copy resolved-familia.conf, restart systemd-resolved.",
                "",
                "Internal zone suffix: %s (host.%s)" % (cfg["zone"], cfg["zone"]),
                "Hub NSD: sudo familia dns nsd",
                "Regenerate: familia dns apply   |   familia dns status",
                "",
            ]
        ),
        encoding="utf-8",
    )
    written.append(readme)
    return written


def _pick_system_path(candidates: list[Path]) -> Path | None:
    for p in candidates:
        if p.parent.is_dir():
            return p
    return candidates[0] if candidates else None


def apply_dns(
    graph: dict,
    overlay: dict | None,
    *,
    target: str = "user",
    dry_run: bool = False,
    zone: str | None = None,
    include_loopback: bool = False,
    zone_kw: dict | None = None,
    nsd_zone_path: str | None = None,
) -> int:
    zk = zone_kw or {}
    if target == "user":
        dest = user_dns_dir()
        if dry_run:
            print("dry-run: would write DNS bundle to %s" % dest)
            return 0
        paths = write_dns_bundle(
            dest, graph, overlay, zone=zone, include_loopback=include_loopback, zone_kw=zk
        )
        print("wrote %d files under %s" % (len(paths), dest))
        for p in paths:
            print("  %s" % p)
        return 0

    if target != "system":
        raise SystemExit("emit_dns_zone apply: unknown --target %r (user or system)" % target)

    if os.geteuid() != 0:
        raise SystemExit(
            "emit_dns_zone apply --target system must run as root (sudo familia dns apply --system)"
        )

    bundle = _bundle_bytes(
        graph, overlay, zone=zone, include_loopback=include_loopback, zone_kw=zk
    )
    nsd_default = [
        Path(nsd_zone_path) if nsd_zone_path else None,
        Path("/usr/local/etc/nsd/familia.zone"),
        Path("/var/nsd/zones/familia.zone"),
        Path("/etc/nsd/familia.zone"),
    ]
    nsd_path = next((p for p in nsd_default if p is not None), Path("/usr/local/etc/nsd/familia.zone"))
    if nsd_zone_path:
        nsd_path = Path(nsd_zone_path)

    installs: list[tuple[Path, bytes]] = []
    unbound_dest = _pick_system_path(
        [
            Path("/usr/local/etc/unbound/conf.d/familia.conf"),
            Path("/etc/unbound/conf.d/familia.conf"),
            Path("/usr/local/etc/unbound/unbound.conf.d/familia.conf"),
        ]
    )
    resolved_dest = _pick_system_path([Path("/etc/systemd/resolved.conf.d/familia.conf")])
    hosts_dest = _pick_system_path(
        [Path("/etc/hosts.d/familia"), Path("/usr/local/etc/hosts.familia"), Path("/etc/hosts.familia")]
    )

    if nsd_path:
        installs.append((nsd_path, bundle["familia.zone"]))
    if unbound_dest:
        installs.append((unbound_dest, bundle["unbound-local.conf"]))
    if resolved_dest and Path("/run/systemd/system").is_dir():
        installs.append((resolved_dest, bundle["resolved-familia.conf"]))
    if hosts_dest:
        installs.append((hosts_dest, bundle["hosts.familia"]))

    for path, data in installs:
        action = "would write" if dry_run else "write"
        print("%s %s (%d bytes)" % (action, path, len(data)))
        if dry_run:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        try:
            os.chmod(path, 0o644)
        except OSError:
            pass

    if dry_run:
        return 0
    print("system apply complete; reload NSD/Unbound/resolved on this host if installed")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--graph", default=default_graph(), help="graph.yaml path")
    ap.add_argument("--zone", help="override overlay dns.zone (default: familia)")
    ap.add_argument("--nsd-addr", help="NSD hub IP for templates (default: from overlay/graph)")
    ap.add_argument("--upstream", help="upstream forwarder for templates (default: dns.upstream_dns or 127.0.0.53)")
    ap.add_argument("--include-loopback", action="store_true", help="emit loopback A/AAAA in zone")
    ap.add_argument(
        "--out-dir",
        help="write familia.zone, hosts.familia, unbound-local.conf, resolved-familia.conf",
    )
    sub = ap.add_subparsers(
        dest="cmd",
        metavar="{zone,hosts,unbound,unbound-stub,resolved,nsd-conf,status,apply,all}",
    )
    ap.epilog = "Global flags (--graph, --zone, …) may appear before or after the subcommand."
    sub.add_parser("zone", help="print NSD/BIND zone file")
    sub.add_parser("hosts", help="print /etc/hosts fragment")
    sub.add_parser("unbound", help="print local Unbound config")
    sub.add_parser("unbound-stub", help="print stub-zone fragment for local-unbound conf.d")
    sub.add_parser("resolved", help="print systemd-resolved drop-in")
    sub.add_parser("all", help="print all sections with banners")
    p_nsd = sub.add_parser("nsd-conf", help="print NSD server+zone fragment")
    p_nsd.add_argument("--listen", help="bind address for :53 (default: hub IP from overlay)")
    p_nsd.add_argument("--zonefile", help="path written in zonefile: directive")
    p_status = sub.add_parser("status", help="how to reach fleet DNS from this tree")
    p_status.add_argument("--json", action="store_true")
    p_apply = sub.add_parser("apply", help="install generated DNS files (default: ~/.config/familia/dns)")
    p_apply.add_argument(
        "--target",
        choices=("user", "system"),
        default="user",
        help="user=config dir; system=/etc paths (requires root)",
    )
    p_apply.add_argument("--dry-run", action="store_true", help="print actions only")
    p_apply.add_argument(
        "--nsd-zone-path",
        help="system target: path for familia.zone (default: /usr/local/etc/nsd/familia.zone)",
    )
    p_apply.add_argument(
        "--system",
        action="store_true",
        help="alias for --target system (install under /etc; requires root)",
    )
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    args = ap.parse_args(normalize_cli_argv(raw_argv))
    cmd = args.cmd or "zone"

    overlay = merge_advisory_dns_hosts(ho.load_overlay(graph_path=args.graph))
    graph = ho.load_graph_with_overlay(args.graph, apply_overlay=False)
    ho.merge_connection_overlay(graph, overlay=overlay, graph_path=args.graph)

    zone_kw = dict(
        graph=graph,
        overlay=overlay,
        zone=args.zone,
        nsd_addr=args.nsd_addr,
        upstream=args.upstream,
    )

    def write_outputs():
        if not args.out_dir:
            return
        write_dns_bundle(
            Path(args.out_dir),
            graph,
            overlay,
            zone=args.zone,
            include_loopback=args.include_loopback,
            zone_kw=zone_kw,
        )

    if cmd == "nsd-conf":
        print(
            emit_nsd_conf(
                graph,
                overlay,
                zone=args.zone,
                listen=getattr(args, "listen", None),
                zonefile=getattr(args, "zonefile", None),
                nsd_addr=args.nsd_addr,
            ),
            end="",
        )
        return 0
    if cmd == "status":
        cfg = dns_config(overlay)
        if args.zone:
            cfg["zone"] = normalize_zone(args.zone)
        hub = args.nsd_addr or authoritative_hub_ip(cfg, graph, overlay)
        if getattr(args, "json", False):
            import json

            _, _, frag, zpath = nsd_deploy_paths()
            print(
                json.dumps(
                    {
                        "zone": cfg["zone"],
                        "hub_addr": hub,
                        "zonefile": str(zpath),
                        "nsd_fragment": str(frag),
                        "user_bundle": str(user_dns_dir()),
                    },
                    indent=2,
                )
            )
        else:
            print("\n".join(dns_status_lines(graph, overlay, zone=args.zone, nsd_addr=args.nsd_addr)))
        return 0

    if cmd == "apply":
        target = "system" if getattr(args, "system", False) else args.target
        return apply_dns(
            graph,
            overlay,
            target=target,
            dry_run=args.dry_run,
            zone=args.zone,
            include_loopback=args.include_loopback,
            zone_kw=zone_kw,
            nsd_zone_path=getattr(args, "nsd_zone_path", None),
        )

    if cmd == "zone":
        print(emit_zone_text(graph, overlay, zone=args.zone, include_loopback=args.include_loopback), end="")
        write_outputs()
        return 0
    if cmd == "hosts":
        print(emit_hosts_fragment(graph, overlay, zone=args.zone), end="")
        write_outputs()
        return 0
    if cmd == "unbound":
        print(emit_unbound_local(**zone_kw), end="")
        write_outputs()
        return 0
    if cmd == "unbound-stub":
        print(
            emit_unbound_stub(
                graph, overlay, zone=args.zone, nsd_addr=args.nsd_addr
            ),
            end="",
        )
        return 0
    if cmd == "resolved":
        print(emit_resolved_dropin(**zone_kw), end="")
        write_outputs()
        return 0
    if cmd == "all":
        parts = [
            ("# === zone ===", emit_zone_text(graph, overlay, zone=args.zone, include_loopback=args.include_loopback)),
            ("# === hosts ===", emit_hosts_fragment(graph, overlay, zone=args.zone)),
            ("# === unbound ===", emit_unbound_local(**zone_kw)),
            ("# === resolved ===", emit_resolved_dropin(**zone_kw)),
        ]
        for banner, body in parts:
            print(banner)
            print(body, end="")
            if not body.endswith("\n"):
                print()
        write_outputs()
        return 0
    ap.error("unknown command %r" % cmd)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())