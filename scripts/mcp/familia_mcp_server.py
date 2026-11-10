#!/usr/bin/env python3
"""familia_mcp_server.py: read-only familia MCP server over stdio (docs/familia-mcp.md).

  python3 scripts/mcp/familia_mcp_server.py            serve MCP on stdin/stdout
  python3 scripts/mcp/familia_mcp_server.py --list     print the tool names and exit

Transport: MCP stdio, one JSON-RPC 2.0 message per line (no embedded newlines).
Methods: initialize, notifications/initialized, ping, tools/list, tools/call.
Tools (all read-only, no shell, no network):
  familia_list_models   model database entries (registry/models, $FAMILIA_MODEL_DB_DIR)
  familia_graph_lookup  graph.yaml nodes/models/options/aliases/runtimes/speculative ($FAMILIA_GRAPH)
  familia_host_status   graph hosts, the nodes placed on each, and local memory/admission state
Host connection fields (addr, user, port, local_names) and secret-shaped keys are never returned.
Stdlib only; logs go to stderr so stdout carries only protocol messages.
"""
import glob
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
sys.path.insert(0, SCRIPTS)
import config_paths  # noqa: E402
import familia_yaml  # noqa: E402
import node_state  # noqa: E402

SERVER_NAME = "familia"
SERVER_VERSION = "0.3.0-dev"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")   # newest first
GRAPH_SECTIONS = ("nodes", "models", "options", "aliases", "runtimes", "speculative")
HOST_PRIVATE = {"addr", "user", "port", "local_names", "ssh", "ssh_key", "identity_file"}
SECRET_KEY = re.compile(r"(^|[_-])(api[_-]?key|keys?|tokens?|secrets?|passw(or)?d|auth(orization)?|bearer|cookies?|credentials?)([_-]|$)", re.IGNORECASE)
SECRET_OK = {"max_tokens", "tokens"}   # graph keys that only look secret-shaped
MODEL_FIELDS = ("id", "repo", "file", "quant", "arch", "bytes", "roles", "ctx", "native_ctx", "license")
MAX_LIMIT = 200

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


class ToolError(Exception):
    """Reported to the client as a tool result with isError: true (not a protocol error)."""


def log(msg):
    print("familia-mcp: " + msg, file=sys.stderr, flush=True)


# ---- data access (read-only) -------------------------------------------------------------

def load_graph():
    return familia_yaml.load(config_paths.graph_path()) or {}


def scrub(obj, drop=()):
    """Copy obj without secret-shaped keys (and without `drop` keys at the top level)."""
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()
                if k not in drop and (k in SECRET_OK or not SECRET_KEY.search(str(k)))}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def _int_arg(args, name, default, lo, hi):
    v = args.get(name, default)
    if isinstance(v, bool) or not isinstance(v, int):
        raise ToolError(f"{name} must be an integer")
    if not lo <= v <= hi:
        raise ToolError(f"{name} must be between {lo} and {hi}")
    return v


def _str_arg(args, name, required=False):
    v = args.get(name)
    if v is None:
        if required:
            raise ToolError(f"{name} is required")
        return None
    if not isinstance(v, str):
        raise ToolError(f"{name} must be a string")
    return v


def list_models(args):
    query = (_str_arg(args, "query") or "").lower()
    role = _str_arg(args, "role")
    limit = _int_arg(args, "limit", 50, 1, MAX_LIMIT)
    out, total = [], 0
    for p in sorted(glob.glob(os.path.join(config_paths.model_db_dir(), "*.json"))):
        try:
            with open(p, encoding="utf-8") as f:
                e = json.load(f)
        except (OSError, ValueError) as ex:
            log(f"skip {os.path.basename(p)}: {ex}")
            continue
        if query and query not in " ".join(str(e.get(k, "")) for k in ("id", "repo", "file")).lower():
            continue
        if role and role not in (e.get("roles") or []):
            continue
        total += 1
        if len(out) < limit:
            row = {k: e.get(k) for k in MODEL_FIELDS if k in e}
            if isinstance(row.get("license"), dict):
                row["license"] = row["license"].get("id") or row["license"].get("name")
            out.append(row)
    return {"total": total, "returned": len(out), "models": out}


def graph_lookup(args):
    section = _str_arg(args, "section", required=True)
    if section not in GRAPH_SECTIONS:
        raise ToolError(f"section must be one of {', '.join(GRAPH_SECTIONS)}")
    name = _str_arg(args, "name")
    items = load_graph().get(section) or {}
    if name is None:
        names = []
        for n, v in items.items():
            row = {"name": n}
            if isinstance(v, dict):
                for k in ("status", "host", "role", "model", "node"):
                    if k in v and not isinstance(v[k], (dict, list)):
                        row[k] = v[k]
            names.append(row)
        return {"section": section, "count": len(names), "entries": names}
    if name not in items:
        raise ToolError(f"no {section} entry named {name!r}")
    return {"section": section, "name": name, "entry": scrub(items[name])}


def _meminfo():
    vals = {}
    try:
        with open("/proc/meminfo", encoding="ascii", errors="ignore") as f:
            for line in f:
                k, _, rest = line.partition(":")
                if k in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
                    vals[k] = int(rest.split()[0]) // 1024
    except OSError:
        return None
    return {"mem_total_mib": vals.get("MemTotal"), "mem_available_mib": vals.get("MemAvailable"),
            "swap_total_mib": vals.get("SwapTotal"), "swap_free_mib": vals.get("SwapFree")}


def _admission():
    """Read the launch admission ledger without locking or rewriting it (launch_status.py owns writes)."""
    try:
        import launch_status
        path = launch_status.LEDGER
    except Exception as ex:  # noqa: BLE001 - runtime dir checks may refuse; report, do not fail
        return {"available": False, "reason": str(ex)[:200]}
    try:
        with open(path, encoding="utf-8") as f:
            led = json.load(f)
    except FileNotFoundError:
        return {"available": True, "reservations": 0, "reserved_mib": 0}
    except (OSError, ValueError) as ex:
        return {"available": False, "reason": type(ex).__name__}
    live = {p: r for p, r in led.items() if str(p).isdigit() and os.path.exists(f"/proc/{p}")}
    return {"available": True, "reservations": len(live),
            "reserved_mib": sum(int((r or {}).get("mib", 0)) for r in live.values()),
            "tags": sorted({str((r or {}).get("tag", "")) for r in live.values()} - {""})}


def local_host(graph):
    try:
        import hostname_pin
        cand = hostname_pin.resolve_candidate()
    except Exception:  # noqa: BLE001
        import socket
        cand = socket.gethostname().split(".", 1)[0]
    hosts = graph.get("hosts") or {}
    if cand in hosts:
        return cand
    for h, v in hosts.items():
        if cand in ((v or {}).get("local_names") or []):
            return h
    return None


def _nodes_on(graph, host):
    out = []
    for n, nd in sorted((graph.get("nodes") or {}).items()):
        if isinstance(nd, dict) and nd.get("host") == host:
            out.append({"name": n, "status": nd.get("status"), "role": nd.get("role"),
                        "model": nd.get("model"), "port": nd.get("port")})
    return out


def host_status(args):
    graph = load_graph()
    hosts = graph.get("hosts") or {}
    here = local_host(graph)
    host = _str_arg(args, "host")
    if host is None:
        rows = []
        for h, v in hosts.items():
            v = v or {}
            nodes = _nodes_on(graph, h)
            rows.append({"host": h, "kind": v.get("kind"), "os": v.get("os"), "threads": v.get("threads"),
                         "ram_mib": v.get("ram_mib"), "local": h == here,
                         "active_nodes": sum(1 for x in nodes if x["status"] == "active"), "nodes": len(nodes)})
        return {"local_host": here, "count": len(rows), "hosts": rows}
    if host not in hosts:
        raise ToolError(f"no host named {host!r} in the graph")
    nodes = _nodes_on(graph, host)
    out = {"host": host, "local": host == here, "graph": scrub(hosts[host] or {}, drop=HOST_PRIVATE),
           "nodes": nodes, "active_nodes": node_state.local_active(graph, host)}
    if host == here:
        out["memory"] = _meminfo()
        out["admission"] = _admission()
    return out


TOOLS = {
    "familia_list_models": (list_models, {
        "description": "List familia model database entries (registry/models). Read-only.",
        "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
            "query": {"type": "string", "description": "substring of id, repo or file (case-insensitive)"},
            "role": {"type": "string", "description": "only entries whose roles include this"},
            "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIMIT, "default": 50}}}}),
    "familia_graph_lookup": (graph_lookup, {
        "description": "List names in a graph.yaml section, or return one entry. Read-only; secrets are dropped.",
        "inputSchema": {"type": "object", "additionalProperties": False, "required": ["section"], "properties": {
            "section": {"type": "string", "enum": list(GRAPH_SECTIONS)},
            "name": {"type": "string", "description": "entry name; omit to list the section"}}}}),
    "familia_host_status": (host_status, {
        "description": "Graph hosts and their nodes; for this machine also memory and launch admission. "
                       "Read-only; no SSH, no connection details.",
        "inputSchema": {"type": "object", "additionalProperties": False, "properties": {
            "host": {"type": "string", "description": "graph host id; omit to list every host"}}}}),
}


# ---- JSON-RPC / MCP ----------------------------------------------------------------------

class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def tool_list():
    return [dict(name=n, **spec) for n, (_, spec) in TOOLS.items()]


def call_tool(params):
    name = params.get("name")
    args = params.get("arguments") or {}
    if name not in TOOLS:
        raise RpcError(INVALID_PARAMS, f"unknown tool: {name!r}")
    if not isinstance(args, dict):
        raise RpcError(INVALID_PARAMS, "arguments must be an object")
    fn, spec = TOOLS[name]
    allowed = set(spec["inputSchema"]["properties"])
    extra = sorted(set(args) - allowed)
    try:
        if extra:
            raise ToolError(f"unknown argument(s): {', '.join(extra)}")
        data = fn(args)
    except ToolError as ex:
        return {"content": [{"type": "text", "text": str(ex)}], "isError": True}
    text = json.dumps(data, sort_keys=True, ensure_ascii=True, default=str)
    return {"content": [{"type": "text", "text": text}], "structuredContent": data, "isError": False}


def handle(msg):
    method, params = msg.get("method"), msg.get("params")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise RpcError(INVALID_PARAMS, "params must be an object")
    if method == "initialize":
        want = params.get("protocolVersion")
        ver = want if want in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return {"protocolVersion": ver, "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                "instructions": "Read-only familia graph, model database and host status tools."}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": tool_list()}
    if method == "tools/call":
        return call_tool(params)
    raise RpcError(METHOD_NOT_FOUND, f"method not found: {method}")


def respond(line):
    """One input line -> one response dict, or None for notifications/blank lines."""
    line = line.strip()
    if not line:
        return None
    try:
        msg = json.loads(line)
    except ValueError:
        return {"jsonrpc": "2.0", "id": None, "error": {"code": PARSE_ERROR, "message": "parse error"}}
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        mid = msg.get("id") if isinstance(msg, dict) else None
        if isinstance(msg, dict) and "method" not in msg:
            return None   # a response from the client (we send no requests); ignore
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": INVALID_REQUEST, "message": "invalid request"}}
    if "id" not in msg:
        return None   # notification (notifications/initialized, cancelled, ...)
    try:
        return {"jsonrpc": "2.0", "id": msg["id"], "result": handle(msg)}
    except RpcError as ex:
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": ex.code, "message": ex.message}}
    except Exception as ex:  # noqa: BLE001 - never let one request kill the server
        log(f"internal error in {msg.get('method')}: {type(ex).__name__}: {ex}")
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": INTERNAL_ERROR, "message": "internal error"}}


def serve(stdin=None, stdout=None):
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    for line in stdin:
        out = respond(line)
        if out is not None:
            stdout.write(json.dumps(out, ensure_ascii=True, default=str) + "\n")
            stdout.flush()
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    if argv == ["--list"]:
        print("\n".join(TOOLS))
        return 0
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return serve()


if __name__ == "__main__":
    sys.exit(main())
