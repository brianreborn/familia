#!/usr/bin/env python3
"""Local host connection overlay for familia (#104).

Tracked graph.yaml should keep RFC1918/link-local/ULA addresses, Termux
u0_a* accounts, and fleet-specific login names out of git. Real addr/user/port
(and mesh bind) live in an untracked overlay merged at load time. A private
literal in a tracked file is a warning (#104), not a load/start/lint failure.

Lookup order (first existing file wins):
  1. $FAMILIA_HOSTS_OVERLAY (explicit path)
  2. XDG/Windows config: hosts.local.yaml
       POSIX:  $XDG_CONFIG_HOME/familia/hosts.local.yaml
               (default ~/.config/familia/hosts.local.yaml; Termux uses $HOME)
       Windows: %LOCALAPPDATA%\\familia\\hosts.local.yaml
  3. Repo-root hosts.local.yaml next to graph.yaml (gitignored)

Connection keys merged under hosts.<name>: addr, user, port, addrs, networks.
Under meshes.<name>: bind (optional; also auto-filled from tracker host addr
when bind is a placeholder after merge).
Under networks.<name>: overlay may add members or ephemeral LAN definitions
(see docs/design/networks-and-reachability.md).

Machine-local hostname pin (scripts/hostname_pin.py) is separate: it selects
which graph host this machine is, not how to reach peers.
"""
from __future__ import annotations

import ipaddress
import os
import re
import sys
from pathlib import Path

CONNECTION_HOST_KEYS = ("addr", "user", "port")
CONNECTION_HOST_MAP_KEYS = ("addrs", "networks")
CONNECTION_MESH_KEYS = ("bind",)
NETWORK_STABILITY = ("permanent", "mobile", "ephemeral")
DN_RDN_KEYS = ("cn", "ou", "o", "l", "st", "c", "dc")
_OUI_RE = re.compile(r"^([0-9a-fA-F]{2})[:-]([0-9a-fA-F]{2})[:-]([0-9a-fA-F]{2})$")
_MAC_RE = re.compile(r"^([0-9a-fA-F]{2})[:-]([0-9a-fA-F]{2})[:-]([0-9a-fA-F]{2})[:-]([0-9a-fA-F]{2})[:-]([0-9a-fA-F]{2})[:-]([0-9a-fA-F]{2})$")

PLACEHOLDERS = frozenset({
    "REPLACE_ME", "replace_me", "TBD", "tbd", "<addr>", "<user>", "<hub-lan-ip>",
    "<phone7-lan-ip>", "<phone8-lan-ip>", "<hub-user>", "<termux-user>",
    "<ssh-port>", "",
})

# IPv4 / IPv6 literals that look like addresses in free text.
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_IPV6_RE = re.compile(r"\b(?:[0-9a-fA-F]{0,4}:){2,7}[0-9a-fA-F]{0,4}\b")
_TERMUX_USER_RE = re.compile(r"\bu0_a\d+\b")


def is_placeholder(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip() in PLACEHOLDERS
    return False


def config_dir(environ=None) -> Path:
    """POSIX XDG config or Windows LOCALAPPDATA familia dir (same family as monitor.json)."""
    env = os.environ if environ is None else environ
    if sys.platform == "win32":
        base = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "familia"
    xdg = (env.get("XDG_CONFIG_HOME") or "").strip()
    root = Path(xdg) if xdg else Path.home() / ".config"
    return root / "familia"


def default_overlay_path(environ=None) -> Path:
    return config_dir(environ) / "hosts.local.yaml"


def _is_readable_file(path: Path) -> bool:
    """True when path is a readable file. Unreadable parents are treated as missing."""
    try:
        return path.is_file() and os.access(path, os.R_OK)
    except OSError:
        return False


def resolve_overlay_path(graph_path=None, environ=None) -> Path | None:
    """Return the overlay file to load, or None when none exists."""
    env = os.environ if environ is None else environ
    explicit = (env.get("FAMILIA_HOSTS_OVERLAY") or "").strip()
    if explicit:
        p = Path(os.path.expanduser(explicit))
        return p if _is_readable_file(p) else None
    cfg = default_overlay_path(env)
    if _is_readable_file(cfg):
        return cfg
    if graph_path:
        root = Path(graph_path).resolve().parent
        repo = root / "hosts.local.yaml"
        if _is_readable_file(repo):
            return repo
    return None


def _load_yaml(path: Path):
    if not _is_readable_file(path):
        return {}
    try:
        import familia_yaml
        data = familia_yaml.load(path) or {}
        return data if isinstance(data, dict) else {}
    except OSError:
        return {}
    except Exception:
        try:
            import yaml
        except ImportError:  # pragma: no cover
            return {}
        try:
            with open(path, encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            return data if isinstance(data, dict) else {}
        except OSError:
            return {}


def load_overlay(graph_path=None, environ=None, path=None) -> dict:
    """Load overlay mapping (may be empty). Keys: hosts, meshes."""
    if path is not None:
        p = Path(path)
        return _load_yaml(p) if _is_readable_file(p) else {}
    p = resolve_overlay_path(graph_path=graph_path, environ=environ)
    return _load_yaml(p) if p else {}


def merge_connection_overlay(graph: dict, overlay: dict | None = None,
                             graph_path=None, environ=None) -> dict:
    """Merge connection fields from overlay into graph in place; return graph.

    Only addr/user/port on hosts and bind on meshes are overwritten from the
    overlay. Other host hardware fields stay tracked. When meshes.*.bind is
    still a placeholder after merge and the tracker host has a real addr, bind
    is filled from that addr so operators need not duplicate it.
    """
    if overlay is None:
        overlay = load_overlay(graph_path=graph_path or graph.get("_path"),
                               environ=environ)
    if not overlay:
        _fill_mesh_bind_from_tracker(graph)
        return graph

    hosts = graph.setdefault("hosts", {})
    for name, oh in (overlay.get("hosts") or {}).items():
        if not isinstance(oh, dict):
            continue
        dest = hosts.setdefault(name, {})
        if not isinstance(dest, dict):
            continue
        for k in CONNECTION_HOST_KEYS:
            if k in oh and oh[k] is not None and not is_placeholder(oh[k]):
                dest[k] = oh[k]
        for k in CONNECTION_HOST_MAP_KEYS:
            if k not in oh or oh[k] is None:
                continue
            if k == "networks":
                if isinstance(oh[k], list):
                    dest[k] = [x for x in oh[k] if x]
                continue
            if k == "addrs" and isinstance(oh[k], dict):
                base = dict(dest.get("addrs") or {})
                for nk, av in oh[k].items():
                    if av is not None and not is_placeholder(av):
                        base[nk] = av
                dest["addrs"] = base

    gn = graph.setdefault("networks", {})
    for nn, on in (overlay.get("networks") or {}).items():
        if not isinstance(on, dict):
            continue
        dest = gn.setdefault(nn, {})
        if not isinstance(dest, dict):
            continue
        if on.get("stability") in NETWORK_STABILITY:
            dest["stability"] = on["stability"]
        if isinstance(on.get("members"), list):
            cur = set(dest.get("members") or [])
            cur.update(x for x in on["members"] if x)
            dest["members"] = sorted(cur)
        if isinstance(on.get("meshes"), list):
            cur = set(dest.get("meshes") or [])
            cur.update(x for x in on["meshes"] if x)
            dest["meshes"] = sorted(cur)

    meshes = graph.setdefault("meshes", {})
    for name, om in (overlay.get("meshes") or {}).items():
        if not isinstance(om, dict):
            continue
        dest = meshes.setdefault(name, {})
        if not isinstance(dest, dict):
            continue
        for k in CONNECTION_MESH_KEYS:
            if k in om and om[k] is not None and not is_placeholder(om[k]):
                dest[k] = om[k]

    _fill_mesh_bind_from_tracker(graph)
    return graph


def _fill_mesh_bind_from_tracker(graph: dict) -> None:
    hosts = graph.get("hosts") or {}
    for _tn, t in (graph.get("meshes") or {}).items():
        if not isinstance(t, dict) or t.get("type") != "bittorrent":
            continue
        if not is_placeholder(t.get("bind")):
            continue
        th = hosts.get(t.get("tracker")) or {}
        addr = th.get("addr")
        if addr and not is_placeholder(addr):
            t["bind"] = addr


def _private_ip_literal(token: str) -> str | None:
    """Return the token if it is a private/link-local/ULA IP, else None."""
    try:
        ip = ipaddress.ip_address(token)
    except ValueError:
        return None
    if ip.is_private or ip.is_link_local or ip.is_loopback:
        # Loopback in tracked fleet graph is also undesirable as a "real dest",
        # but 127.0.0.1 appears in node bind fields intentionally. Only flag
        # RFC1918 / link-local / ULA here; loopback checked separately for
        # hosts.addr / meshes.bind.
        if ip.is_loopback:
            return None
        return token
    return None


def _scan_text_for_private(text: str, path_label: str) -> list[str]:
    errs = []
    for m in _IPV4_RE.finditer(text):
        tok = m.group(0)
        # Skip version-like false positives (e.g. Windows 10.0.19045) by requiring
        # a real private classification.
        bad = _private_ip_literal(tok)
        if bad:
            # Allow CIDR-ish only when clearly a /prefix in pentest fixtures? Still
            # private — reject in tracked graph.yaml body.
            errs.append(f"{path_label}: private/link-local address {bad!r} in tracked config (#104)")
    for m in _IPV6_RE.finditer(text):
        tok = m.group(0)
        # Avoid matching bare times / git shas: require at least two colons handled by regex
        if tok.count(":") < 2:
            continue
        bad = _private_ip_literal(tok)
        if bad:
            errs.append(f"{path_label}: private/link-local address {bad!r} in tracked config (#104)")
    for m in _TERMUX_USER_RE.finditer(text):
        errs.append(f"{path_label}: Termux account {m.group(0)!r} in tracked config (#104)")
    return errs


def _check_host_fields(graph: dict, path_label: str) -> list[str]:
    errs = []
    for name, h in (graph.get("hosts") or {}).items():
        if not isinstance(h, dict):
            continue
        addr = h.get("addr")
        if addr is not None and not is_placeholder(addr):
            if _private_ip_literal(str(addr)) or _IPV4_RE.fullmatch(str(addr).strip()) or ":" in str(addr):
                # Any concrete IP in tracked hosts.addr is rejected (use overlay).
                try:
                    ipaddress.ip_address(str(addr).strip())
                    errs.append(f"{path_label}: hosts.{name}.addr={addr!r} is a concrete address in tracked config (#104)")
                except ValueError:
                    pass  # hostname-like; still discourage fleet DNS — allow non-IP for now
        user = h.get("user")
        if user is not None and not is_placeholder(user):
            if _TERMUX_USER_RE.search(str(user)) or str(user).strip() not in PLACEHOLDERS:
                # Fleet-specific login names belong in the overlay only.
                errs.append(f"{path_label}: hosts.{name}.user={user!r} is a concrete login in tracked config (#104)")
        port = h.get("port")
        # Ports alone are low sensitivity; still prefer overlay. No hard fail on
        # well-known 22/8022 — privacy focus is addr/user. (Acceptance allows omit.)
        _ = port
    for name, t in (graph.get("meshes") or {}).items():
        if not isinstance(t, dict):
            continue
        bind = t.get("bind")
        if bind is not None and not is_placeholder(bind):
            try:
                ipaddress.ip_address(str(bind).strip())
                errs.append(f"{path_label}: meshes.{name}.bind={bind!r} is a concrete address in tracked config (#104)")
            except ValueError:
                pass
    return errs


def _is_untracked_generated_graph(path_label) -> bool:
    """True only for a file under the configured generated-graph directory
    ($FAMILIA_GENERATED_DIR, else <repo>/generated, symlinks resolved) that git does not track.

    A directory merely *named* generated, or a tracked file placed in the generated dir,
    gets no exemption (#788 Keel P4 / Sentinel N7). A relative label is tried against the
    working directory, then the repo root."""
    import subprocess
    here = Path(__file__).resolve().parent
    root = here.parent
    try:
        if str(here) not in sys.path:
            sys.path.insert(0, str(here))
        import config_paths
        gen = Path(config_paths.generated_dir()).resolve()
    except Exception:
        return False
    label = Path(os.path.expanduser(str(path_label).replace("\\", "/")))
    candidates = [label] if label.is_absolute() else [Path.cwd() / label, root / label]
    for cand in candidates:
        try:
            real = cand.resolve()
        except (OSError, RuntimeError):
            continue
        if real != gen and gen not in real.parents:
            continue
        try:
            tracked = subprocess.run(["git", "-C", str(root), "ls-files", "--error-unmatch", "--", str(real)],
                                     capture_output=True, timeout=10).returncode == 0
        except (OSError, subprocess.SubprocessError):
            tracked = False   # no git (tarball install): nothing can be tracked
        return not tracked
    return False


def privacy_lint_graph(graph: dict, path_label: str = "graph.yaml",
                       raw_text: str | None = None) -> list[str]:
    """Warn about private connection literals in a tracked graph (no overlay applied).

    Findings are warnings only: they must not fail load, start, or lint (#104).
    """
    errs = _check_host_fields(graph, path_label)
    # Generated private topologies are intentionally host-local and may carry an
    # explicit 0.0.0.0 listener; tracked fleet graphs still require overlays.
    generated = _is_untracked_generated_graph(path_label)
    if raw_text is not None and not generated:
        # Deduplicate while preserving order
        seen = set(errs)
        for e in _scan_text_for_private(raw_text, path_label):
            if e not in seen:
                errs.append(e)
                seen.add(e)
    return errs


def privacy_lint_path(path, skip_overlay_files=True) -> list[str]:
    """Lint a YAML file on disk for private connection literals."""
    p = Path(path)
    name = p.name
    if skip_overlay_files and name in ("hosts.local.yaml", "graph.local.yaml", "security.local.yaml", "monitor.json"):
        return []
    try:
        raw = p.read_text(encoding="utf-8")
    except OSError as e:
        return [f"{p}: {e}"]
    data = _load_yaml(p)
    return privacy_lint_graph(data if isinstance(data, dict) else {}, path_label=str(p), raw_text=raw)


def normalize_oui(value: str) -> str | None:
    """IEEE OUI as uppercase XX:XX:XX."""
    if not value:
        return None
    m = _OUI_RE.match(str(value).strip())
    if not m:
        return None
    return ":".join(x.upper() for x in m.groups())


def normalize_mac(value: str) -> str | None:
    if not value:
        return None
    m = _MAC_RE.match(str(value).strip())
    if not m:
        return None
    return ":".join(x.upper() for x in m.groups())


def mac_oui(mac: str) -> str | None:
    n = normalize_mac(mac)
    return n[:8] if n else None


def _rdn_escape(val: str) -> str:
    """Minimal RFC 4514 escaping for common DN components."""
    s = str(val)
    if any(c in s for c in (",", "+", '"', "\\", "<", ">", ";", "=", "#")):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def format_dn(rdns: dict) -> str:
    """Build an LDAP DN string (most-specific RDN leftmost).

    rdns keys (lowercase): cn, ou (list, leaf-most first), o, l, st, c, dc (list, leaf-most first).
    """
    if not isinstance(rdns, dict):
        raise ValueError("dn must be a mapping")
    parts = []
    if rdns.get("cn"):
        parts.append("CN=%s" % _rdn_escape(rdns["cn"]))
    for ou in rdns.get("ou") or []:
        if ou:
            parts.append("OU=%s" % _rdn_escape(ou))
    if rdns.get("o"):
        parts.append("O=%s" % _rdn_escape(rdns["o"]))
    if rdns.get("l"):
        parts.append("L=%s" % _rdn_escape(rdns["l"]))
    if rdns.get("st"):
        parts.append("ST=%s" % _rdn_escape(rdns["st"]))
    if rdns.get("c"):
        parts.append("C=%s" % _rdn_escape(rdns["c"]))
    for dc in rdns.get("dc") or []:
        if dc:
            parts.append("DC=%s" % _rdn_escape(dc))
    return ",".join(parts)


def network_defaults(overlay: dict | None = None) -> dict:
    """Shared DN suffix for networks (overlay network_defaults: {dc, o, ou})."""
    ov = overlay or {}
    nd = ov.get("network_defaults") or {}
    if not isinstance(nd, dict):
        return {}
    out = {}
    if nd.get("o"):
        out["o"] = nd["o"]
    if isinstance(nd.get("ou"), list):
        out["ou"] = [x for x in nd["ou"] if x]
    if isinstance(nd.get("dc"), list):
        out["dc"] = [x for x in nd["dc"] if x]
    return out


def network_dn(spec: dict, overlay: dict | None = None) -> str | None:
    """Canonical distinguished name for a network definition."""
    if not isinstance(spec, dict):
        return None
    if isinstance(spec.get("dn"), str) and spec["dn"].strip():
        return spec["dn"].strip()
    if isinstance(spec.get("dn"), dict):
        merged = dict(network_defaults(overlay))
        for k in DN_RDN_KEYS:
            if k in spec["dn"] and spec["dn"][k] is not None:
                merged[k] = spec["dn"][k]
        text = format_dn(merged)
        return text or None
    return None


def network_canonical_id(name: str, spec: dict, overlay: dict | None = None) -> str:
    """Stable id for a network: DN when declared, else the yaml key."""
    dn = network_dn(spec, overlay)
    return dn if dn else name


def host_subject_dn(host: str, network_name: str, spec: dict, overlay: dict | None = None) -> str:
    """PKIX/LDAP subject for a graph host on a network (enterprise TLS, MeshForge labels).

    CN defaults to the graph host name; parent OUs come from the network DN.
    """
    overlay = overlay or {}
    net_rdns: dict = {}
    if isinstance(spec.get("dn"), dict):
        net_rdns = dict(spec["dn"])
    elif isinstance(spec.get("dn"), str):
        return "CN=%s,%s" % (_rdn_escape(host), spec["dn"].strip())
    base = network_defaults(overlay)
    for k in ("o", "dc"):
        if k not in net_rdns and base.get(k):
            net_rdns[k] = base[k]
    if not net_rdns.get("ou") and base.get("ou"):
        net_rdns["ou"] = list(base["ou"])
    ous = list(net_rdns.get("ou") or [])
    if network_name and network_name not in ous and not isinstance(spec.get("dn"), str):
        # Short yaml key becomes an OU unless a full DN string was given.
        ous.insert(0, network_name.replace("_", "-"))
    net_rdns["ou"] = ous
    net_rdns["cn"] = host
    return format_dn(net_rdns)


def host_link_layer_addrs(host: str, graph: dict, overlay: dict | None = None) -> list:
    """MAC addresses for a host from the overlay (used for OUI-based network membership)."""
    overlay = overlay or {}
    gh = (graph.get("hosts") or {}).get(host) or {}
    oh = (overlay.get("hosts") or {}).get(host) or {}
    out = []
    for src in (gh, oh):
        for key in ("macs", "mac"):
            val = src.get(key)
            if isinstance(val, str):
                n = normalize_mac(val)
                if n:
                    out.append(n)
            elif isinstance(val, list):
                for m in val:
                    n = normalize_mac(m)
                    if n:
                        out.append(n)
    return list(dict.fromkeys(out))


def _literal_non_loopback(addr) -> bool:
    if addr is None or is_placeholder(addr):
        return False
    try:
        from loopback import is_loopback
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from loopback import is_loopback
    return not is_loopback(str(addr).strip())


def _network_specs(graph: dict, overlay: dict | None = None) -> dict:
    """yaml key -> {stability, members, meshes, ouis, prefix, dn, canonical_id}."""
    out: dict = {}
    meshes = (graph or {}).get("meshes") or {}
    overlay = overlay or {}

    def ingest(src):
        for name, spec in (src or {}).items():
            if not isinstance(spec, dict):
                continue
            cur = out.setdefault(name, {
                "stability": "permanent", "members": set(), "meshes": set(),
                "ouis": set(), "prefix": None, "dn": None, "canonical_id": name,
            })
            st = spec.get("stability")
            if st in NETWORK_STABILITY:
                cur["stability"] = st
            for m in spec.get("members") or []:
                if m:
                    cur["members"].add(m)
            for m in spec.get("meshes") or []:
                if m:
                    cur["meshes"].add(m)
                    mt = meshes.get(m) or {}
                    for mem in mt.get("members") or []:
                        cur["members"].add(mem)
            for o in spec.get("ouis") or []:
                n = normalize_oui(o)
                if n:
                    cur["ouis"].add(n)
            if spec.get("prefix") and not is_placeholder(spec["prefix"]):
                cur["prefix"] = str(spec["prefix"]).strip()
            dn = network_dn(spec, overlay)
            if dn:
                cur["dn"] = dn
                cur["canonical_id"] = dn

    ingest((graph or {}).get("networks"))
    ingest((overlay or {}).get("networks"))

    # OUI and CIDR inference: attach hosts without an explicit member list entry.
    hosts = (graph or {}).get("hosts") or {}
    for net, spec in out.items():
        net_obj = None
        if spec.get("prefix"):
            try:
                net_obj = ipaddress.ip_network(spec["prefix"], strict=False)
            except ValueError:
                net_obj = None
        for hn in hosts:
            if hn in spec["members"]:
                continue
            if spec["ouis"]:
                macs = host_link_layer_addrs(hn, graph, overlay)
                if not any(mac_oui(m) in spec["ouis"] for m in macs):
                    continue
                spec["members"].add(hn)
                continue
            if net_obj:
                addr = addr_on_network(hn, net, graph, overlay) or addr_on_network(hn, None, graph, overlay)
                if not addr:
                    continue
                try:
                    if ipaddress.ip_address(addr.split("%")[0]) in net_obj:
                        spec["members"].add(hn)
                except ValueError:
                    pass
    return out


def host_networks(host: str, graph: dict, overlay: dict | None = None) -> set:
    """Every LAN network this graph host belongs to (may be several)."""
    overlay = overlay or {}
    nets: set = set()
    gh = (graph.get("hosts") or {}).get(host) or {}
    oh = (overlay.get("hosts") or {}).get(host) or {}
    for lst in (gh.get("networks"), oh.get("networks")):
        if isinstance(lst, list):
            nets.update(x for x in lst if x)
    specs = _network_specs(graph, overlay)
    for net, spec in specs.items():
        if host in spec["members"]:
            nets.add(net)
    # Also match by canonical DN alias listed on the host.
    for lst in (gh.get("networks"), oh.get("networks")):
        if not isinstance(lst, list):
            continue
        for token in lst:
            for net, spec in specs.items():
                if token in (net, spec.get("canonical_id"), spec.get("dn")):
                    nets.add(net)
    lan = (overlay.get("swarm_jobs") or {}).get("lan") or {}
    if host in lan and lan[host]:
        nets.add(lan[host])
    return nets


def network_stability(name: str, graph: dict, overlay: dict | None = None) -> str:
    spec = _network_specs(graph, overlay).get(name) or {}
    st = spec.get("stability") or "permanent"
    return st if st in NETWORK_STABILITY else "permanent"


def addr_on_network(host: str, network: str | None, graph: dict, overlay: dict | None = None) -> str | None:
    """Reachable address for host on a given network (overlay addrs per network, else primary addr)."""
    overlay = overlay or {}
    gh = (graph.get("hosts") or {}).get(host) or {}
    oh = (overlay.get("hosts") or {}).get(host) or {}
    addrs: dict = {}
    if isinstance(gh.get("addrs"), dict):
        addrs.update(gh["addrs"])
    if isinstance(oh.get("addrs"), dict):
        addrs.update(oh["addrs"])
    if network and network in addrs and not is_placeholder(addrs[network]):
        return str(addrs[network]).strip()
    primary = gh.get("addr")
    if oh.get("addr") and not is_placeholder(oh["addr"]):
        primary = oh["addr"]
    if network is None and primary and not is_placeholder(primary):
        return str(primary).strip()
    # Primary addr is the default on the permanent home LAN unless a per-network addr exists.
    if network and network_stability(network, graph, overlay) == "permanent" and primary and not is_placeholder(primary):
        return str(primary).strip()
    return None


def pick_link_network(viewer: str, peer: str, graph: dict, overlay: dict | None = None, *, purpose: str = "peer"):
    """Best shared network for viewer -> peer, or None.

    purpose peer: prefer ephemeral/mobile LANs (phone Wi‑Fi Direct) then smaller groups.
    purpose service: prefer permanent LANs (hubs, IRC, stable router paths).
    """
    overlay = overlay or {}
    shared = host_networks(viewer, graph, overlay) & host_networks(peer, graph, overlay)
    if not shared:
        return None
    specs = _network_specs(graph, overlay)
    rank = {"ephemeral": 0, "mobile": 1, "permanent": 2}

    def order_key(net: str):
        spec = specs.get(net) or {"stability": "permanent", "members": set()}
        stab = rank.get(spec.get("stability") or "permanent", 2)
        nmem = len(spec.get("members") or ())
        if purpose == "service":
            return (-stab, -nmem)
        return (stab, nmem)

    for net in sorted(shared, key=order_key):
        a = addr_on_network(viewer, net, graph, overlay)
        b = addr_on_network(peer, net, graph, overlay)
        if _literal_non_loopback(a) and _literal_non_loopback(b):
            return net
    return None


def reach_addr(peer: str, graph: dict, overlay: dict | None = None, *, viewer: str | None = None, purpose: str = "peer"):
    """Address to dial peer from viewer (or primary addr when viewer is None)."""
    overlay = overlay or {}
    if viewer:
        net = pick_link_network(viewer, peer, graph, overlay, purpose=purpose)
        if net:
            return addr_on_network(peer, net, graph, overlay)
    a = addr_on_network(peer, None, graph, overlay)
    return a if _literal_non_loopback(a) else None


def listen_addr(host: str, graph: dict, overlay: dict | None = None) -> str | None:
    """Non-loopback address this host should bind for LAN-facing services."""
    overlay = overlay or {}
    nets = host_networks(host, graph, overlay)
    permanent = [n for n in nets if network_stability(n, graph, overlay) == "permanent"]
    for net in permanent or sorted(nets):
        a = addr_on_network(host, net, graph, overlay)
        if _literal_non_loopback(a):
            return a
    return reach_addr(host, graph, overlay, purpose="service")


def direct_lan_reachable(a: str, b: str, graph: dict, overlay: dict | None = None) -> bool:
    return pick_link_network(a, b, graph, overlay, purpose="peer") is not None


def load_graph_with_overlay(path, loader=None, environ=None, apply_overlay=True):
    """Load graph YAML from path and merge the connection overlay.

    loader: optional callable(path)->dict; default uses PyYAML via familia_yaml
    when available, else yaml.safe_load.
    """
    if loader is not None:
        g = loader(path) or {}
    else:
        try:
            import familia_yaml
            g = familia_yaml.load(path) or {}
        except Exception:
            g = _load_yaml(Path(path))
    if not isinstance(g, dict):
        g = {}
    g["_path"] = path
    if apply_overlay:
        merge_connection_overlay(g, graph_path=path, environ=environ)
    return g


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="familia hosts connection overlay (#104)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_path = sub.add_parser("path", help="print resolved overlay path (or default if missing)")
    p_path.add_argument("--graph", default="graph.yaml")
    p_lint = sub.add_parser("lint", help="privacy-lint a tracked graph (warnings only, no overlay)")
    p_lint.add_argument("graph", nargs="?", default="graph.yaml")
    p_show = sub.add_parser("show", help="print merged hosts addr/user/port for debugging")
    p_show.add_argument("--graph", default="graph.yaml")
    a = ap.parse_args(argv)
    if a.cmd == "path":
        p = resolve_overlay_path(graph_path=a.graph)
        print(p if p else default_overlay_path())
        return 0 if p else 1
    if a.cmd == "lint":
        warns = privacy_lint_path(a.graph)
        for e in warns:
            print(f"privacy: WARNING: {e}", file=sys.stderr)
        return 0
    if a.cmd == "show":
        g = load_graph_with_overlay(a.graph)
        for name, h in sorted((g.get("hosts") or {}).items()):
            if not isinstance(h, dict):
                continue
            bits = {k: h.get(k) for k in CONNECTION_HOST_KEYS if k in h}
            if bits:
                print(f"{name}: {bits}")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
