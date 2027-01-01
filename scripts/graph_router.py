#!/usr/bin/env python3
"""familia graph router: one OpenAI-compatible endpoint for every common graph shape.

Topologies (docs/graph-recipes.md, examples/graphs/router/):
  single      route: node
  pair        two routes, e.g. chat: chat-node, think: reasoning-node
  fallback    route: [primary, backup, ...]          first reachable node answers
  chain       route: {chain: [a, b, c]}              a's reply is b's input, ...
  router      route: {router: clf, routes: {label: target}, default: target?}
  remote      a node whose URL is another host; needs `remote: true` on the node
  tools       a node with tools: true (or a tool-enabled graph node) gets its own
              per-instance key on every forwarded request

Rules (the point of this file):
  * the route and node come only from config, never from model output except the
    router's label, which must match a configured label exactly (else default, else 502)
  * failures are refused with a JSON error naming the route/node; never a 200 from a
    node the route did not name, never a silent default; connect timeouts are short
  * every reply carries X-Familia-Route and X-Familia-Node (the node that answered)

Config is a small YAML (`routes.yaml`), optionally pointing at a graph.yaml so node
names resolve from the graph (url from bind/port and the hosts overlay addr).
"""
import argparse, base64, hashlib, http.client, ipaddress, json, os, re, secrets, socket, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import elevated_tools  # noqa: E402
import pair_mode  # noqa: E402
from loopback import is_loopback  # noqa: E402
import tool_loop  # noqa: E402

SLASH_ONLY = {"guardian", "pentest", "defender"}
KINDS = {"chat", "embedding"}
CONNECT_S = float(os.environ.get("FAMILIA_ROUTER_CONNECT_S", "3"))
# Upstream read timeout. Precedence: the routes config key `upstream_timeout_s`
# (written by start_graph from the graph key options.router.upstream_timeout_s),
# then the deprecated environment variable FAMILIA_ROUTER_TIMEOUT_S, then 600 s.
READ_S = float(os.environ.get("FAMILIA_ROUTER_TIMEOUT_S", "600"))


def apply_timeout_config(doc):
    """Set the upstream read timeout from the routes config, if it has one."""
    global READ_S
    if not isinstance(doc, dict) or "upstream_timeout_s" not in doc:
        return
    v = doc["upstream_timeout_s"]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not (0 < v <= 86400):
        raise ConfigError("upstream_timeout_s must be a number of seconds in (0, 86400]")
    if "FAMILIA_ROUTER_TIMEOUT_S" in os.environ:
        print("graph-router: upstream_timeout_s from the config file overrides the deprecated "
              "environment variable FAMILIA_ROUTER_TIMEOUT_S", file=sys.stderr)
    READ_S = float(v)
BODY_LIMIT = 16 * 1024 * 1024
# Per-connection socket timeout for the client side (idle keep-alive, slow-loris headers or body).
CLIENT_TIMEOUT_S = float(os.environ.get("FAMILIA_ROUTER_CLIENT_TIMEOUT_S", "30"))
DEFAULT_COMPLETION_RESERVE = 256
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


class ConfigError(ValueError):
    pass


class RouteError(Exception):
    def __init__(self, status, message, **extra):
        super().__init__(message); self.status = status; self.extra = extra


# ---------------------------------------------------------------- config ----

def _is_loopback(host):
    """TR-6: literal loopback only (no DNS); see scripts/loopback.py."""
    return is_loopback(host)


def _node(name, spec):
    if isinstance(spec, str):
        spec = {"url": spec}
    if not isinstance(spec, dict) or not isinstance(spec.get("url"), str):
        raise ConfigError(f"node {name}: needs a url (string or {{url: ...}})")
    u = urllib.parse.urlparse(spec["url"])
    if u.scheme != "http" or not u.hostname or not u.port:
        raise ConfigError(f"node {name}: url must be http://host:port (got {spec['url']!r})")
    if u.path not in ("", "/") or u.query or u.username:
        raise ConfigError(f"node {name}: url must contain only scheme, host and port")
    kind = spec.get("kind", "chat")
    if kind not in KINDS:
        raise ConfigError(f"node {name}: kind must be chat|embedding (got {kind!r})")
    remote = not _is_loopback(u.hostname)
    if remote and spec.get("remote") is not True:
        raise ConfigError(f"node {name}: {u.hostname} is not loopback; set remote: true to allow a remote node")
    context_tokens = spec.get("context_tokens")
    if context_tokens is not None:
        try:
            context_tokens = int(context_tokens)
        except (TypeError, ValueError):
            raise ConfigError(f"node {name}: context_tokens must be an integer")
        if context_tokens < 1:
            raise ConfigError(f"node {name}: context_tokens must be positive")
    if not isinstance(spec.get("chunking", True), bool):
        raise ConfigError(f"node {name}: chunking must be true or false")
    kv = spec.get("kv")
    if kv is not None and not (isinstance(kv, dict) and kv.get("slot_dir") and kv.get("model_path")):
        raise ConfigError(f"node {name}: kv needs slot_dir and model_path (plus model_version, quant, cache_type_k/v)")
    try:
        agent_loop = tool_loop.parse_config(f"node {name}", spec.get("agent_loop"))
    except ValueError as e:
        raise ConfigError(str(e))
    if agent_loop and (remote or kind != "chat"):
        raise ConfigError(f"node {name}: agent_loop runs Server Tools and needs a loopback chat node")
    return {"name": name, "url": f"http://{u.netloc}", "host": u.hostname, "port": u.port, "kind": kind,
            "remote": remote, "tools": bool(spec.get("tools")) or bool(agent_loop), "key_file": spec.get("key_file"),
            "agent_loop": agent_loop, "model": spec.get("model"),
            "graph_host": spec.get("graph_host"), "context_tokens": context_tokens,
            "kv": kv, "handoff_to": spec.get("handoff_to"), "chunking": spec.get("chunking", True)}


def nodes_from_graph(graph, here=None):
    """Routable nodes of a familia graph.yaml (hosts overlay applied by familia_yaml).
    Planned and slash-only TYPEs are recorded as refusals, not dropped silently."""
    out, refused = {}, {}
    import validate_graph as vg
    hosts = graph.get("hosts") or {}
    models = graph.get("models") or {}
    for name, n in (graph.get("nodes") or {}).items():
        if n.get("status") != "active":
            refused[name] = f"node {name} is {n.get('status') or 'not active'}; not auto-routable"; continue
        node_role = vg.normalize_role(n.get("role"))
        model_role = vg.normalize_role((models.get(n.get("model")) or {}).get("role"))
        if node_role in SLASH_ONLY or model_role in SLASH_ONLY or vg.is_fail_closed(graph, name):
            refused[name] = f"node {name} is TYPE {node_role or model_role} (slash-only); not routable here"; continue
        h = n.get("host")
        local = here is None or h == here
        if local:
            addr = "127.0.0.1" if _is_loopback(n.get("bind")) or n.get("bind") in ("0.0.0.0", "::") else n.get("bind")
        else:
            addr = (hosts.get(h) or {}).get("addr")
            if not addr or addr == "REPLACE_ME":
                refused[name] = f"node {name} is on host {h} with no addr (set it in hosts.local.yaml)"; continue
            if _is_loopback(n.get("bind")):
                refused[name] = f"node {name} on host {h} binds loopback ({n.get('bind')}); unreachable from {here}"; continue
        tools = False
        try:
            tools = bool(vg.tool_policy(graph, name))
        except Exception:
            pass
        out[name] = {"url": f"http://{addr}:{n['port']}", "kind": "embedding" if n.get("embeddings") else "chat",
                     "remote": not local, "tools": tools, "graph_host": h, "model": n.get("model"),
                     "context_tokens": int(n["ctx"]) // max(1, int(n.get("parallel", 1))) if n.get("ctx") else None}
    return out, refused


def _target(cfg, ref, where):
    # A graph alias named like its own planned/slash-only node (embed -> embed) is not a route
    # to itself: refuse it (409) instead of resolving to the alias and reporting a cycle (#231).
    if ref in cfg["refused"] and ref not in cfg["nodes"] and cfg["raw_routes"].get(ref, ref) == ref:
        raise ConfigError(f"{where}: {cfg['refused'][ref]}")
    if ref in cfg["nodes"] or ref in cfg["raw_routes"]:
        return ref
    if ref in cfg["refused"]:
        raise ConfigError(f"{where}: {cfg['refused'][ref]}")
    raise ConfigError(f"{where}: unknown node or route {ref!r} (nodes: {sorted(cfg['nodes'])})")


def _route(cfg, name, spec):
    where = f"route {name}"
    if isinstance(spec, str):
        return {"type": "single", "nodes": [_target(cfg, spec, where)]}
    if isinstance(spec, list):
        if not spec: raise ConfigError(f"{where}: empty fallback list")
        return {"type": "fallback", "nodes": [_target(cfg, s, where) for s in spec]}
    if not isinstance(spec, dict):
        raise ConfigError(f"{where}: must be a node name, a list (fallback), or a map")
    keys = {"node", "fallback", "chain", "router", "pair"} & set(spec)
    if len(keys) != 1:
        raise ConfigError(f"{where}: exactly one of node|fallback|chain|router|pair (got {sorted(keys) or 'none'})")
    k = keys.pop()
    if k == "pair":
        return _pair_route(cfg, name, spec["pair"] or {})
    if k == "node":
        return {"type": "single", "nodes": [_target(cfg, spec["node"], where)]}
    if k == "fallback":
        r = _route(cfg, name, list(spec["fallback"])); return r
    if k == "chain":
        steps = []
        for i, s in enumerate(spec["chain"] or []):
            s = {"node": s} if isinstance(s, str) else dict(s)
            s["node"] = _target(cfg, s.get("node"), f"{where} step {i + 1}")
            if "prompt" in s and "{input}" not in s["prompt"]:
                raise ConfigError(f"{where} step {i + 1}: prompt must contain {{input}}")
            steps.append(s)
        if len(steps) < 2: raise ConfigError(f"{where}: a chain needs at least 2 steps")
        return {"type": "chain", "steps": steps}
    labels = spec.get("routes") or {}
    if not isinstance(labels, dict) or not labels:
        raise ConfigError(f"{where}: router needs routes: {{label: target}}")
    bad = [l for l in labels if not re.fullmatch(r"[a-z0-9_-]+", str(l))]
    if bad: raise ConfigError(f"{where}: labels must be lowercase [a-z0-9_-] (bad: {bad})")
    return {"type": "router", "router": _target(cfg, spec["router"], where),
            "labels": {str(l): _target(cfg, t, f"{where} label {l}") for l, t in labels.items()},
            "default": _target(cfg, spec["default"], where) if spec.get("default") else None,
            "slash": spec.get("slash", True)}


def _pair_route(cfg, name, p):
    """route: {pair: {model?, nodes?, roles?, max_rounds?, slot_mib?}}: one model, writer + reviewer.
    nodes default to every chat node serving the model; the topology is planned from the graph."""
    where = f"route {name}"
    if not isinstance(p, dict):
        raise ConfigError(f"{where}: pair must be a map")
    model = p.get("model")
    nodes = p.get("nodes") or [n for n, v in cfg["nodes"].items()
                               if v["kind"] == "chat" and (model is None or v.get("model") == model)]
    nodes = [_target(cfg, n, where) for n in nodes]
    if not nodes or any(n not in cfg["nodes"] for n in nodes):
        raise ConfigError(f"{where}: pair needs chat nodes (names of nodes, not routes)")
    try:
        roles = pair_mode.parse_roles(where, p.get("roles"))
    except ValueError as e:
        raise ConfigError(str(e))
    rt = {"type": "pair", "nodes": nodes, "model": model, "roles": roles,
          "max_rounds": int(p.get("max_rounds", cfg.get("pair_rounds", pair_mode.DEFAULT_ROUNDS))),
          "slot_mib": float(p.get("slot_mib", pair_mode.DEFAULT_SLOT_MIB)), "down": set()}
    _replan(cfg, name, rt)
    return rt


def _replan(cfg, name, rt):
    cands = {n: {"host": cfg["nodes"][n].get("graph_host") or cfg["nodes"][n]["host"],
                 "model": cfg["nodes"][n].get("model")} for n in rt["nodes"]}
    try:
        rt["plan"] = pair_mode.plan(cfg.get("graph") or {}, cands, rt["model"], rt["slot_mib"], rt["down"])
    except ValueError as e:
        raise ConfigError(f"route {name}: {e}")
    print(f"graph-router: pair route {name}: topology {rt['plan']['topology']} "
          f"(writer {rt['plan']['writer']}, reviewer {rt['plan']['reviewer']}, np {rt['plan']['np']})", file=sys.stderr)


def _node_type(graph, name):
    import validate_graph as vg
    n = graph["nodes"][name]
    return vg.normalize_role(n.get("role")) or vg.normalize_role(((graph.get("models") or {}).get(n.get("model")) or {}).get("role"))


def _implicit_graph_routes(cfg, graph, graph_nodes, specs, imported, elevated=None):
    """#199: graph aliases alone leave routing a no-op in two cases. (1) A routable node no
    alias points at (a host with active nodes but no gateway alias, or a TYPE with no alias such
    as chat/decision) was unreachable. (2) A request for a TYPE name had no route. Only when the
    config declares no `routes:` of its own, add in graph order:
      * a route named like each routable node nothing else targets;
      * a route named like a TYPE (role) for the routable nodes of that TYPE, a fallback list when
        there are several (placement is the host; first reachable answers), same kind only.
    Explicit aliases, routes and refusals always win a name; nothing here overrides them. A node
    whose tool grant is the unbounded "all" token, or names a tool outside the default set, is refused
    (409, saying how to enable it) unless the allow_elevated_tools opt-in is on (`elevated`, see
    scripts/elevated_tools.py) or an operator routes it explicitly. Even then it is reachable by
    its node name only, never through a TYPE route, so a failover cannot escalate the grant."""
    import validate_graph as vg
    covered = {cfg["raw_routes"][a] for a in imported if isinstance(cfg["raw_routes"].get(a), str)}
    ok = []
    for n in graph_nodes:
        pol = vg.tool_policy(graph, n)
        if pol == "all" or (isinstance(pol, list) and not set(pol) <= set(vg.DEFAULT_SERVER_TOOLS)):
            if elevated:   # explicit opt-in (elevated_tools.py): routed by node name only, and listed loudly
                cfg["elevated_routed"].append(n)
            else:
                why = elevated_tools.REFUSED_HOW_TO.format(node=f"node {n}")
                cfg["refused"].setdefault(n, why); cfg["refused_routes"].setdefault(n, why)
                continue
        ok.append(n)
    for n in ok:
        if n not in covered and n not in cfg["raw_routes"] and NAME_RE.match(str(n)):
            cfg["raw_routes"][n] = n
    by_type = {}
    for n in ok:
        if n in cfg["elevated_routed"]:   # never in a TYPE route: a failover must not escalate the grant
            continue
        t = _node_type(graph, n)
        if t and t not in SLASH_ONLY:
            by_type.setdefault(t, []).append(n)
    for t, names in by_type.items():
        if (t in cfg["raw_routes"] or t in cfg["refused_routes"] or t in specs or t in cfg["refused"]
                or not NAME_RE.match(t)):
            continue
        if len({specs[n]["kind"] if isinstance(specs[n], dict) else "chat" for n in names}) != 1:
            continue
        cfg["raw_routes"][t] = names if len(names) > 1 else names[0]


def _grant_within(cand, ceiling):
    """True when tool grant `cand` gives no more than `ceiling` ("all" or a list of tool names)."""
    if ceiling == "all":
        return True
    if cand == "all":
        return False
    return set(cand or []) <= set(ceiling or [])


def _alias_fallback(cfg, graph, here, graph_nodes, target):
    """Local nodes that stand in for a graph alias whose target runs on another host (#199).
    Host is placement only: the alias means its TYPE, so an active local node of the same TYPE and
    kind serves it, in graph order (first reachable answers). Never a slash-only/fail-closed or
    planned node, and never one whose tool grant exceeds the alias target's own. [] when none."""
    import validate_graph as vg
    gn = (graph.get("nodes") or {}).get(target)
    if here is None or not gn or gn.get("status") != "active" or target in cfg["nodes"] or gn.get("host") == here:
        return []
    if vg.is_fail_closed(graph, target):
        return []
    typ = _node_type(graph, target)
    if not typ or typ in SLASH_ONLY:
        return []
    kind = "embedding" if gn.get("embeddings") else "chat"
    ceiling = vg.tool_policy(graph, target)
    return [n for n in graph_nodes
            if n in cfg["nodes"] and _node_type(graph, n) == typ and cfg["nodes"][n]["kind"] == kind
            and not vg.is_fail_closed(graph, n) and _grant_within(vg.tool_policy(graph, n), ceiling)]


def compile_config(doc, base_dir=".", graph=None, here=None):
    """routes.yaml dict -> {nodes, routes}. Raises ConfigError with one clear message."""
    if not isinstance(doc, dict) or doc.get("version", 1) != 1:
        raise ConfigError("routes config needs version: 1")
    cfg = {"nodes": {}, "refused": {}, "fallbacks": {}, "raw_routes": dict(doc.get("routes") or {}),
           "refused_routes": {k: str(v) for k, v in dict(doc.get("refused_routes") or {}).items()}}
    imported = set()
    if graph is None and doc.get("graph"):
        import familia_yaml
        graph = familia_yaml.load(os.path.join(base_dir, doc["graph"]))
    here = doc.get("host", here)
    cfg["graph"] = graph or {}
    cfg["pair_rounds"] = int((doc.get("pair") or {}).get("max_rounds", pair_mode.DEFAULT_ROUNDS))
    elevated = elevated_tools.source(doc=doc)
    cfg["elevated_routed"] = []
    if elevated:   # loud on every compile (startup and each reload), not just once
        print("graph-router: " + elevated_tools.LOG_WARNING.format(source=elevated), file=sys.stderr)
    specs = {}
    graph_nodes = []
    if graph is not None:
        specs, cfg["refused"] = nodes_from_graph(graph, here)
        graph_nodes = list(specs)
        for alias, a in (graph.get("aliases") or {}).items():   # graph aliases are routes for free
            if isinstance(a, dict) and isinstance(a.get("node"), str):
                if alias not in cfg["raw_routes"]:
                    cfg["raw_routes"][alias] = a["node"]; imported.add(alias)
        for gn, n in (graph.get("nodes") or {}).items():   # mode: pair on a graph node -> route <node>.pair
            if n.get("mode") == "pair" and gn in specs and f"{gn}.pair" not in cfg["raw_routes"]:
                cfg["raw_routes"][f"{gn}.pair"] = {"pair": dict(n.get("pair") or {}, model=n.get("model"))}
        if not doc.get("routes") and here is None:
            # nodes_from_graph treats an unknown host as "everything is local" (one loopback address), so
            # TYPE routes could span hosts and be answered by an unrelated server on a shared port.
            print("graph-router: implicit TYPE/node routes skipped: this host is unknown "
                  "(set `host:` in the routes config or pass --host-id); only graph aliases are routed",
                  file=sys.stderr)
        elif not doc.get("routes"):
            _implicit_graph_routes(cfg, graph, graph_nodes, specs, imported, elevated)
    for n, s in (doc.get("nodes") or {}).items():
        specs[n] = s if n not in specs or not isinstance(s, dict) else {**specs[n], **s}
    for n, s in specs.items():
        if not NAME_RE.match(str(n)): raise ConfigError(f"invalid node name {n!r}")
        cfg["nodes"][n] = _node(n, s)
    if not cfg["raw_routes"]:   # zero-boilerplate default: every node is its own route
        cfg["raw_routes"] = {n: n for n in cfg["nodes"]}
    routes = {}
    for r, s in cfg["raw_routes"].items():
        if not NAME_RE.match(str(r)): raise ConfigError(f"invalid route name {r!r}")
        if r in cfg["nodes"] and s != r:
            raise ConfigError(f"route {r}: name is also a node; rename the route (a route may share a name only with the node it targets)")
        try:
            routes[r] = _route(cfg, r, s)
        except ConfigError as e:
            if r not in imported: raise
            fb = _alias_fallback(cfg, graph, here, graph_nodes, cfg["raw_routes"][r]) if isinstance(cfg["raw_routes"][r], str) else []
            if fb:   # target on another host: a local node of the same TYPE serves the alias (#199)
                routes[r] = _route(cfg, r, fb if len(fb) > 1 else fb[0])
                cfg["fallbacks"][r] = {"for": cfg["raw_routes"][r], "nodes": fb}
                continue
            cfg["refused_routes"][r] = str(e)   # graph alias to a planned/slash-only node: 409, not dropped
    cfg["routes"] = routes
    cfg["residency"] = doc.get("residency") if isinstance(doc.get("residency"), dict) else None
    cfg["auto_route"] = bool(doc.get("auto_route")) or cfg["residency"] is not None
    if not cfg["auto_route"] and graph is not None and doc.get("auto_route") is not False:
        roles = set()
        for n in (graph.get("nodes") or {}).values():
            if isinstance(n, dict) and n.get("status") == "active":
                roles.add(n.get("role"))
        cfg["auto_route"] = bool(roles & {"vision", "omni"}) and bool(roles & {"coder", "chat", "general"})
    _check_cycles(cfg)
    for r, rt in routes.items():   # kinds must agree; chains/routers are chat only
        kinds = {cfg["nodes"][n]["kind"] for n in _leaf_nodes(cfg, r)}
        if len(kinds) > 1: raise ConfigError(f"route {r}: mixes chat and embedding nodes")
        if rt["type"] in ("chain", "router", "pair") and kinds != {"chat"}:
            raise ConfigError(f"route {r}: {rt['type']} routes need chat nodes")
        rt["kind"] = kinds.pop()
    del cfg["raw_routes"]
    return cfg


def _refs(rt):
    if rt["type"] in ("single", "fallback", "pair"): return list(rt["nodes"])
    if rt["type"] == "chain": return [s["node"] for s in rt["steps"]]
    return [rt["router"], *rt["labels"].values()] + ([rt["default"]] if rt["default"] else [])


def _leaf_nodes(cfg, ref, seen=()):
    if ref in cfg["nodes"] and ref not in cfg["routes"]: return [ref]
    rt = cfg["routes"][ref]
    if rt["type"] == "router":
        refs = [*rt["labels"].values()] + ([rt["default"]] if rt["default"] else [])
    else:
        refs = _refs(rt)
    out = []
    for x in refs:
        out += [x] if x in cfg["nodes"] and (x not in cfg["routes"] or x == ref) else _leaf_nodes(cfg, x, seen + (ref,))
    return out


def _check_cycles(cfg):
    def walk(r, stack):
        if r in stack: raise ConfigError("route cycle: " + " -> ".join(stack + [r]))
        if r not in cfg["routes"]: return
        for x in _refs(cfg["routes"][r]):
            if x == r and x in cfg["nodes"]: continue   # route named like its node
            walk(x, stack + [r])
    for r in cfg["routes"]: walk(r, [])


def load(path, here=None):
    import yaml
    with open(path, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    apply_timeout_config(doc)
    cfg = compile_config(doc, os.path.dirname(os.path.abspath(path)), here=here)
    if "gateway" in doc:
        cfg["gateway_manifest"] = doc
    return cfg


# --------------------------------------------------------------- runtime ----

def cleartext_key_warnings(cfg):
    """L14 (#304): a remote node that gets a bearer key (tools or key_file) is reached over
    plain http://, so the key crosses the network in cleartext. Warn; loopback is unaffected."""
    out = []
    for n, node in sorted(cfg["nodes"].items()):
        if node["remote"] and (node["tools"] or node.get("key_file")):
            out.append(f"graph-router: WARNING: node {n} at {node['url']} is remote and gets a bearer key over "
                       f"plain http; anyone on that network path can read it (use an SSH tunnel or keep it loopback)")
    return out


def _tools_api(node):
    """The node's own Server Tools (GET/POST /tools), limited to agent_loop.allow (loopback only)."""
    import familia_auth, server_tools_mcp
    key_file = (os.path.expanduser(node["key_file"]) if node.get("key_file")
                else familia_auth.instance_key_file(port=node["port"]))
    return server_tools_mcp.Bridge(node["host"], node["port"], set(node["agent_loop"]["allow"]), key_file)


class Down(Exception):
    """Node unreachable or not ready: a fallback may skip it."""


class Overflow(RouteError):
    """The request cannot fit this node's context window (our own check, or the node's
    exceed_context_size_error 400). Same-model only: it is returned to the caller, never retried on
    another node (a larger node needs a KV handoff, not a re-sent conversation; #319/#536)."""
    def __init__(self, message, **extra):
        super().__init__(400, message, code="exceed_context_size_error", **extra)


def _is_overflow_reply(status, raw):
    if status != 400:
        return False
    try:
        e = json.loads(raw)["error"]
        return e.get("type") == "exceed_context_size_error" or e.get("code") == "exceed_context_size_error"
    except Exception:
        return False


def _key_headers(node):
    if not node["tools"] and not node.get("key_file"):
        return {}
    import familia_auth
    path = node.get("key_file")
    if path:
        k = familia_auth._read(os.path.expanduser(path))
    elif not node["remote"]:
        k = familia_auth._read(familia_auth.instance_key_file(port=node["port"]))
    else:
        k = ""
    if not k:
        raise RouteError(503, f"node {node['name']} has no readable API key "
                              f"(key_file or ~/.config/familia/instances/{node['port']}/api-keys)", node=node["name"])
    return {"Authorization": "Bearer " + k}


def call_node(node, path, body, stream_to=None):
    """POST body to node. Returns (status, headers, bytes) or streams to stream_to(status, headers, iter)."""
    context_warning = body.get("_familia_context_warning")
    outbound = {k: v for k, v in body.items() if k != "_familia_context_warning"}
    data = json.dumps(dict(outbound, model=outbound.get("model") and node["name"])).encode()
    headers = {"Content-Type": "application/json", **_key_headers(node)}
    conn = http.client.HTTPConnection(node["host"], node["port"], timeout=CONNECT_S)
    try:
        conn.connect()
    except (OSError, http.client.HTTPException) as e:
        conn.close(); raise Down(f"node {node['name']} ({node['url']}) unreachable: {e.__class__.__name__}: {e}")
    conn.sock.settimeout(READ_S)
    try:
        conn.request("POST", path, body=data, headers=headers)
        r = conn.getresponse()
    except TimeoutError:
        conn.close(); raise RouteError(504, f"node {node['name']} timed out after {READ_S:.0f}s", node=node["name"])
    except (OSError, http.client.HTTPException) as e:
        conn.close(); raise Down(f"node {node['name']} dropped the connection: {e.__class__.__name__}")
    if r.status in (502, 503):    # llama-server 503 = loading/unavailable: let fallback try the next
        msg = r.read()[:300].decode("utf-8", "replace"); conn.close()
        raise Down(f"node {node['name']} answered {r.status}: {msg}")
    if stream_to is not None and r.status == 200:
        def it():
            try:
                while True:
                    b = r.read1(65536) if hasattr(r, "read1") else r.read(65536)
                    if not b: return
                    yield b
            finally:
                conn.close()
        response_headers = dict(r.getheaders())
        if context_warning:
            response_headers["X-Familia-Context-Warning"] = context_warning
        return stream_to(r.status, response_headers, it())
    raw = r.read(); conn.close()
    response_headers = dict(r.getheaders())
    if context_warning:
        response_headers["X-Familia-Context-Warning"] = context_warning
    return r.status, response_headers, raw


def _content(raw, who):
    try:
        return json.loads(raw)["choices"][0]["message"]["content"] or ""
    except Exception:
        raise RouteError(502, f"{who} returned a reply without choices[0].message.content")


def _last_user(body):
    for m in reversed(body.get("messages") or []):
        if m.get("role") == "user":
            c = m.get("content")
            return c if isinstance(c, str) else " ".join(p.get("text", "") for p in c if isinstance(p, dict))
    return ""


def _prompt_tokens(body):
    """Conservative, tokenizer-independent prompt estimate, used ONLY when the node's /tokenize is
    unreachable: UTF-8 bytes / 2 of the request's messages, tools, tool_choice and input.

    Why bytes/2: ordinary English is ~4 bytes/token, code and JSON ~3, but digits, base64 and hashes
    tokenize near 1 byte/token and CJK is 3 bytes for 1-2 tokens. chars/3 under-counts the first
    group and, counting characters, under-counts non-Latin text twice over. bytes/2 over-counts normal
    text (trimming a little too much history is the safe side) and covers CJK; only a pure digit
    or base64 flood can still exceed it, and then the node's own 400 is relayed as before.
    """
    material = []
    for key in ("messages", "tools", "tool_choice", "input"):
        if key in body:
            material.append(json.dumps(body[key], ensure_ascii=False, separators=(",", ":")))
    return (sum(len(s.encode("utf-8")) for s in material) + 1) // 2


def _truncate_text(text, limit, marker):
    if len(text) <= limit:
        return text
    if limit <= len(marker) + 2:
        return marker[:limit]
    left = (limit - len(marker)) // 2
    right = limit - len(marker) - left
    return text[:left] + marker + text[-right:]


_TOK_CACHE_MAX = 4096
_TOK_DOWN_S = 30.0
_MSG_OVERHEAD = 8     # chat-template framing per message, tokens


def _node_tokens(node, text):
    """Real token count of text from the node's own /tokenize, or None when it cannot answer
    (down, no endpoint, bad reply). Cached per node by text; a failure pauses tokenizing 30 s."""
    cache = node.setdefault("_tok_cache", {})
    if text in cache:
        return cache[text]
    if time.monotonic() < node.get("_tok_down_until", 0.0):
        return None
    n = None
    try:
        conn = http.client.HTTPConnection(node["host"], node["port"], timeout=CONNECT_S)
        try:
            conn.request("POST", "/tokenize", body=json.dumps({"content": text, "add_special": False}).encode(),
                         headers={"Content-Type": "application/json", **_key_headers(node)})
            r = conn.getresponse()
            data = json.loads(r.read())
            if r.status == 200 and isinstance(data.get("tokens"), list):
                n = len(data["tokens"])
        finally:
            conn.close()
    except (OSError, http.client.HTTPException, ValueError, KeyError, RouteError, AttributeError):
        n = None
    if n is None:
        node["_tok_down_until"] = time.monotonic() + _TOK_DOWN_S
        return None
    if len(cache) >= _TOK_CACHE_MAX:
        cache.clear()
    cache[text] = n
    return n


def _msg_text(m):
    c = m.get("content") if isinstance(m, dict) else m
    if isinstance(c, str):
        text = c
    else:
        text = json.dumps(c, ensure_ascii=False, separators=(",", ":"))
    if isinstance(m, dict) and m.get("tool_calls"):
        text += json.dumps(m["tool_calls"], ensure_ascii=False, separators=(",", ":"))
    return text


def _measure(node, body):
    """Prompt tokens: the node's real /tokenize counts when available, else the conservative bytes/2 estimate."""
    total = 0
    for m in body.get("messages") or []:
        t = _node_tokens(node, _msg_text(m))
        if t is None:
            return _prompt_tokens(body)
        total += t + _MSG_OVERHEAD
    for key in ("tools", "tool_choice", "input"):
        if key in body:
            t = _node_tokens(node, json.dumps(body[key], ensure_ascii=False, separators=(",", ":")))
            if t is None:
                return _prompt_tokens(body)
            total += t
    return total + 8


def _units(messages):
    """Group messages into turns that must stay together: an assistant message with tool_calls
    and the tool replies after it are one unit, so a pair is never split."""
    out = []
    for m in messages:
        if out and isinstance(m, dict) and m.get("role") == "tool" and out[-1][0].get("tool_calls"):
            out[-1].append(m)
        elif isinstance(m, dict) and m.get("role") == "tool" and out and out[-1][0].get("role") == "tool":
            out[-1].append(m)
        else:
            out.append([m])
    return out


def _window_bounds(messages):
    """(head, last_user): messages[:head] are the leading system/developer messages and
    messages[last_user:] the last user turn and what follows it; the history between may be windowed."""
    head = 0
    while head < len(messages) and isinstance(messages[head], dict) and messages[head].get("role") in ("system", "developer"):
        head += 1
    last_user = max((i for i, m in enumerate(messages) if isinstance(m, dict) and m.get("role") == "user"),
                    default=len(messages) - 1)
    return head, max(last_user, head)


def _requested_tokens(body):
    """The request's max_tokens (default DEFAULT_COMPLETION_RESERVE); RouteError 400 unless a positive integer."""
    try:
        requested = int(body.get("max_tokens", DEFAULT_COMPLETION_RESERVE))
    except (TypeError, ValueError):
        raise RouteError(400, "max_tokens must be a positive integer")
    if requested < 1:
        raise RouteError(400, "max_tokens must be a positive integer")
    return requested


def _fit_context(node, body):
    """Fit a request to the node's window instead of refusing it.

    1. tool results are cut first (head and tail kept, explicit marker);
    2. then the oldest whole turns of history are dropped (system messages, the last user turn
       and what follows it are always kept; tool_call/tool pairs go together);
    3. max_tokens is clamped to the room left, never rejected;
    4. only when the system messages plus the last turn alone cannot fit is the request refused
       (an Overflow, 400, never re-sent to another node).
    Prompt sizes come from the node's /tokenize; the UTF-8 bytes/2 estimate is the fallback only when it is unavailable.
    """
    limit = node.get("context_tokens")
    if not limit:
        return body
    requested = _requested_tokens(body)
    # room kept for the reply while fitting history: all of max_tokens up to a quarter of the window
    floor = min(requested, max(16, limit // 4))
    available = limit - floor
    prompt = _measure(node, body)                    # always the node's /tokenize when reachable (no estimate gate)
    if prompt <= limit - requested:
        return body
    fitted = dict(body)
    warnings = []
    messages = [dict(m) if isinstance(m, dict) else m for m in (body.get("messages") or [])]
    if prompt > available:
        nonce = secrets.token_hex(32)
        marker = f"\n\n/*{nonce}*/\n\n"
        candidates = [m for m in messages if isinstance(m, dict) and m.get("role") == "tool"
                      and isinstance(m.get("content"), str)]
        cut = False
        while candidates and prompt > available:
            target = max(candidates, key=lambda m: len(m["content"]))
            current = target["content"]
            new_len = max(len(marker) + 32, len(current) - max(32, (prompt - available) * 3))
            if new_len >= len(current):
                new_len = len(current) // 2
            target["content"] = _truncate_text(current, new_len, marker)
            cut = True
            if len(target["content"]) <= len(marker):
                candidates.remove(target)
            prompt = _measure(node, dict(fitted, messages=messages))
        if cut:
            warnings.append(f"tool output truncated for node {node['name']} before context limit "
                            f"prompt_tokens={prompt}/{limit}; nonce_prefix={nonce[:32]}")
    if prompt > available:
        head, last_user = _window_bounds(messages)
        units = _units(messages[head:last_user])
        sysmsgs, tail = messages[:head], messages[last_user:]
        dropped = 0
        while units and prompt > available:
            gone = units.pop(0)
            dropped += len(gone)
            messages = sysmsgs + [m for u in units for m in u] + tail
            prompt = _measure(node, dict(fitted, messages=messages))
        if dropped:
            warnings.append(f"history window: dropped {dropped} oldest message(s) for node {node['name']} "
                            f"prompt_tokens={prompt}/{limit}")
    if prompt >= limit:
        raise Overflow(f"request exceeds node {node['name']} context window: the system messages and the last turn alone "
                       f"need {prompt} tokens of {limit}; send less in the last message or use a larger node",
                       node=node["name"], n_prompt_tokens=prompt, n_ctx=limit)
    fitted["messages"] = messages
    room = limit - prompt
    if room < requested and ("max_tokens" in body or room < DEFAULT_COMPLETION_RESERVE):
        fitted["max_tokens"] = room
        warnings.append(f"max_tokens clamped {requested}->{room} for node {node['name']} (prompt_tokens={prompt}/{limit})")
    if warnings:
        prior = body.get("_familia_context_warning")
        fitted["_familia_context_warning"] = "; ".join(warnings + ([prior] if prior else []))
    return fitted


def _chunk_input(node, body):
    """Read oversized input in chunks on this node (scripts/context_chunker.py) before the
    deterministic window in _fit_context. Refuses (Overflow 400 with a reason) only when chunking
    is impossible; a node that goes down mid-read raises Down so a fallback route moves on."""
    import context_chunker as cc
    if not node.get("context_tokens") or not cc.enabled(node):
        return body
    def complete(messages, max_tokens):
        st, _, raw = call_node(node, "/v1/chat/completions",
                               {"model": node["name"], "messages": messages, "max_tokens": max_tokens,
                                "temperature": 0, "stream": False, "cache_prompt": False})
        if st != 200:
            raise cc.Chunking("chunk_read_failed", f"node {node['name']} answered HTTP {st} to a chunk read")
        return _content(raw, f"node {node['name']} chunk read")
    def count(text):
        t = _node_tokens(node, text)
        return t if t is not None else (len(text.encode("utf-8")) + 1) // 2
    try:
        out, warnings = cc.prepare(node, body, measure=lambda b: _measure(node, b), count=count, complete=complete,
                                   requested=_requested_tokens(body), window_bounds=_window_bounds, units=_units)
    except cc.Chunking as e:
        raise Overflow(f"request exceeds node {node['name']} context window and cannot be read in chunks: {e}",
                       node=node["name"], n_ctx=node["context_tokens"], reason=e.reason)
    if warnings:
        out["_familia_context_warning"] = "; ".join(warnings)
    return out


def _needs_window(node, body):
    """True when the request does not fit the node's window as sent (history would be cut)."""
    limit = node.get("context_tokens")
    if not limit:
        return False
    try:
        requested = int(body.get("max_tokens", DEFAULT_COMPLETION_RESERVE))
    except (TypeError, ValueError):
        return False
    return _prompt_tokens(body) > limit - requested and _measure(node, body) > limit - requested


def kv_handoff_to(src, dst, turn):
    """Hand src's slot KV to dst (identical model only). True only if the receiver restored it;
    every refusal or error returns False and the caller keeps the same-node sliding window."""
    try:
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "c2c"))
        import kv_handoff as kh
        def side(n):
            k = n["kv"]
            ident = kh.identity(k["model_path"], k.get("model_version", ""), k.get("quant", ""),
                                k.get("cache_type_k", "f16"), k.get("cache_type_v", "f16"),
                                k.get("backend", "cpu"), k.get("repack", "none"))
            return {"url": n["url"], "slot_dir": os.path.expanduser(k["slot_dir"]), "slot": k.get("slot", 0), "identity": ident}
        res = kh.handoff(side(src), side(dst), turn, via=(src["kv"].get("via") or "local"))
        return res.ok
    except Exception as e:
        print(f"familia-router: kv handoff {src['name']}->{dst['name']} failed: {e.__class__.__name__}: {e}", file=sys.stderr)
        return False


def _raise_if_overflow(res, ref):
    """A node's exceed_context_size_error 400 becomes our Overflow (returned, never retried elsewhere)."""
    if isinstance(res, tuple) and _is_overflow_reply(res[0], res[2]):
        try:
            up = json.loads(res[2])["error"]
        except Exception:
            up = {}
        raise Overflow(f"node {ref} refused the request: {up.get('message') or 'exceeds the context window'}",
                       node=ref, n_prompt_tokens=up.get("n_prompt_tokens"), n_ctx=up.get("n_ctx"))


_IMAGE_TYPES = {"image", "image_url", "input_image", "video", "video_url", "input_video"}
_AUDIO_TYPES = {"audio", "audio_url", "input_audio", "input_audio_url"}
_AGENTIC_RE = re.compile(
    r"\b(agentic|coding|codebase|refactor|implement|compile|compiler|pull request|unit test|"
    r"stack trace|traceback|bugfix|bug fix|source code|debug|patch|"
    r"write (a |an |the )?(\w+ )?(function|script|patch|program|class|test)|"
    r"fix (the |this )?(\w+ )?(bug|test|build)|shell command|terminal|"
    r"python|javascript|typescript|rust|golang|c\+\+)\b", re.I)
_STEM_RE = re.compile(
    r"\b(math|mathematics|science|scientific|equation|theorem|prove|proof|integral|derivative|"
    r"physics|chemistry|biology|calculus|algebra|geometry|hypothesis)\b", re.I)


def request_modalities(body):
    """Return (has_image, has_audio) for an OpenAI-style chat body."""
    image = audio = False
    def walk(obj):
        nonlocal image, audio
        if isinstance(obj, dict):
            kind = str(obj.get("type") or "").lower()
            if kind in _IMAGE_TYPES or "image_url" in obj or "input_image" in obj or "video_url" in obj:
                image = True
            if kind in _AUDIO_TYPES or "input_audio" in obj or "audio_url" in obj:
                audio = True
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
    if isinstance(body, dict):
        walk(body.get("messages") or [])
        if body.get("images"):
            image = True
        if body.get("audio"):
            audio = True
    return image, audio


def request_is_agentic(body):
    """Agentic coding workload: tool use, or a coding request."""
    if not isinstance(body, dict):
        return False
    if body.get("tools") or body.get("tool_choice") not in (None, "none"):
        return True
    for m in body.get("messages") or []:
        if not isinstance(m, dict):
            continue
        if m.get("role") in ("tool", "function") or m.get("tool_calls") or m.get("function_call"):
            return True
    text = _last_user(body) if isinstance(body.get("messages"), list) else ""
    if _AGENTIC_RE.search(text or ""):
        return True
    return False


def _route_role(cfg, name):
    """Role of a router route: coder, chat, vision, omni, or ''."""
    rt = (cfg.get("routes") or {}).get(name)
    if not rt:
        return ""
    leaves = []
    try:
        leaves = _leaf_nodes(cfg, name)
    except Exception:
        leaves = []
    graph = cfg.get("graph") or {}
    gnodes = graph.get("nodes") or {}
    members = ((cfg.get("residency") or {}).get("members") or {})
    for leaf in leaves or [name]:
        if leaf in members:
            return members[leaf].get("role") or ""
        node = cfg.get("nodes", {}).get(leaf) or {}
        port = node.get("port")
        for spec in members.values():
            if spec.get("port") == port and spec.get("role"):
                return spec["role"]
        gname = leaf
        if gname not in gnodes and gname.endswith("--node"):
            gname = gname[:-6]
        if gname in gnodes:
            role = (gnodes[gname] or {}).get("role") or ""
            if role:
                return "chat" if role == "general" else role
        model = str(node.get("model") or "")
        if "omni" in model:
            return "omni"
        if "vl" in model:
            return "vision"
    if name in ("coder", "chat", "vision", "omni"):
        return name
    if name in ("general",):
        return "chat"
    if name in ("vl",):
        return "vision"
    return ""


def _role_route(cfg, role):
    """A routable route whose target has this role, preferring the role's own name."""
    routes = cfg.get("routes") or {}
    names = [role]
    if role == "chat":
        names.append("general")
    if role == "vision":
        names.append("vl")
    for n in names:
        if n in routes and n not in (cfg.get("refused_routes") or {}):
            return n
    for n in routes:
        if n in (cfg.get("refused_routes") or {}):
            continue
        if _route_role(cfg, n) == role:
            return n
    return None


def auto_route_name(cfg, name, body):
    """Pick the small-install role for this request.

    Audio (alone or with an image) goes to Omni. An image goes to VL.
    Agentic coding goes to coder. Math, science, and other text go to chat/general.
    An explicit multimodal route is kept for text-only requests.
    """
    if not cfg.get("auto_route"):
        return name
    current = _route_role(cfg, name)
    image, audio = request_modalities(body)
    if audio:
        return _role_route(cfg, "omni") or name
    if image:
        return _role_route(cfg, "vision") or _role_route(cfg, "omni") or name
    if current in ("vision", "omni"):
        return name
    if current not in ("coder", "chat", "general") and name not in ("auto", "default", ""):
        return name
    text = ""
    try:
        text = _last_user(body) or ""
    except Exception:
        text = ""
    if (body.get("tools") or body.get("functions")
            or (request_is_agentic(body) and not _STEM_RE.search(text))):
        return _role_route(cfg, "coder") or name
    if _STEM_RE.search(text):
        return _role_route(cfg, "chat") or name
    if name in ("auto", "default", ""):
        return _role_route(cfg, "chat") or _role_route(cfg, "coder") or name
    if current == "coder":
        # Plain text on the coder route is math/science/else unless it is an agentic coding turn.
        return _role_route(cfg, "chat") or name
    return name


class _Residency:
    """Swap the selected small-install primary in and stop its siblings."""

    def __init__(self, plan):
        self.plan = plan or {}
        self.lock = threading.Lock()
        self.procs = {}

    def _alive(self, port):
        try:
            c = http.client.HTTPConnection("127.0.0.1", int(port), timeout=1)
            c.request("GET", "/health")
            r = c.getresponse()
            r.read()
            c.close()
            return r.status < 500
        except Exception:
            return False

    def _state(self):
        path = self.plan.get("state")
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            return {}

    def _save(self, state):
        path = self.plan.get("state")
        if not path:
            return
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh)
        os.replace(tmp, path)

    def ensure(self, graph_node):
        members = self.plan.get("members") or {}
        if graph_node not in members:
            return
        with self.lock:
            target = members[graph_node]
            if self._alive(target["port"]):
                return
            state = self._state()
            evicted = set(state.get("evicted") or [])
            previous = None
            for other, spec in members.items():
                if other == graph_node:
                    continue
                # A resident member (the coder) stays loaded; only on-demand
                # siblings are stopped to make room for the selected node.
                if spec.get("residency") == "resident":
                    continue
                if not self._alive(spec["port"]) and other not in self.procs:
                    continue
                previous = other
                self._stop(other, spec)
                if self._alive(spec["port"]):
                    raise RouteError(503, f"node {other} did not stop for swap", node=other)
                evicted.add(other)
            evicted.discard(graph_node)
            self._start(graph_node)
            state["evicted"] = sorted(evicted)
            state["active"] = graph_node
            state["pids"] = [p.pid for p in self.procs.values() if p.poll() is None]
            self._save(state)
            deadline = time.time() + float(os.environ.get("FAMILIA_SWAP_TIMEOUT", "600"))
            failure = None
            while time.time() < deadline:
                if self._alive(target["port"]):
                    return
                proc = self.procs.get(graph_node)
                if proc is not None and proc.poll() is not None:
                    failure = f"node {graph_node} exited while swapping in"
                    break
                time.sleep(0.5)
            else:
                failure = f"node {graph_node} did not become ready after swap"
            if previous and previous in members:
                self._start(previous)
                restore_deadline = time.time() + float(os.environ.get("FAMILIA_SWAP_TIMEOUT", "600"))
                while time.time() < restore_deadline and not self._alive(members[previous]["port"]):
                    proc = self.procs.get(previous)
                    if proc is not None and proc.poll() is not None:
                        break
                    time.sleep(0.5)
            raise RouteError(503, failure or f"node {graph_node} swap failed", node=graph_node)

    def _listen_pids(self, port):
        """PIDs listening on a loopback port. Port lookup avoids pgrep -f, which matches the stop shell."""
        import subprocess
        port = int(port)
        found = []
        sockstat = "/usr/bin/sockstat" if os.path.exists("/usr/bin/sockstat") else None
        if sockstat:
            try:
                out = subprocess.run([sockstat, "-l", "-p", str(port)], capture_output=True, text=True, timeout=5).stdout
            except Exception:
                out = ""
            for line in out.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 3 and parts[2].isdigit() and any(tok.endswith(":%d" % port) for tok in parts):
                    found.append(int(parts[2]))
        if found:
            return sorted(set(found))
        inodes = set()
        for table in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                rows = open(table, encoding="utf-8").read().splitlines()[1:]
            except OSError:
                continue
            for row in rows:
                cols = row.split()
                if len(cols) < 10 or cols[3] != "0A":
                    continue
                try:
                    local_port = int(cols[1].rsplit(":", 1)[1], 16)
                except (IndexError, ValueError):
                    continue
                if local_port == port:
                    inodes.add(cols[9])
        if inodes:
            try:
                pids = [name for name in os.listdir("/proc") if name.isdigit()]
            except OSError:
                pids = []
            for pid in pids:
                fd_dir = "/proc/%s/fd" % pid
                try:
                    fds = os.listdir(fd_dir)
                except OSError:
                    continue
                for fd in fds:
                    try:
                        target = os.readlink(os.path.join(fd_dir, fd))
                    except OSError:
                        continue
                    if target.startswith("socket:[") and target[8:-1] in inodes:
                        found.append(int(pid))
                        break
        if found:
            return sorted(set(found))
        # Termux hides /proc/net/tcp. Match this user's llama-server by the port flag.
        needle = ("--port %d" % port).encode()
        try:
            pids = [name for name in os.listdir("/proc") if name.isdigit()]
        except OSError:
            return []
        for pid in pids:
            try:
                cmd = open("/proc/%s/cmdline" % pid, "rb").read().replace(b"\0", b" ")
            except OSError:
                continue
            if b"llama-server" in cmd and needle in cmd:
                found.append(int(pid))
        return sorted(set(found))

    def _stop(self, name, spec):
        import signal
        port = int(spec["port"])
        proc = self.procs.pop(name, None)
        pids = self._listen_pids(port)
        if proc is not None and proc.poll() is None:
            pids.append(proc.pid)
        me = {os.getpid(), os.getppid()}
        for pid in sorted(set(pids)):
            if pid in me:
                continue
            try:
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
        if proc is not None and proc.poll() is None:
            try:
                proc.wait(timeout=10)
            except Exception:
                try:
                    os.kill(proc.pid, signal.SIGKILL)
                except Exception:
                    pass
        deadline = time.time() + 30
        while time.time() < deadline and self._alive(port):
            time.sleep(0.2)
        if self._alive(port):
            for pid in self._listen_pids(port):
                if pid in me:
                    continue
                try:
                    os.kill(pid, signal.SIGKILL)
                except Exception:
                    pass
            deadline = time.time() + 5
            while time.time() < deadline and self._alive(port):
                time.sleep(0.2)

    def _start(self, name):
        import subprocess
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ)
        env["FAMILIA_GRAPH"] = self.plan.get("graph") or os.path.join(root, "graph.yaml")
        env["FAMILIA_HOST"] = self.plan.get("host") or env.get("FAMILIA_HOST", "")
        # start_graph already accepted this selection. A swap has no terminal for the license prompt.
        env["FAMILIA_ACCEPT_LICENSES"] = "yes"
        # serve.sh only applies the Termux Vulkan loader and runtime directory when this is set.
        if not env.get("TERMUX_VERSION") and os.path.isdir("/data/data/com.termux/files/usr"):
            env["TERMUX_VERSION"] = "ssh"
        log_dir = os.path.expanduser("~/.cache/familia/logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, "swap-%s.log" % name)
        log = open(log_path, "ab")
        proc = subprocess.Popen(
            ["sh", os.path.join(root, "scripts", "serve.sh"), name],
            cwd=root, env=env, start_new_session=True,
            stdout=log, stderr=subprocess.STDOUT,
        )
        self.procs[name] = proc


def subprocess_out(argv):
    import subprocess
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return ""


class Router:
    def __init__(self, cfg, handoff=kv_handoff_to):
        self.cfg = cfg
        self.handoff = handoff
        self._turns = {}
        self.residency = _Residency(cfg.get("residency")) if cfg.get("residency") else None

    def node(self, n):
        return self.cfg["nodes"][n]

    def _graph_node(self, ref, n):
        members = (self.cfg.get("residency") or {}).get("members") or {}
        if ref in members:
            return ref
        base = ref[:-6] if isinstance(ref, str) and ref.endswith("--node") else ref
        if base in members:
            return base
        alias = {"vl": "vision", "general": "chat"}.get(base)
        if alias in members:
            return alias
        port = n.get("port")
        if port is None:
            try:
                port = urllib.parse.urlparse(n.get("url") or "").port
            except Exception:
                port = None
        if port is not None:
            for name, spec in members.items():
                if spec.get("port") == port:
                    return name
        return None

    def run(self, ref, path, body, trail, stream_to=None, agentic=True):
        """Resolve ref (route or node) and serve. Returns (status, headers, raw, node_name).
        agentic=False (internal calls such as the router's classifier) never runs a tool loop."""
        if ref in self.cfg["routes"] and not (self.cfg["routes"][ref]["type"] == "single"
                                              and self.cfg["routes"][ref]["nodes"] == [ref] and ref in self.cfg["nodes"]):
            return self.route(ref, path, body, trail, stream_to)
        n = self.node(ref)
        if self.residency is not None and not n.get("remote"):
            gname = self._graph_node(ref, n)
            if gname:
                self.residency.ensure(gname)
        if agentic and path == "/v1/chat/completions" and tool_loop.wants_loop(n.get("agent_loop"), body):
            return self._agentic(ref, n, path, body, stream_to)
        tgt = self.cfg["nodes"].get(n.get("handoff_to") or "")
        if tgt and n.get("kv") and tgt.get("kv") and _needs_window(n, body):
            self._turns[ref] = self._turns.get(ref, 0) + 1
            if self.handoff(n, tgt, self._turns[ref]):
                ref, n = n["handoff_to"], tgt      # receiver now holds the KV
            # refused: same node, PR 1 sliding window below
        body = _fit_context(n, _chunk_input(n, body))
        if stream_to is not None:
            outer = stream_to
            stream_to = lambda st, h, it: outer(st, dict(h, **{"X-Familia-Node": ref}), it)
        res = call_node(n, path, body, stream_to)
        _raise_if_overflow(res, ref)
        return (*res, ref) if isinstance(res, tuple) else (None, None, None, ref)

    def _agentic(self, ref, n, path, body, stream_to):
        """Node configured with agent_loop: run the server-side tool loop (scripts/tool_loop.py).
        Down before the first reply lets a fallback try the next node; after that, tools may
        already have run, so it is a 502 for this route and never a silent re-run elsewhere."""
        calls = [0]

        def call_model(b):
            try:
                res = call_node(n, path, b)
            except Down as e:
                if calls[0] == 0:
                    raise
                raise RouteError(502, f"node {ref} went away mid tool loop: {e}", node=ref)
            calls[0] += 1
            return res

        st, h, raw, info = tool_loop.run(body, n["agent_loop"], call_model, _tools_api(n),
                                         fit=lambda b: _fit_context(n, b))
        _raise_if_overflow((st, h, raw), ref)
        hdr = {"X-Familia-Node": ref, "X-Familia-Tool-Loop": info["state"],
               "X-Familia-Tool-Iterations": str(info["iterations"]), "X-Familia-Tool-Calls": str(info["tool_calls"])}
        h = {k: v for k, v in (h or {}).items() if k.lower() not in ("content-length", "transfer-encoding")}
        if body.get("stream") and st == 200:
            sse = tool_loop.to_sse(raw)
            h = dict(h, **hdr, **{"Content-Type": "text/event-stream"})
            if stream_to is not None:
                stream_to(st, h, iter([sse]))
                return None, None, None, ref
            return st, h, sse, ref
        return st, dict(h, **hdr), raw, ref

    pair_transcript = None   # hook(entry) per pair turn; the IRC transcript (#958) plugs in here

    def _pair(self, name, rt, path, body, trail, stream_to):
        """Writer then reviewer then revise (scripts/pair_mode.py). A host that drops out is
        marked down, the topology is re-planned, and the session restarts once on the new plan."""
        if path != "/v1/chat/completions":
            raise RouteError(400, f"route {name}: pair mode serves /v1/chat/completions only", route=name)
        for attempt in (0, 1):
            plan = rt["plan"]

            def call(role, b):
                ref = plan[role]
                st, h, raw, _ = self.run(ref, path, b, trail, agentic=False)
                return st, h, raw
            try:
                st, h, raw, info = pair_mode.run(body, rt["roles"], call, rt["max_rounds"], self.pair_transcript)
                break
            except Down as e:
                if attempt:
                    raise RouteError(503, f"route {name}: pair failed after re-plan: {e}", route=name)
                rt["down"].add(self._down_host(plan, str(e)))
                try:
                    _replan(self.cfg, name, rt)
                except ConfigError as ce:
                    raise RouteError(503, f"route {name}: {ce}", route=name)
        if st != 200:
            raise RouteError(502, f"route {name}: pair writer answered HTTP {st}", route=name)
        hdr = {"X-Familia-Pair-Topology": plan["topology"], "X-Familia-Pair-Rounds": str(info["rounds"]),
               "X-Familia-Pair-Approved": "yes" if info["approved"] else "no",
               **({"X-Familia-Pair-Note": info["note"]} if info.get("note") else {}),
               "X-Familia-Chain": f"{plan['writer']}>{plan['reviewer']}"}
        h = {k: v for k, v in (h or {}).items() if k.lower() not in ("content-length", "transfer-encoding")}
        if body.get("stream"):
            sse = tool_loop.to_sse(raw)
            h = dict(h, **hdr, **{"Content-Type": "text/event-stream"})
            if stream_to is not None:
                stream_to(200, dict(h, **{"X-Familia-Node": plan["writer"]}), iter([sse]))
                return None, None, None, plan["writer"]
            return 200, h, sse, plan["writer"]
        return st, dict(h, **hdr), raw, plan["writer"]

    def _down_host(self, plan, err):
        for role in ("writer", "reviewer"):
            if f"node {plan[role]} " in err:
                return plan[role + "_host"]
        return plan["writer_host"]

    def route(self, name, path, body, trail, stream_to=None):
        rt = self.cfg["routes"][name]
        trail.append(name)
        if rt["type"] in ("single", "fallback"):
            tried = []
            for ref in rt["nodes"]:
                try:
                    return self.run(ref, path, body, trail, stream_to)
                except Down as e:
                    tried.append(str(e))
            raise RouteError(503, (f"route {name}: no node reachable" if len(tried) > 1 else f"route {name}: {tried[0]}"),
                             route=name, tried=tried)
        if rt["type"] == "pair":
            return self._pair(name, rt, path, body, trail, stream_to)
        def tag(extra):  # add route headers to a streamed reply
            return None if stream_to is None else (lambda st, h, it: stream_to(st, dict(h, **extra), it))
        if rt["type"] == "chain":
            # stream=true: steps 1..n-1 run non-streamed (their text feeds the next step); only the final
            # step streams to the client
            text, served, last = None, [], len(rt["steps"]) - 1
            for i, s in enumerate(rt["steps"]):
                b = body if i == 0 else dict(body, messages=[{"role": "user", "content": s.get("prompt", "{input}").replace("{input}", text)}])
                if i == 0 and s.get("prompt"):
                    b = dict(body, messages=[{"role": "user", "content": s["prompt"].replace("{input}", _last_user(body))}])
                final_stream = i == last and stream_to is not None and body.get("stream")
                if not final_stream:
                    b = dict(b, stream=False) if body.get("stream") else b
                try:
                    if final_stream:
                        chain_hdr = {"X-Familia-Chain": ">".join(served + [s["node"]])}
                        st, h, raw, who = self.run(s["node"], path, b, trail, tag(chain_hdr))
                        if st is None:
                            return None, None, None, who
                    else:
                        st, h, raw, who = self.run(s["node"], path, b, trail)
                except Down as e:
                    raise RouteError(503, f"route {name}: step {i + 1}/{len(rt['steps'])} ({s['node']}) failed: {e}", route=name, step=i + 1)
                if st != 200:
                    raise RouteError(502, f"route {name}: step {i + 1} ({s['node']}) answered HTTP {st}", route=name, step=i + 1)
                text = _content(raw, f"route {name} step {i + 1} ({s['node']})"); served.append(who)
            return st, dict(h, **{"X-Familia-Chain": ">".join(served)}), raw, served[-1]
        # router
        label, msg = None, _last_user(body)
        m = re.match(r"^/([a-z0-9_-]+)\s+", msg) if rt["slash"] else None
        if m and m.group(1) in rt["labels"]:
            label = m.group(1)
            body = dict(body, messages=[*(body.get("messages") or [])[:-1], {"role": "user", "content": msg[m.end():]}])
        else:
            labels = sorted(rt["labels"])
            q = {"messages": [{"role": "system", "content": "Classify the user's request. Reply with exactly one word from: "
                               + ", ".join(labels) + ". No other text."}, {"role": "user", "content": msg}],
                 "temperature": 0, "max_tokens": 8, "stream": False}
            try:
                st, _, raw, _ = self.run(rt["router"], "/v1/chat/completions", q, trail, agentic=False)
            except Down as e:
                if not rt["default"]: raise RouteError(503, f"route {name}: router node failed: {e}", route=name)
                st, raw = None, None
            if st == 200:
                word = re.sub(r"[^a-z0-9_-]", "", (_content(raw, f"route {name} router").strip().split() or [""])[0].lower())
                label = word if word in rt["labels"] else None
            if label is None and not rt["default"]:
                got = _content(raw, "router")[:60] if st == 200 else f"HTTP {st}"
                raise RouteError(502, f"route {name}: router returned no known label ({got!r}); labels: {sorted(rt['labels'])}", route=name)
        target = rt["labels"][label] if label else rt["default"]
        lab = {"X-Familia-Route-Label": label or "<default>"}
        st, h, raw, who = self.run(target, path, body, trail, tag(lab) if body.get("stream") else None)
        if st is None:
            return None, None, None, who
        return st, dict(h, **{"X-Familia-Route-Label": label or "<default>"}), raw, who


def console_security_headers(body):
    """Headers for the unauthenticated key-entry page: a CSP that allows only its own inline
    script and style (by hash), no framing, no sniffing, no referrer."""
    def digest(tag):
        m = re.search(rb"<%s[^>]*>(.*?)</%s>" % (tag, tag), body, re.S)
        if not m:
            return "'none'"
        return "'sha256-" + base64.b64encode(hashlib.sha256(m.group(1)).digest()).decode("ascii") + "'"
    return {
        "Content-Security-Policy": ("default-src 'none'; script-src %s; style-src %s; connect-src 'self'; "
                                    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
                                    % (digest(b"script"), digest(b"style"))),
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
    }


def _bind_host(host):
    h = str(host or "").strip()
    return h[1:-1] if h.startswith("[") and h.endswith("]") else h


def server_class(host):
    """ThreadingHTTPServer subclass whose address family matches the bind literal.

    The stock class is AF_INET only, so "::" and "::1" raised socket.gaierror. A wildcard "::"
    listens dual-stack (IPV6_V6ONLY=0), like "0.0.0.0" does for IPv4 alone."""
    h = _bind_host(host)
    if ":" not in h:
        return ThreadingHTTPServer
    try:
        wildcard = ipaddress.ip_address(h.split("%", 1)[0]).is_unspecified
    except ValueError:
        wildcard = False

    class Server6(ThreadingHTTPServer):
        address_family = socket.AF_INET6

        def server_bind(self):
            if wildcard and hasattr(socket, "IPV6_V6ONLY"):
                try: self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
                except OSError: pass
            super().server_bind()
    return Server6


def make_server(cfg, host="127.0.0.1", port=9940, api_key=None, private=False):
    """api_key: required on every endpoint except /health (H4 pattern); None = no caller auth (tests)."""
    if not _is_loopback(host) and api_key is None:
        raise ConfigError("non-loopback graph router requires caller API-key auth")
    R = Router(cfg)
    if any(rt["type"] == "pair" for rt in cfg["routes"].values()):
        import pair_irc   # optional IRC transcript (#958): on only when the IRC nexus config turns it on
        R.pair_transcript = pair_irc.from_config()

    def console():
        """A small, dependency-free browser client for the graph gateway.

        It deliberately owns no server credential lifecycle.  A caller pastes
        a credential it already has; JavaScript keeps it only in memory and
        sends it only as an Authorization header to this same gateway.
        """
        return b'''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Familia gateway</title><style>body{max-width:50rem;margin:2rem auto;padding:0 1rem;background:#101317;color:#e7edf2;font:16px system-ui,sans-serif}input,select,textarea,button{box-sizing:border-box;width:100%;margin:.35rem 0;padding:.6rem;background:#1a222b;color:inherit;border:1px solid #486070;border-radius:.25rem}button{width:auto;cursor:pointer}label{display:block;margin-top:1rem}#chat{display:none}pre{white-space:pre-wrap;background:#121a20;padding:.7rem;border-radius:.25rem}.hint{color:#b7c8d4;font-size:.9em}</style><h1>Familia gateway</h1><p class="hint">Choose a caller API key for this browser session. The key stays in page memory, is never placed in the URL, and is cleared when this page closes or reloads.</p><label>Gateway API key<input id="key" type="password" autocomplete="off" spellcheck="false" placeholder="Paste a key, then connect"></label><button id="connect">Connect</button> <button id="clear" type="button">Clear</button><p id="status" role="status"></p><section id="chat"><label>Route<select id="model"></select></label><label>Message<textarea id="message" rows="5" placeholder="Ask the selected route"></textarea></label><button id="send">Send</button><pre id="answer"></pre></section><script>(()=>{let key='';const $=id=>document.getElementById(id),status=$('status'),chat=$('chat'),model=$('model'),answer=$('answer');function headers(){return key?{Authorization:'Bearer '+key}:{};}async function connect(){key=$('key').value;status.textContent='Checking gateway...';answer.textContent='';try{let r=await fetch('/v1/models',{headers:headers()});if(!r.ok)throw new Error(r.status===401?'That key was not accepted.':'Gateway returned '+r.status);let d=await r.json();model.replaceChildren(...d.data.filter(x=>x.familia?.status==='ready').map(x=>{let o=document.createElement('option');o.value=x.id;o.textContent=x.id;return o;}));chat.style.display='block';status.textContent='Connected. '+model.options.length+' route(s) available.';}catch(e){chat.style.display='none';status.textContent=e.message;}}$('connect').onclick=connect;$('clear').onclick=()=>{key='';$('key').value='';chat.style.display='none';status.textContent='Key cleared from this page.';answer.textContent='';};$('send').onclick=async()=>{if(!key)return;answer.textContent='Waiting...';try{let r=await fetch('/v1/chat/completions',{method:'POST',headers:{...headers(),'Content-Type':'application/json'},body:JSON.stringify({model:model.value,messages:[{role:'user',content:$('message').value}]})});let d=await r.json();if(!r.ok)throw new Error(d.error?.message||('Gateway returned '+r.status));answer.textContent=d.choices?.[0]?.message?.content||JSON.stringify(d,null,2);}catch(e){answer.textContent=e.message;}};})();</script></html>'''

    def _hdr(v):
        """Header-safe text: drop CR, LF and other C0/DEL control chars."""
        return "".join(c for c in str(v) if c >= " " and c != "\x7f")

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = CLIENT_TIMEOUT_S  # socket timeout: a silent or trickling peer cannot pin a thread
        def log_message(self, *a): pass

        def send_header(self, keyword, value):
            # familia#303 / CodeQL py/http-response-splitting: header values can carry
            # request- or upstream-derived text (route name, node, labels); never let
            # CR/LF or other control chars through into the response head.
            super().send_header(_hdr(keyword), _hdr(value))

        def _json(self, st, obj, extra=None):
            b = json.dumps(obj).encode()
            self.send_response(st)
            hdrs = {"Content-Type": "application/json", "Content-Length": str(len(b)), **(extra or {})}
            if self.close_connection:
                hdrs["Connection"] = "close"
            for k, v in hdrs.items():
                self.send_header(k, v)
            self.end_headers(); self.wfile.write(b)

        def _err(self, st, msg, stream=False, **extra):
            err = {"error": {"message": msg, "type": "familia_route_error", **extra}}
            if not stream:
                return self._json(st, err)
            # stream:true callers parse SSE: frame the error as an event and end with [DONE]
            b = b"data: " + json.dumps(err).encode() + b"\n\ndata: [DONE]\n\n"
            self.send_response(st)
            for k, v in {"Content-Type": "text/event-stream", "Cache-Control": "no-cache",
                         "Content-Length": str(len(b)), "Connection": "close"}.items():
                self.send_header(k, v)
            self.end_headers(); self.wfile.write(b); self.close_connection = True

        def _authed(self):
            if api_key is None:
                return True
            import familia_auth
            a = self.headers.get("Authorization") or ""
            given = a[7:].strip() if a.lower().startswith("bearer ") else (self.headers.get("X-Api-Key") or "").strip()
            if familia_auth.keys_match(given, api_key):
                return True
            # Never read an unauthenticated body: answer 401 and close, so an unauthenticated
            # peer cannot make this thread buffer up to BODY_LIMIT or wait on a slow sender.
            self.close_connection = True
            self._err(401, "missing or invalid API key for this graph router (Authorization: Bearer <key>)")
            return False

        def _content_length(self):
            """Body length for an authenticated POST: int, or None when the header is not a
            single plain non-negative decimal (or Transfer-Encoding is used, which is unsupported)."""
            if self.headers.get("Transfer-Encoding") is not None:
                return None
            values = self.headers.get_all("Content-Length") or []
            if not values:
                return 0
            if len(values) != 1:
                return None
            raw = values[0].strip()
            return int(raw) if raw.isascii() and raw.isdigit() else None

        def do_GET(self):
            p = urllib.parse.urlparse(self.path).path
            if private and not self._authed(): return
            if p in ("/health", "/v1/health"):
                return self._json(200, {"status": "ok", "routes": len(cfg["routes"])})
            if not private and p in ("/", "/console"):
                body = console()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                for k, v in console_security_headers(body).items():
                    self.send_header(k, v)
                self.end_headers(); self.wfile.write(body)
                return
            if not private and not self._authed(): return
            if p == "/v1/models" or p.startswith("/v1/models/"):
                data = [
                    {"id": r, "object": "model", "owned_by": "familia",
                     "familia": {"type": rt["type"], "kind": rt["kind"], "status": "ready",
                                 **({"fallback_for": cfg["fallbacks"][r]["for"]} if r in cfg["fallbacks"] else {})}}
                    for r, rt in cfg["routes"].items()
                ]
                data.extend(
                    {"id": r, "object": "model", "owned_by": "familia",
                     "familia": {"status": "unavailable", "reason": why}}
                    for r, why in cfg["refused_routes"].items()
                )
                if (cfg.get("auto_route") and "auto" not in cfg["routes"] and "auto" not in cfg["refused_routes"]
                        and (_role_route(cfg, "chat") or _role_route(cfg, "coder"))):
                    data.append({"id": "auto", "object": "model", "owned_by": "familia",
                                 "familia": {"type": "auto", "kind": "chat", "status": "ready"}})
                data.sort(key=lambda m: m["id"])
                if p != "/v1/models":
                    name = urllib.parse.unquote(p[len("/v1/models/"):])
                    for model in data:
                        if model["id"] == name:
                            return self._json(200, model)
                    return self._err(404, "unknown model")
                return self._json(200, {"object": "list", "data": data})
            self._err(404, f"unknown path {p}")

        def do_POST(self):
            p = urllib.parse.urlparse(self.path).path
            if not self._authed(): return
            kind = {"/v1/chat/completions": "chat", "/v1/embeddings": "embedding"}.get(p)
            if not kind:
                return self._err(404, f"unknown path {p}")
            n = self._content_length()
            if n is None:
                self.close_connection = True
                return self._err(400, "Content-Length must be one non-negative integer; Transfer-Encoding is not supported")
            if n > BODY_LIMIT:
                self.close_connection = True  # the oversize body is never read
                return self._err(413, "request body exceeds 16 MiB")
            try:
                body = json.loads(self.rfile.read(n) or b"null")
                if not isinstance(body, dict): raise ValueError
            except (ValueError, OSError):  # bad JSON, or the peer stalled past the socket timeout
                self.close_connection = True
                return self._err(400, "request body must be a JSON object")
            name = str(body.get("model") or "").strip()
            locked = body.pop("lock_alias", False) is True and name in cfg["routes"]
            if kind == "chat":
                _slash_map = {"code": "coder", "text": "chat"}
                _msgs = body.get("messages")
                if isinstance(_msgs, list) and _msgs:
                    for _idx in range(len(_msgs) - 1, -1, -1):
                        _m = _msgs[_idx]
                        if isinstance(_m, dict) and _m.get("role") == "user":
                            _c = _m.get("content")
                            if isinstance(_c, str):
                                _sm = re.match(r"^/([a-z0-9_-]+)\s+", _c)
                                if _sm:
                                    _cmd = _slash_map.get(_sm.group(1), _sm.group(1))
                                    if _cmd in cfg["routes"] or _cmd in cfg["refused_routes"] or _cmd == "auto":
                                        _new_msgs = list(_msgs)
                                        _new_msgs[_idx] = dict(_m, content=_c[_sm.end():])
                                        body = dict(body, messages=_new_msgs)
                                        name = _cmd
                                        body["model"] = _cmd
                                        locked = _cmd != "auto"
                            elif isinstance(_c, list):
                                for _bi, _blk in enumerate(_c):
                                    if isinstance(_blk, dict) and _blk.get("type") == "text" and isinstance(_blk.get("text"), str):
                                        _sm = re.match(r"^/([a-z0-9_-]+)\s+", _blk["text"])
                                        if _sm:
                                            _cmd = _slash_map.get(_sm.group(1), _sm.group(1))
                                            if _cmd in cfg["routes"] or _cmd in cfg["refused_routes"] or _cmd == "auto":
                                                _new_c = list(_c)
                                                _new_c[_bi] = dict(_blk, text=_blk["text"][_sm.end():])
                                                _new_msgs = list(_msgs)
                                                _new_msgs[_idx] = dict(_m, content=_new_c)
                                                body = dict(body, messages=_new_msgs)
                                                name = _cmd
                                                body["model"] = _cmd
                                                locked = _cmd != "auto"
                                        break
                            break
            # Only "auto", "default", or an absent model is classified. An explicit
            # route name (coder, chat, vision, ...) stays on that node.
            if (kind == "chat" and cfg.get("auto_route") and not locked and name not in cfg["refused_routes"]
                    and name in ("auto", "default", "")):
                chosen = auto_route_name(cfg, name, body)
                if chosen and chosen in cfg["routes"]:
                    name = chosen
                    body["model"] = name
            if name in cfg["refused_routes"]:
                return self._err(409, cfg["refused_routes"][name], route=name)
            if name not in cfg["routes"]:
                return self._err(404, f"unknown route {name or '<missing>'}; routes: {sorted(cfg['routes'])}")
            if cfg["routes"][name]["kind"] != kind:
                return self._err(400, f"route {name} serves {cfg['routes'][name]['kind']}, not {kind}")
            trail = []
            started = []

            def stream_to(st, h, it):
                self.send_response(st)
                self.send_header("Content-Type", h.get("Content-Type", "text/event-stream"))
                self.send_header("X-Familia-Route", name)
                self.send_header("X-Familia-Node", h.get("X-Familia-Node") or (started[0] if started else "?"))
                for k, v in h.items():
                    if k.startswith("X-Familia") and k not in ("X-Familia-Route", "X-Familia-Node"):
                        self.send_header(k, v)
                self.send_header("Connection", "close"); self.end_headers()
                for b in it:
                    self.wfile.write(b); self.wfile.flush()
                self.close_connection = True
                return None

            try:
                rt = cfg["routes"][name]
                if body.get("stream") and rt["type"] in ("single", "fallback"):
                    # resolve node name for the header before streaming starts
                    def tagged(st, h, it, _s=stream_to):
                        return _s(st, h, it)
                    for ref in rt["nodes"]:
                        started[:] = [ref]
                        try:
                            res = R.run(ref, p, body, trail, stream_to=tagged)
                            if res[0] is not None:
                                st, h, raw, who = res
                                return self._json(st, json.loads(raw or b"{}"), {"X-Familia-Route": name, "X-Familia-Node": who})
                            return
                        except Down as e:
                            trail.append(str(e))
                    raise RouteError(503, f"route {name}: no node reachable", route=name, tried=[t for t in trail if " " in t])
                st, h, raw, who = R.route(name, p, body, trail, stream_to if body.get("stream") else None)
                if st is None:
                    return  # streamed (chain final step / router target)
                extra = {k: v for k, v in h.items() if k.startswith("X-Familia")}
                self.send_response(st)
                for k, v in {"Content-Type": h.get("Content-Type", "application/json"), "Content-Length": str(len(raw)),
                             "X-Familia-Route": name, "X-Familia-Node": who, **extra}.items():
                    self.send_header(k, v)
                self.end_headers(); self.wfile.write(raw)
            except RouteError as e:
                self._err(e.status, str(e), stream=bool(body.get("stream")), **e.extra)
            except Down as e:
                self._err(503, f"route {name}: {e}", stream=bool(body.get("stream")), route=name)

    return server_class(host)((_bind_host(host), port), H)


def serve_graph_gateway(cfg, key, key_path):
    """Delegate the public port to Green RoomZ. Neither secret enters argv, env, or disk."""
    import signal
    import subprocess

    token = secrets.token_urlsafe(32)
    with make_server(cfg, port=0, api_key=token, private=True) as adapter:
        packet = {
            "config": cfg["gateway_manifest"],
            "adapterPort": adapter.server_port, "adapterKey": token, "key": key,
            "keyFile": os.path.abspath(key_path), "bodyLimit": BODY_LIMIT,
        }
        cmd = ["node", os.path.join(os.path.dirname(os.path.abspath(__file__)), "graph_gateway.mjs")]
        thread = threading.Thread(target=adapter.serve_forever, daemon=True)
        thread.start()
        try:
            with subprocess.Popen(cmd, stdin=subprocess.PIPE) as public:
                def stop(*_):
                    public.terminate()
                signal.signal(signal.SIGTERM, stop)
                try:
                    public.stdin.write(json.dumps(packet).encode() + b"\n")
                    public.stdin.flush()  # keep pipe open: EOF tells Green RoomZ its supervisor died
                    return public.wait()
                finally:
                    if public.poll() is None:
                        public.terminate()
                        try:
                            public.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            public.kill()
        finally:
            adapter.shutdown()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("config", help="routes.yaml")
    ap.add_argument("--port", type=int, default=int(os.environ.get("FAMILIA_ROUTER_PORT", "9940")))
    ap.add_argument("--host", "--bind", dest="host", default=os.environ.get("FAMILIA_ROUTER_HOST", "127.0.0.1"),
                    help="listen address (non-loopback requires API-key auth)")
    ap.add_argument("--host-id", help="graph host this router runs on (for graph-backed configs)")
    ap.add_argument("--api-key-file", help="caller key file (default: the per-port instance key "
                    "~/.config/familia/instances/<port>/api-keys, created 0600 once, never rotated)")
    ap.add_argument("--no-auth", action="store_true", help="serve without caller auth (loopback dev only)")
    ap.add_argument("--check", action="store_true", help="validate and print the compiled routes, then exit")
    a = ap.parse_args(argv)
    try:
        cfg = load(a.config, here=a.host_id)
    except ConfigError as e:
        print(f"graph-router: config error: {e}", file=sys.stderr); return 2
    for w in cleartext_key_warnings(cfg):
        print(w, file=sys.stderr)
    for r, why in sorted(cfg["refused_routes"].items()):
        print(f"graph-router: route {r} refused (409): {why}", file=sys.stderr)
    for n in cfg["elevated_routed"]:
        print(f"graph-router: WARNING: node {n} has elevated tools (can run commands or write files) and is routed "
              "because allow_elevated_tools is on", file=sys.stderr)
    for r, fb in sorted(cfg["fallbacks"].items()):
        print(f"graph-router: alias {r} targets {fb['for']} on another host; served by local {', '.join(fb['nodes'])} (same TYPE)", file=sys.stderr)
    for r, rt in sorted(cfg["routes"].items()):
        print(f"graph-router: route {r} [{rt['type']}/{rt['kind']}] -> {', '.join(_refs(rt))}", file=sys.stderr)
    if a.check: return 0
    if "gateway_manifest" in cfg:
        gateway = cfg["gateway_manifest"]["gateway"]
        if (a.no_auth or not isinstance(gateway, dict)
                or (a.host, a.port) != (gateway.get("host"), gateway.get("port"))):
            print("graph-router: graph gateway requires authentication and its declared bind and port",
                  file=sys.stderr)
            return 2
    key = None
    if not a.no_auth:
        import familia_auth
        path = (a.api_key_file or os.environ.get("API_KEY_FILE") or os.environ.get("FAMILIA_API_KEY_FILE")
                or familia_auth.instance_key_file(port=a.port))
        path = os.path.expanduser(path)
        try:
            key = familia_auth.load_or_create_key_file(path)
            familia_auth.seed_instance_from_file(a.port, path)
        except (OSError, familia_auth.MissingKey) as e:
            print(f"graph-router: ERROR: cannot read or create API key file {path} ({e.__class__.__name__}); not starting",
                  file=sys.stderr); return 2
        if not _is_loopback(a.host):
            # Off-loopback the router is the LAN-facing edge: hold its key file to the same
            # rules as a node key (bind_auth_guard). One O_NOFOLLOW open, fstat and parse on
            # that fd; the key served is the key checked. Any refusal is fatal.
            import bind_auth_guard
            key, why = bind_auth_guard.read_key_file_checked(path)
            if why:
                print(f"graph-router: ERROR: {why}; refusing to listen on a non-loopback address", file=sys.stderr)
                return 2
        print(f"graph-router: caller auth on ({path}, {familia_auth.fingerprint(key)})", file=sys.stderr)
    try:
        if "gateway_manifest" in cfg:
            return serve_graph_gateway(cfg, key, path)
        srv = make_server(cfg, a.host, a.port, api_key=key)
    except ConfigError as e:
        print(f"graph-router: ERROR: {e}", file=sys.stderr); return 2
    print(f"graph-router: listening on {a.host}:{a.port}", file=sys.stderr)
    try: srv.serve_forever()
    except KeyboardInterrupt: pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
