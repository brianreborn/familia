#!/usr/bin/env python3
"""Start the active graph topology assigned to this host, without remote operations.

Before local model servers (and the llama UI / green-roomz gateway) come up, syncs any
Harness² / Terminal-RSI accepted harness versions whose self_improve mode is on
(scripts/self_improve_attach.py; docs/harness2.md). Sync failure warns and continues.
"""
import argparse
import errno
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
CACHE = ROOT / ".cache"
sys.path.insert(0, str(SCRIPTS))
import validate_graph as graph_validator  # noqa: E402
import graph_types  # noqa: E402


class StartupError(RuntimeError):
    pass


def _restore_server_tools(graph):
    """#630: put fleet server_tools back onto a generated graph that dropped the key."""
    import tools_persist
    tools_persist.restore_server_tools(graph)


def _fleet_banner(host):
    """One line when this host brings its graph topology up (joins the mesh). Best effort."""
    try:
        import fleet_greeting
        p = fleet_greeting.path()
        if fleet_greeting.load(p) is None:
            return False
        try:
            shown = os.path.relpath(p, ROOT)
        except ValueError:
            shown = p
        if shown.startswith(".."):
            shown = p
        print(f"familia-graph: welcome to the familia, {host}. Fleet greeting: {shown} "
              "(opens every agent's system prompt)", file=sys.stderr)
        return True
    except Exception:
        return False


def _os_host_matches(graph, hostname):
    """Unique graph host id for this OS hostname, or None if ambiguous/unknown."""
    if not hostname:
        return None
    short = hostname.strip().split(".", 1)[0]
    hosts = graph.get("hosts", {}) or {}
    if short in hosts:
        return short
    matches = [
        name for name, h in hosts.items()
        if isinstance(h, dict) and short in (h.get("local_names") or [])
    ]
    if len(matches) == 1:
        return matches[0]
    return None


def _pin_claims_hostname(graph, pin, hostname):
    """True if hosts.<pin> is this machine (key or local_names)."""
    if not pin or not hostname:
        return False
    short = hostname.strip().split(".", 1)[0]
    hosts = graph.get("hosts", {}) or {}
    h = hosts.get(pin)
    if not isinstance(h, dict):
        return False
    if pin == short:
        return True
    return short in (h.get("local_names") or [])


def select_graph_type(requested=None, environ=None, binding=None):
    """Graph type from --graph-type, FAMILIA_GRAPH_TYPE, or the untracked local.binding.yaml; else None.
    The OS hostname never selects a graph."""
    env = os.environ if environ is None else environ
    t = requested or env.get("FAMILIA_GRAPH_TYPE")
    if not t:
        bf = Path(binding) if binding else ROOT / "local.binding.yaml"
        if bf.is_file():
            try:
                import yaml
                t = (yaml.safe_load(bf.read_text(encoding="utf-8")) or {}).get("graph_type")
            except Exception:
                t = None
    t = (str(t).strip() if t else "")
    if t and not t.replace("-", "").replace("_", "").isalnum():
        raise StartupError(f"invalid graph type {t!r}")
    return t or None


def select_host(graph, requested=None, environ=None, hostname=None):
    env = os.environ if environ is None else environ
    os_name = hostname if hostname is not None else socket.gethostname()
    try:
        from hostname_pin import resolve_candidate, read_pin
        candidate = resolve_candidate(requested=requested, environ=env, hostname=os_name)
        pinned = None if (requested or env.get("FAMILIA_HOST")) else read_pin(env)
    except ImportError:
        raw = requested or env.get("FAMILIA_HOST") or os_name
        candidate = raw.strip().split(".", 1)[0]
        pinned = None
    hosts = graph.get("hosts", {}) or {}
    # Stale pin must not steal identity: if OS hostname uniquely maps to another
    # declared host, prefer that over a pin that does not claim this machine.
    os_id = _os_host_matches(graph, os_name)
    if (
        pinned
        and os_id
        and pinned != os_id
        and not _pin_claims_hostname(graph, pinned, os_name)
        and not requested
        and not env.get("FAMILIA_HOST")
    ):
        print(
            f"familia-graph: ignoring hostname pin {pinned!r} "
            f"(OS hostname {os_name!r} is graph host {os_id!r})",
            file=sys.stderr,
        )
        candidate = os_id
    if candidate in hosts:
        return candidate
    # OS hostname may differ from the graph key (e.g. grok-bot-vm-* -> box)
    matches = [
        name for name, h in hosts.items()
        if isinstance(h, dict) and candidate in (h.get("local_names") or [])
    ]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise StartupError(
            f"OS hostname {candidate!r} matches multiple graph hosts via local_names "
            f"({', '.join(sorted(matches))}); set --host or FAMILIA_HOST to one of them"
        )
    known = ", ".join(sorted(hosts))
    raise StartupError(
        f"local host {candidate!r} is not declared in graph.yaml; "
        f"use --host NAME or FAMILIA_HOST=NAME or "
        f"`python3 scripts/hostname_pin.py set NAME` (declared: {known}). "
        f"Or add this OS hostname under hosts.<name>.local_names after measuring. "
        f"Next step: measure this machine into the graph with "
        f"`python3 scripts/host_measure.py --name NAME --kind desktop|laptop|phone|tablet|notebook|1U|2U|3U|console|appliance|drone|watch` "
        f"(or run install/linux/install.sh, which measures for you). "
        f"Top-level curl|install.sh alone does not measure the host."
    )


def _alias_member(graph, host, alias_name, alias, node_name):
    """One alias member as {node, kind, url, remote}, or None when it cannot be routed from here
    (not active, or on another host without `remote: true` / a usable addr / a non-loopback bind)."""
    node = graph["nodes"][node_name]
    if node.get("status") != "active":
        return None
    # guardian/pentest/defender stay off the gateway even when a security level
    # marks them active. Operator start is with-fleet.sh, not familia start.
    if not node.get("embeddings") and graph_validator.is_fail_closed(graph, node_name):
        return None
    local = node.get("host") == host
    if not local:
        if alias.get("remote") is not True:
            return None
        addr = ((graph.get("hosts") or {}).get(node.get("host")) or {}).get("addr")
        if not addr or addr == "REPLACE_ME" or node.get("bind") in ("127.0.0.1", "localhost", "::1"):
            return None
    else:
        if node.get("runtime") not in graph["runtimes"]:
            raise StartupError(f"alias {alias_name} references an unknown runtime")
        runtime = graph["runtimes"][node["runtime"]]
        if runtime.get("kind") != "llama-server":
            raise StartupError(
                f"alias {alias_name} targets node {node_name} with unsupported "
                f"runtime kind {runtime.get('kind')!r}"
            )
        # A local node may intentionally listen on all interfaces.  The graph
        # proxy still dials its loopback view, so 0.0.0.0/:: is safe here and
        # does not make the proxy depend on a non-routable wildcard address.
        if node.get("bind") not in ("127.0.0.1", "localhost", "::1", "0.0.0.0", "::"):
            raise StartupError(
                f"alias {alias_name} targets node {node_name} bound to "
                f"{node.get('bind')!r}; graph-proxy needs a local or wildcard bind"
            )
    model = graph["models"][node["model"]]
    if node.get("embeddings"):
        if model.get("role") != "embed":
            raise StartupError(f"alias {alias_name} marks a non-embedding model as embeddings")
        kind = "embedding"
    else:
        role = graph_validator.node_type(graph, node_name)  # node.role > model.role
        if role not in graph_validator.PROXY_ROUTABLE_ROLES:
            raise StartupError(
                f"alias {alias_name} targets node role {role!r}; graph-proxy routes "
                f"{', '.join(graph_validator.PROXY_ROUTABLE_ROLES)} as chat, plus embeddings"
            )
        kind = "chat"
    url = f"http://127.0.0.1:{node['port']}" if local else f"http://{addr}:{node['port']}"
    tools = False
    try:
        tools = bool(graph_validator.tool_policy(graph, node_name))
    except Exception:
        pass
    return {"node": node_name, "kind": kind, "url": url, "remote": not local, "tools": tools}


def _cascade_routes(graph, gateway_name, aliases, alias_members):
    """councils.<c> mode cascade -> a graph_router chain over each agent's `main` alias, in list order
    (agent 1's reply is agent 2's input). Only councils whose agents all route on this gateway."""
    out = {}
    for cname, c in sorted((graph.get("councils") or {}).items()):
        if c.get("mode") != "cascade":
            continue  # quorum: not run yet (docs/graph-recipes.md)
        steps, gws = [], set()
        for agent in c.get("agents") or []:
            main = ((graph["agents"].get(agent) or {}).get("aliases") or {}).get("main")
            alias_gw = (graph["aliases"].get(main) or {}).get("gateway")
            gws.add(alias_gw)
            if alias_gw == gateway_name and main in alias_members:
                steps.append(alias_members[main][0])
        if gateway_name not in gws:
            continue  # this council belongs to another gateway
        if len(steps) != len(c.get("agents") or []) or len(gws) > 1:
            raise StartupError(f"council {cname}: every agent's main alias must be routable on gateway "
                               f"{gateway_name} from this host")
        if cname in aliases:
            raise StartupError(f"council {cname}: name clashes with an alias")
        if any(m["kind"] != "chat" for m in steps):
            raise StartupError(f"council {cname}: cascade steps must be chat nodes")
        out[cname] = {"kind": "chat", "chain": steps}
    return out


def needs_router(aliases, gateway=None):
    """True unless `gateways.<g>.router: false` and every alias is one local node (then green-roomz
    graph-proxy). graph_router bounds a down node to a 3 s connect instead of graph-proxy's 180 s retry."""
    if any("members" in a or "chain" in a for a in aliases.values()):
        return True  # lists/remote members only graph_router can serve
    return (gateway or {}).get("router", True) is not False  # default: graph_router; router: false = graph-proxy


def router_routes(aliases, omitted_aliases=None):
    """graph_router config (version 1) for a gateway's aliases.

    omitted_aliases: (alias, node, host) triples from local_topology. They are
    listed on GET /v1/models as unavailable (planned, remote-without-consent)
    and stay refused (409) if selected; they are not started.
    """
    nodes, routes = {}, {}
    def key(m):  # router: route and node names are disjoint
        return m["node"] + "-node" if m["node"] in aliases else m["node"]
    def node_route(m):
        route = {"url": m["url"], "kind": m["kind"], "remote": m["remote"], "tools": m.get("tools", False)}
        if not m["remote"]:
            # Every graph node requires a key, regardless of its tool registry.
            # Keep transport auth separate from the advertised tools capability.
            import familia_auth
            route["key_file"] = familia_auth.instance_key_file(port=urllib.parse.urlsplit(m["url"]).port)
        return route
    for alias, a in sorted(aliases.items()):
        if "chain" in a:
            for m in a["chain"]:
                nodes[key(m)] = node_route(m)
            routes[alias] = {"chain": [key(m) for m in a["chain"]]}
            continue
        ms = a.get("members") or [{"node": alias + "--node", "url": a["url"], "kind": a["kind"], "remote": False, "tools": a.get("tools", False)}]
        names = []
        for m in ms:
            nodes[key(m)] = node_route(m)
            names.append(key(m))
        routes[alias] = names[0] if len(names) == 1 else names
    refused = {}
    for alias, node_name, remote_host in omitted_aliases or ():
        if alias in routes or alias in refused:
            continue
        refused[alias] = (
            f"route {alias} -> {node_name} omitted ({remote_host}); "
            "not started"
        )
    out = {"version": 1, "nodes": nodes, "routes": routes}
    if refused:
        out["refused_routes"] = refused
    return out


def local_topology(graph, host):
    import node_state  # DUP-03 owner
    # Fail-closed seats are operator-start only (with-fleet.sh --operator-start).
    # familia start never launches them, including when a security level marks them active.
    nodes = [n for n in node_state.local_active(graph, host) if not graph_validator.is_fail_closed(graph, n)]
    remote_nodes = node_state.remote_active(graph, host)
    gateways = []
    omitted_aliases = []
    remote_gateways = sorted(
        (name, gateway.get("host"))
        for name, gateway in graph.get("gateways", {}).items()
        if gateway.get("host") != host
    )
    for gateway_name, gateway in sorted(graph.get("gateways", {}).items()):
        if gateway.get("host") != host:
            continue
        if gateway.get("kind") != "green-roomz":
            raise StartupError(f"gateway {gateway_name} has unsupported kind {gateway.get('kind')!r}")
        aliases = {}
        alias_members = {}
        for alias_name, alias in sorted(graph.get("aliases", {}).items()):
            if alias.get("gateway") != gateway_name:
                continue
            members = []
            for node_name in graph_types.alias_nodes(alias):
                try:
                    m = _alias_member(graph, host, alias_name, alias, node_name)
                except StartupError as err:
                    # Decision-role nodes are direct-only: active and started locally, but reached
                    # on their own port, never a gateway route (safe-build -> vulkan-igpu-decision
                    # in graph.yaml, decision -> decision in the private type-named topology).
                    # List the alias as omitted. Any other unroutable alias still refuses.
                    if (graph_validator.node_type(graph, node_name) != "decision"
                            or "targets node role 'decision'" not in str(err)):
                        raise
                    m = None
                if m is None:
                    node = graph["nodes"][node_name]
                    omitted_aliases.append((alias_name, node_name, node.get("host")))
                else:
                    members.append(m)
            if not members:
                continue
            alias_members[alias_name] = members
            kinds = {m["kind"] for m in members}
            if len(kinds) > 1:
                raise StartupError(f"alias {alias_name} mixes chat and embedding nodes")
            if len(members) == 1 and not members[0]["remote"]:
                aliases[alias_name] = {"kind": members[0]["kind"], "url": members[0]["url"]}
                if members[0].get("tools"):
                    aliases[alias_name]["tools"] = True  # graph_router must send the node's per-port key
            else:
                # fallback list and/or remote member: served by scripts/graph_router.py, not graph-proxy
                aliases[alias_name] = {"kind": kinds.pop(), "members": members}
        aliases.update(_cascade_routes(graph, gateway_name, aliases, alias_members))
        if aliases:
            gateways.append((gateway_name, gateway, aliases))
    return nodes, remote_nodes, gateways, omitted_aliases, remote_gateways


def port_available(host, port):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def check_phone_memory_headroom(graph, host, nodes, totals, mode):
    """Apply the optional live-memory margin before starting phone nodes."""
    import phone_ctx
    if phone_ctx.memory_marginal_ok() and mode == "on":
        mode = "warn"
    host_info = graph["hosts"][host]
    if mode == "off" or not nodes or not (
        host_info.get("kind") == "phone" or str(host_info.get("os", "")).lower().startswith("android")
    ):
        return
    problem = None
    try:
        with open("/proc/meminfo", encoding="ascii") as meminfo:
            available = next(int(line.split()[1]) // 1024 for line in meminfo
                             if line.startswith("MemAvailable:"))
    except (OSError, StopIteration, ValueError, IndexError):
        problem = "cannot determine available phone memory"
    else:
        estimate = totals.get(host)
        if estimate is None:
            problem = f"cannot estimate memory for {host}"
        elif available < estimate + 2048:
            problem = (f"phone memory headroom: {available} MiB available, estimated {estimate:.0f} MiB "
                       "plus 2048 MiB reserve")
    if problem:
        problem += "; close apps or use --memory-usage-safety warn/off to allow OS reclaim"
        if mode == "on":
            raise StartupError(problem)
        print(f"familia-graph: WARNING: {problem}", file=sys.stderr)


def validate_local_nodes(graph, host, nodes, *, check_files, memory_usage_safety="warn"):
    if check_files:
        errors, totals = graph_validator.validate(graph, check_files=True, host=host)
        if errors:
            raise StartupError("graph preflight failed:\n  " + "\n  ".join(errors))
        check_phone_memory_headroom(graph, host, nodes, totals, memory_usage_safety)
    plans = []
    for name in nodes:
        node = graph["nodes"][name]
        runtime = graph["runtimes"][node["runtime"]]
        if runtime.get("kind") != "llama-server":
            raise StartupError(
                f"active local node {name} uses unsupported runtime kind "
                f"{runtime.get('kind')!r}; no nodes were started"
            )
        try:
            argv = graph_validator.server_args(graph, name)
        except SystemExit as error:
            raise StartupError(str(error)) from error
        fp_capture = None
        if check_files:
            if "/" not in argv[0]:
                # Termux: familia's Vulkan wrapper lives in ~/.local/bin ahead of $PREFIX.
                local_llama = Path.home() / ".local" / "bin" / argv[0]
                found = shutil.which(argv[0])
                if local_llama.is_file() and os.access(local_llama, os.X_OK):
                    binary = local_llama
                elif found:
                    binary = Path(found)  # runtime without bin: llama-server on PATH
                else:
                    binary = Path(argv[0])
            else:
                binary = Path(argv[0]).expanduser()
            if not binary.is_absolute():
                binary = ROOT / binary
            if not binary.is_file() or not os.access(binary, os.X_OK):
                raise StartupError(f"runtime for node {name} is missing or not executable: {binary}")
            # Race: first refuse after policy gate; fingerprint capture for late TOCTOU before Popen.
            import miryam_perf_seatbelts as mps
            skew_notes = []
            if not mps.check_soname_skew(str(binary), note_sink=skew_notes):
                raise StartupError(
                    f"runtime for node {name} failed check_soname_skew: {binary}"
                    + (f" ({'; '.join(skew_notes)})" if skew_notes else "")
                )
            fp_capture = mps.capture_spawn_fingerprint(str(binary), note_sink=skew_notes)
            for note in skew_notes:
                print(f"familia-graph: {note}", file=sys.stderr)
            model_arg = next((argv[i + 1] for i, value in enumerate(argv[:-1]) if value == "-m"), None)
            model_path = Path(model_arg).expanduser() if model_arg else None
            if model_path and not model_path.is_absolute():
                model_path = ROOT / model_path
            if model_path and not model_path.is_file():
                import storage as _storage
                _dangling = _storage.dangling_link_error(str(model_path))
                if _dangling:
                    raise StartupError(f"model for node {name}: {_dangling}")
                raise StartupError(
                    f"model for node {name} is missing: {model_arg}. "
                    f"Next step: place the GGUF at that path, or fetch with "
                    f"`python3 scripts/add_model.py --fetch ORG/NAME --file FILE.gguf --accept-licenses` "
                    f"then symlink/copy into the graph model path."
                )
            if os.environ.get("FAMILIA_GUARD", "1") != "0":
                guard = SCRIPTS / "bench_guard.py"
                checked = subprocess.run(
                    [sys.executable, str(guard), "check", "--", *argv[1:]],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                )
                if checked.returncode:
                    details = (checked.stdout + checked.stderr).strip()
                    raise StartupError(f"launch guard refused node {name}:\n{details}")
        plans.append((name, argv, fp_capture))
    return plans


def model_fetch_env(env):
    """Prefix a curl wrapper that forces HTTP/1.1 and bounded resilient retries."""
    base = dict(env)
    if os.name == "nt":
        return base, None
    real_curl = shutil.which("curl", path=base.get("PATH") or os.environ.get("PATH"))
    if not real_curl:
        return base, None
    wrapper_dir = tempfile.TemporaryDirectory(prefix="familia-curl-http1-")
    wrapper = Path(wrapper_dir.name) / "curl"
    wrapper.write_text(
        "#!/bin/sh\n"
        "exec " + shlex.quote(real_curl)
        + " --http1.1 --retry 5 --retry-all-errors --retry-delay 2"
        " --connect-timeout 20 --retry-max-time 3600 \"$@\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o700)
    base["PATH"] = str(wrapper_dir.name) + os.pathsep + (base.get("PATH") or os.environ.get("PATH", ""))
    base["FAMILIA_CURL_HTTP"] = "1.1"
    return base, wrapper_dir


def ensure_local_models(root, graph, nodes, env):
    """Fetch only explicitly opted-in model picks whose graph files are missing."""
    missing_by_pick = {}
    models_by_pick = {}
    for node_name in nodes:
        model = graph["models"][graph["nodes"][node_name]["model"]]
        pick = model.get("fetch_pick")
        if not pick:
            continue
        models_by_pick.setdefault(pick, []).append(model)
        paths = [model["gguf"]]
        if model.get("mmproj"):
            paths.append(model["mmproj"])
        if model.get("ple"):
            paths.append(model["ple"])
        paths += [l["path"] for l in model.get("loras") or []]
        if any(
            not (Path(path).expanduser() if Path(path).expanduser().is_absolute()
                 else root / Path(path).expanduser()).is_file()
            for path in paths
        ):
            missing_by_pick[pick] = True
    wanted = set(nodes)
    for sp in (graph.get("speculative") or {}).values():
        if not isinstance(sp, dict) or sp.get("target") not in wanted or sp.get("status") == "planned":
            continue
        draft = (graph.get("models") or {}).get(sp.get("draft"))
        if not isinstance(draft, dict) or not draft.get("fetch_pick"):
            continue
        pick = draft["fetch_pick"]
        models_by_pick.setdefault(pick, []).append(draft)
        path = Path(draft["gguf"]).expanduser()
        if not (path if path.is_absolute() else root / path).is_file():
            missing_by_pick[pick] = True

    for pick in sorted(missing_by_pick):
        fetcher = root / "code-bootstraps-llama.cpp" / "scripts" / "fetch-models.sh"
        if not fetcher.is_file():
            raise StartupError(f"model {pick!r} is missing and pinned fetch-models.sh is unavailable")
        fetch_env, curl_wrapper_dir = model_fetch_env(env)
        try:
            result = subprocess.run(["sh", str(fetcher), "--pick", pick], cwd=root, env=fetch_env)
        finally:
            if curl_wrapper_dir is not None:
                curl_wrapper_dir.cleanup()
        if result.returncode:
            raise StartupError(f"fetch-models.sh --pick {pick} failed with status {result.returncode}")
        for model in models_by_pick[pick]:
            paths = [model["gguf"]]
            if model.get("mmproj"):
                paths.append(model["mmproj"])
            if model.get("ple"):
                paths.append(model["ple"])
            paths += [l["path"] for l in model.get("loras") or []]
            for path in paths:
                expanded = Path(path).expanduser()
                if not (expanded if expanded.is_absolute() else root / expanded).is_file():
                    raise StartupError(
                        f"fetch-models.sh --pick {pick} succeeded but did not install {path}"
                    )


def graph_proxy_manifest(host, gateway, aliases):
    return {
        "schema_version": 1,
        "graph_host": host,
        "gateway": {"host": "127.0.0.1", "port": gateway["port"]},
        "aliases": {n: {k: v for k, v in a.items() if k != "tools"} for n, a in aliases.items()},
    }


def _report_remote_topology(remote_nodes, remote_gateways, omitted_aliases):
    for name, remote_host in remote_nodes:
        print(f"familia-graph: remote node {name} on {remote_host}; not starting or connecting without consent")
    for gateway_name, remote_host in remote_gateways:
        print(f"familia-graph: remote gateway {gateway_name} on {remote_host}; not starting or connecting")
    for alias, node_name, remote_host in omitted_aliases:
        print(f"familia-graph: route {alias} -> {node_name} omitted ({remote_host}); no remote connection")


def occupied_ports(graph, nodes, gateways):
    """Messages for each local node or gateway port another process already holds."""
    busy = []
    for name in nodes:
        node = graph["nodes"][name]
        bind = node.get("bind") or "127.0.0.1"
        if node.get("port") and not port_available(bind, node["port"]):
            busy.append(f"node {name} port {node['port']} is already occupied")
    for gateway_name, gateway, g_aliases in gateways:
        if gateway.get("port") and not port_available(gateway_bind(gateway, g_aliases), gateway["port"]):
            busy.append(f"gateway {gateway_name} port {gateway['port']} is already occupied")
    return busy


def _check_port_available(host, port, label):
    if not port_available(host, port):
        raise StartupError(f"{label} port {port} is already occupied; nothing was started")


def gateway_bind(gateway, aliases=None):
    """The interface the gateway process actually listens on.

    graph_router honors gateways.<g>.bind (default loopback). The green-roomz graph-proxy
    (router: false, single local nodes only) has no bind option and always listens on
    127.0.0.1, so a configured bind must not be reported or probed for it."""
    if not needs_router(aliases or {}, gateway):
        return "127.0.0.1"
    return gateway.get("bind") or "127.0.0.1"


def gateway_probe_host(gateway, aliases=None):
    """Use loopback for wildcard binds and the configured address otherwise."""
    host = gateway_bind(gateway, aliases)
    return "127.0.0.1" if host in ("0.0.0.0", "::") else host


def gateway_probe_url(gateway, aliases=None):
    host = gateway_probe_host(gateway, aliases)
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{gateway['port']}/health"


def node_launch_env(base, node_id, node_home, writable):
    """Marker and scrubbed admin key for every process familia start launches."""
    import security_tier
    return security_tier.node_launch_env(base, node_id, node_home, writable)


def _run_gate_and_sync(root, yes, graph_path=None):
    env = dict(os.environ)
    graph_file = str(graph_path or root / "graph.yaml")
    env["FAMILIA_GRAPH"] = graph_file  # serve.sh and the gate read the same graph as start_graph
    if yes:
        env["FAMILIA_ACCEPT_LICENSES"] = "yes"
    gate = subprocess.run(
        [sys.executable, str(root / "scripts" / "licenses.py"), "gate", "--graph", graph_file],
        cwd=root,
        env=env,
    )
    if gate.returncode:
        raise StartupError("license review was not accepted; no graph services were started")
    sync = subprocess.run(
        [sys.executable, str(root / "scripts" / "sync_pins.py"), "--auto"],
        cwd=root,
        env=env,
    )
    if sync.returncode:
        raise StartupError(f"pinned projects could not be synchronized (exit {sync.returncode}); nothing started")
    gate = subprocess.run(
        [sys.executable, str(root / "scripts" / "licenses.py"), "gate", "--graph", graph_file],
        cwd=root,
        env=env,
    )
    if gate.returncode:
        raise StartupError("license review was not accepted after synchronization; no graph services were started")
    env["FAMILIA_ACCEPT_LICENSES"] = "yes"
    env["FAMILIA_SYNC_DONE"] = str(root)
    return env


def router_upstream_timeout(graph):
    """options.router.upstream_timeout_s from the graph, or None (router default)."""
    opts = (graph or {}).get("options") or {}
    r = opts.get("router") if isinstance(opts, dict) else None
    if isinstance(r, dict) and r.get("upstream_timeout_s") is not None:
        return r["upstream_timeout_s"]
    return None


def residency_plan(graph, host, graph_path=None):
    """Swap group for the small LFM3 install on one host.

    On-demand nodes stay installed and routable, but familia start does not launch them.
    The router swaps the selected member in and stops the other members of the group.
    """
    members = {}
    for name, node in (graph.get("nodes") or {}).items():
        if not isinstance(node, dict) or node.get("host") != host or node.get("status") != "active":
            continue
        if node.get("residency") not in ("resident", "on-demand"):
            continue
        role = node.get("role") or name
        if role not in ("coder", "chat", "general", "vision", "omni"):
            continue
        members[name] = {
            "role": "chat" if role == "general" else role,
            "port": node.get("port"),
            "residency": node.get("residency"),
        }
    if not any(m["residency"] == "on-demand" for m in members.values()):
        return None
    state = str(CACHE / f"residency-{host}.json")
    return {
        "graph": str(graph_path or (ROOT / "graph.yaml")),
        "host": host,
        "state": state,
        "members": members,
    }


def gateway_command(host, gateway_name, gateway, aliases, green_roomz, omitted_aliases=None,
                    upstream_timeout_s=None, residency=None):
    """argv for one local gateway: green-roomz graph-proxy for plain one-node aliases, else
    scripts/graph_router.py (fallback lists, remote members) on the same port."""
    if needs_router(aliases, gateway):
        CACHE.mkdir(parents=True, exist_ok=True)
        path = CACHE / f"graph-router-{host}-{gateway_name}.json"
        tmp = path.with_suffix(".json.tmp")
        routes_doc = router_routes(aliases, omitted_aliases)
        if residency:
            routes_doc["residency"] = residency
            routes_doc["auto_route"] = True
        if upstream_timeout_s is not None:
            routes_doc["upstream_timeout_s"] = upstream_timeout_s
        tmp.write_text(json.dumps(routes_doc, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        cmd = [sys.executable, str(SCRIPTS / "graph_router.py"), str(path), "--port", str(gateway["port"])]
        if gateway.get("bind"):
            cmd += ["--host", gateway["bind"]]
        return cmd
    manifest_path = _write_proxy_manifest(host, gateway_name, gateway, aliases)
    return ["node", str(green_roomz), "graph-proxy", "--manifest", str(manifest_path)]


def _write_proxy_manifest(host, gateway_name, gateway, aliases):
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"graph-proxy-{host}-{gateway_name}.json"
    temp = path.with_suffix(".json.tmp")
    temp.write_text(
        json.dumps(graph_proxy_manifest(host, gateway, aliases), indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temp, path)
    return path


def _wait_ready(child, url, label, timeout):
    # timeout <= 0: wait until healthy or the child exits (no wall-clock fail).
    # Large GGUF mmap loads under heavy nightly I/O can exceed any fixed budget.
    deadline = None if timeout <= 0 else (time.monotonic() + timeout)
    last_note = 0.0
    started = time.monotonic()
    while deadline is None or time.monotonic() < deadline:
        if child.poll() is not None:
            raise StartupError(f"{label} exited during startup with status {child.returncode}")
        try:
            with urllib.request.urlopen(url, timeout=1) as response:
                if 200 <= response.status < 300:
                    return
        except (OSError, urllib.error.URLError):
            pass
        now = time.monotonic()
        if now - last_note >= 60:
            print(
                f"familia-graph: still waiting for {label} ({now - started:.0f}s; "
                f"FAMILIA_START_TIMEOUT={'unlimited' if deadline is None else f'{timeout:g}s'})",
                file=sys.stderr,
            )
            last_note = now
        time.sleep(0.5)
    raise StartupError(f"{label} did not become ready within {timeout:g} seconds")


def _signal_group(child, sig):
    """serve.sh runs llama-server as a child (not exec) so it can retry on the CPU; signal the
    whole process group, or SIGTERM to the shell leaves llama-server holding the port."""
    try:
        if os.getpgid(child.pid) == child.pid:
            os.killpg(child.pid, sig); return
    except (ProcessLookupError, PermissionError):
        pass
    child.send_signal(sig)


def _stop_residency(residency):
    """Stop swap-group servers the router started after familia start."""
    if not residency:
        return
    try:
        state = json.loads(Path(residency["state"]).read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError):
        return
    for pid in state.get("pids") or []:
        try:
            os.killpg(int(pid), signal.SIGTERM)
        except (OSError, ValueError, ProcessLookupError):
            pass
    try:
        Path(residency["state"]).unlink()
    except OSError:
        pass


def _stop_children(children):
    for child, _ in reversed(children):
        if child.poll() is None:
            _signal_group(child, signal.SIGTERM)
    deadline = time.monotonic() + 10
    for child, label in reversed(children):
        if child.poll() is None:
            try:
                child.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                print(f"familia-graph: {label} did not stop after SIGTERM; sending SIGKILL", file=sys.stderr)
                _signal_group(child, signal.SIGKILL)
                child.wait()
        # The group may outlive its leader (serve.sh exits on SIGTERM; runtime keeps
        # the port). Probe once after reap and SIGKILL remaining members; never poll
        # (a reaped pgid can be reused). Only a group whose pgid equals the child pid
        # (start_new_session leader); never our own pgid. ESRCH/EPERM means done.
        if os.name == "posix":
            pgid = child.pid
            try:
                if pgid == os.getpgrp():
                    continue
            except OSError:
                continue
            try:
                os.killpg(pgid, 0)
            except (ProcessLookupError, PermissionError):
                continue
            except OSError as exc:
                if exc.errno in (errno.ESRCH, errno.EPERM):
                    continue
                raise
            try:
                os.killpg(pgid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            except OSError as exc:
                if exc.errno in (errno.ESRCH, errno.EPERM):
                    pass
                else:
                    raise


def _apply_security_level(graph, level):
    """Merge the security level overlay (status only; docs/security-levels.md). graph.yaml is not written."""
    import security_levels
    try:
        plan = security_levels.apply(graph, level=level, quiet=False)
    except security_levels.SecurityLevelError as exc:
        raise StartupError("security level: %s" % exc) from exc
    if plan["source"]:
        on = [key for key, entry in plan["entries"].items() if entry["status"] == "active"]
        print("familia-graph: security level %s (from %s); security entries on: %s" % (
            plan["level"], plan["source"], ", ".join(on) or "none"), file=sys.stderr)
    return plan


def run(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, default=ROOT / "graph.yaml")
    parser.add_argument("--host", help="declared graph host; defaults to an exact local hostname match")
    parser.add_argument("--dry-run", action="store_true", help="validate and show the local plan without starting services")
    parser.add_argument("--yes", action="store_true", help="accept the graph's reviewed licenses")
    parser.add_argument("--check-ports", action="store_true",
                        help="preflight only: exit 4 if a local node or gateway port is already held; start nothing")
    parser.add_argument("--memory-usage-safety", choices=("off", "warn", "on"), default="warn",
                        help="phone live-memory headroom: off, warn (default), or on (block)")
    parser.add_argument(
        "--fleet",
        action="store_true",
        help="force fleet graph.yaml (skip generated/graph-HOST.yaml private topology)",
    )
    parser.add_argument(
        "--graph-type",
        help="sample graph type (minimal, small, medium, large, full) or any generated/graph-TYPE.yaml; "
             "also FAMILIA_GRAPH_TYPE or graph_type: in the untracked local.binding.yaml",
    )
    parser.add_argument(
        "--security-level",
        metavar="LEVEL",
        help="security node level for this run only: off, guardian, pentest or full "
             "(config/security-levels.yaml; default FAMILIA_SECURITY_LEVEL, then the local override, "
             "then graph.yaml). Guardian and pentest seats are still never started here.",
    )
    options = parser.parse_args(args)
    graph_path = options.graph.expanduser().resolve()
    os.chdir(ROOT)
    try:
        graph = graph_validator.load(str(graph_path))
        graph["_path"] = str(graph_path)
        _restore_server_tools(graph)
        host = select_host(graph, options.host)
        fleet_default = (ROOT / "graph.yaml").resolve()
        import config_paths
        _gen = Path(config_paths.generated_dir())
        gtype = select_graph_type(options.graph_type, os.environ)
        if gtype == "full":
            options.fleet = True            # full = the fleet graph.yaml itself
        # A graph file is chosen by an explicit graph type, or by an explicit operator binding of a
        # host (--host / FAMILIA_HOST); never by the OS hostname alone.
        stem = gtype or (options.host or os.environ.get("FAMILIA_HOST"))
        if gtype and gtype != "full" and not (_gen / f"graph-{gtype}.yaml").is_file() \
                and not (_gen / f"graph-{gtype}.local.yaml").is_file():
            raise StartupError(f"unknown graph type {gtype!r}: no generated/graph-{gtype}.yaml")
        _local = (_gen / f"graph-{stem}.local.yaml").resolve() if stem else Path("/nonexistent-local")
        _tracked = (_gen / f"graph-{stem}.yaml").resolve() if stem else Path("/nonexistent-tracked")
        priv = _local if _local.is_file() else _tracked
        if (
            not options.fleet
            and graph_path == fleet_default
            and priv.is_file()
            and priv != graph_path
        ):
            print(
                f"familia-graph: using private topology {priv} (type-named nodes); "
                f"pass --fleet for fleet graph.yaml",
                file=sys.stderr,
            )
            graph_path = priv
            graph = graph_validator.load(str(graph_path))
            graph["_path"] = str(graph_path)
            _restore_server_tools(graph)
        # Privacy findings are warnings only (#104): never block start.
        import hosts_overlay
        try:
            raw = Path(graph_path).read_text(encoding="utf-8")
        except OSError:
            raw = None
        for w in hosts_overlay.privacy_lint_graph(graph, path_label=str(graph_path), raw_text=raw):
            print(f"familia-graph: WARNING: {w}", file=sys.stderr)
        _apply_security_level(graph, options.security_level)
        # Validate first: local_topology indexes nodes by alias target, so an invalid graph
        # (unknown alias node, list alias) would otherwise crash with a raw KeyError/TypeError.
        errors, _ = graph_validator.validate(graph, check_files=False)
        if errors:
            raise StartupError("graph validation failed:\n  " + "\n  ".join(errors))
        nodes, remote_nodes, gateways, omitted_aliases, remote_gateways = local_topology(graph, host)
        if options.dry_run:
            plans = validate_local_nodes(graph, host, nodes, check_files=False)
            _report_remote_topology(remote_nodes, remote_gateways, omitted_aliases)
            print(f"familia-graph: host {host}; active local nodes: {', '.join(n for n, _, _ in plans) or 'none'}")
            for name, argv, _ in plans:
                print(f"familia-graph: node {name}: {shlex.join(argv)}")
            for gateway_name, gateway, aliases in gateways:
                via = (f"graph_router (caller auth: {__import__('familia_auth').instance_key_file(port=gateway['port'])}; /health public)"
                       if needs_router(aliases, gateway) else "graph-proxy (router: false; down node retried up to 180 s)")
                ignored = ""
                if gateway.get("bind") and not needs_router(aliases, gateway):
                    ignored = " (configured bind ignored: graph-proxy listens on loopback only)"
                print(
                    f"familia-graph: gateway {gateway_name} on "
                    f"{gateway_bind(gateway, aliases)}:{gateway['port']} via {via}{ignored}; "
                    f"aliases: {', '.join(aliases)}"
                )
            if not nodes and not gateways:
                print("familia-graph: no active local nodes or routable local gateway; nothing would start")
                print(f"familia-graph: next: give host {host} a node in graph.yaml (or set FAMILIA_HOST), then re-run", file=sys.stderr)
                return 3
            return 0

        if options.check_ports:
            # start.sh runs this before it detaches (nohup/screen/tmux), so a held port is
            # reported on the caller's terminal with a nonzero exit, not only in the log.
            busy = occupied_ports(graph, nodes, gateways)
            for msg in busy:
                print(f"familia-graph: error: {msg}; nothing was started", file=sys.stderr)
            if busy:
                print("familia-graph: stop the process holding it, or give the node another port in graph.yaml",
                      file=sys.stderr)
                return 4
            return 0

        if not nodes and not gateways:
            print(f"familia-graph: no active local topology on {host}; nothing started")
            return 0

        _report_remote_topology(remote_nodes, remote_gateways, omitted_aliases)
        _fleet_banner(host)

        launch_env = _run_gate_and_sync(ROOT, options.yes, graph_path)
        ensure_local_models(ROOT, graph, nodes, launch_env)
        # Harness² / Terminal-RSI: put accepted versions in place for any agent whose
        # self_improve mode is on, before model servers / llama UI come up (docs/harness2.md).
        try:
            import self_improve_attach as SIA
            SIA.attach(graph, str(graph_path), log_prefix="familia-graph: self-improve")
        except SystemExit as e:
            # Pentest refuse only; other sync issues warn+continue inside attach.
            raise StartupError(str(e)) from e
        plans = validate_local_nodes(graph, host, nodes, check_files=True,
                                     memory_usage_safety=options.memory_usage_safety)
        for name, _, _ in plans:
            node = graph["nodes"][name]
            if not port_available(node["bind"], node["port"]):
                raise StartupError(f"node {name} port {node['port']} is already occupied; nothing was started")
        for gateway_name, gateway, g_aliases in gateways:
            _check_port_available(gateway_bind(gateway, g_aliases), gateway["port"], f"gateway {gateway_name}")
        proxied = [g for g in gateways if not needs_router(g[2], g[1])]
        if proxied and not shutil.which("node"):
            raise StartupError("Node.js is required to start Green-Roomz graph-proxy")
        green_roomz = ROOT / "green-roomz" / "bin" / "green-roomz.mjs"
        if proxied and not green_roomz.is_file():
            raise StartupError("pinned Green-Roomz checkout is missing; synchronize pins before starting")

        children = []
        residency = None
        def interrupt(signum, frame):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, interrupt)
        try:
            residency = residency_plan(graph, host, graph_path)
            for name, argv, fp_capture in plans:
                if (graph["nodes"][name].get("residency") == "on-demand"):
                    print(f"familia-graph: node {name} is on-demand; the router swaps it in when a request selects it",
                          file=sys.stderr)
                    continue
                # Race TOCTOU: re-stat fingerprint as late as practical before spawn.
                import miryam_perf_seatbelts as mps
                binary = Path(argv[0]).expanduser()
                if not binary.is_absolute():
                    binary = ROOT / binary
                late_notes = []
                stable = mps.assert_fingerprint_stable(
                    str(binary), fp_capture, note_sink=late_notes
                )
                for note in late_notes:
                    print(f"familia-graph: {note}", file=sys.stderr)
                if not stable.get("ok"):
                    raise StartupError(
                        f"runtime for node {name} refused ({stable.get('reason')}): {binary}"
                    )
                node = graph["nodes"][name]
                node_home = str(node.get("spill_path") or (CACHE / name))
                child = subprocess.Popen(
                    ["sh", str(SCRIPTS / "serve.sh"), name],
                    cwd=ROOT,
                    env=node_launch_env(dict(launch_env, FAMILIA_HOST=host), name, node_home, node_home),
                    start_new_session=True,  # own process group: stopping it also stops llama-server
                )
                label = f"node {name}"
                children.append((child, label))
                print(f"familia-graph: starting {label}", file=sys.stderr)
                _wait_ready(child, f"http://127.0.0.1:{graph['nodes'][name]['port']}/health",
                            label, float(os.environ.get("FAMILIA_START_TIMEOUT", "0")))
                print(f"familia-graph: {label} ready")

            for gateway_name, gateway, aliases in gateways:
                child = subprocess.Popen(
                    gateway_command(host, gateway_name, gateway, aliases, green_roomz,
                                    omitted_aliases=omitted_aliases,
                                    upstream_timeout_s=router_upstream_timeout(graph),
                                    residency=residency),
                    cwd=ROOT,
                    env=node_launch_env(launch_env, "gateway-" + gateway_name, str(CACHE), str(CACHE)),
                    start_new_session=True,
                )
                label = f"gateway {gateway_name}"
                children.append((child, label))
                print(f"familia-graph: starting {label}", file=sys.stderr)
                _wait_ready(child, gateway_probe_url(gateway, aliases), label,
                            float(os.environ.get("FAMILIA_START_TIMEOUT", "60")))
                print(f"familia-graph: {label} ready on {gateway_bind(gateway, aliases)}:{gateway['port']} "
                      f"({', '.join(aliases)})")

            while True:
                evicted = set()
                if residency:
                    try:
                        evicted = set(json.loads(Path(residency["state"]).read_text(encoding="utf-8")).get("evicted") or [])
                    except (OSError, ValueError, KeyError):
                        evicted = set()
                alive = []
                for child, label in children:
                    status = child.poll()
                    if status is not None:
                        node_name = label[5:] if label.startswith("node ") else ""
                        if node_name and node_name in evicted:
                            continue
                        raise StartupError(f"{label} exited with status {status}; stopping this graph's services")
                    alive.append((child, label))
                children[:] = alive
                time.sleep(1)
        except KeyboardInterrupt:
            print("familia-graph: stopping graph services", file=sys.stderr)
            _stop_children(children)
            _stop_residency(residency)
            return 130
        except BaseException:
            _stop_children(children)
            _stop_residency(residency)
            raise
    except (OSError, ValueError, StartupError) as error:
        print(f"familia-graph: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
