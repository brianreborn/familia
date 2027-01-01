#!/usr/bin/env python3
"""Stdio MCP bridge for llama-server Server Tools (GET/POST /tools) -> Hermes mcp_servers.

Hermes only takes tools over MCP; llama-server exposes its server tools (read_file,
grep_search, exec_shell_command, ...) as a plain REST endpoint. This adapter lists those
tools and forwards calls. It is stdlib only and is launched by Hermes as a stdio server
(rendered by scripts/hermes_harness.py when agents.<a>.server_tools_mcp is true).

Safety:
  - loopback only: the host must be 127.0.0.0/8, ::1 or localhost, else it refuses to start.
  - the API key is read at call time from the instance key file (a PATH is passed, never the
    value); it is never written to config, stdout, stderr or any log.
  - only tools in --allow (default: none) and only entries of type "server" are exposed; the
    model cannot set resp_type / cwd / runtime (those are runtime-only, not tool params).
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import familia_auth  # noqa: E402
from loopback import is_loopback  # noqa: E402

MAX_BODY = 1 << 20          # 1 MiB cap on any /tools response
TIMEOUT = 90                # exec_shell_command caps at 60 s server side
RUNTIME_ONLY_PARAMS = ("resp_type", "cwd", "runtime")   # set by the runtime, never by the model
PROTOCOL_DEFAULT = "2024-11-05"


class Bridge:
    def __init__(self, host, port, allow, key_file):
        if not is_loopback(host):
            raise SystemExit("server_tools_mcp: refusing non-loopback host")
        self.base = "http://%s:%d/tools" % ("[%s]" % host.strip("[]") if ":" in host else host.strip(), int(port))
        self.allow = allow            # "all" or a set of names
        self.key_file = key_file

    def _headers(self):
        h = {"Content-Type": "application/json"}
        key = familia_auth._read(self.key_file) if self.key_file else ""
        if key:
            h["Authorization"] = "Bearer " + key
        return h

    def _call(self, data=None):
        req = urllib.request.Request(self.base, data=None if data is None else json.dumps(data).encode(),
                                     headers=self._headers(), method="GET" if data is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return json.loads(r.read(MAX_BODY).decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            raise RuntimeError("coder tools endpoint returned HTTP %d" % e.code)   # never echo the body
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise RuntimeError("coder tools endpoint unavailable (%s)" % e.__class__.__name__)

    def permitted(self, name):
        return self.allow == "all" or name in self.allow

    def list_tools(self):
        body = self._call()
        items = body.get("tools") if isinstance(body, dict) else body
        out = []
        for t in items if isinstance(items, list) else []:
            if not isinstance(t, dict) or t.get("type", "server") != "server":
                continue
            fn = (t.get("definition") or {}).get("function") or {}
            name = t.get("tool") or fn.get("name")
            if not isinstance(name, str) or not self.permitted(name):
                continue
            out.append({"name": name, "description": fn.get("description") or t.get("display_name") or name,
                        "inputSchema": fn.get("parameters") or {"type": "object", "properties": {}}})
        return out

    def names(self):
        """Names of the permitted server tools the endpoint lists right now."""
        return {t["name"] for t in self.list_tools()}

    def call_tool(self, name, args):
        if not self.permitted(name) or name not in self.names():
            return {"content": [{"type": "text", "text": "unknown or not permitted tool: %s" % name}], "isError": True}
        params = {k: v for k, v in (args or {}).items() if k not in RUNTIME_ONLY_PARAMS}
        body = self._call({"tool": name, "params": params})
        if isinstance(body, dict) and "plain_text_response" in body:
            return {"content": [{"type": "text", "text": str(body["plain_text_response"])}], "isError": False}
        err = isinstance(body, dict) and "error" in body
        return {"content": [{"type": "text", "text": json.dumps(body)}], "isError": bool(err)}


def handle(b, m):
    meth, p = m.get("method"), m.get("params") or {}
    if meth == "initialize":
        return {"protocolVersion": p.get("protocolVersion", PROTOCOL_DEFAULT), "capabilities": {"tools": {}},
                "serverInfo": {"name": "familia-server-tools", "version": "0.1"}}
    if meth == "ping":
        return {}
    if meth == "tools/list":
        return {"tools": b.list_tools()}
    if meth == "tools/call":
        return b.call_tool(p.get("name"), p.get("arguments"))
    if meth in ("resources/list", "prompts/list"):
        return {meth.split("/")[0]: []}
    raise KeyError(meth)


def serve(b, stdin=sys.stdin, stdout=sys.stdout):
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if not isinstance(m, dict) or "id" not in m:   # notification
            continue
        try:
            out = {"jsonrpc": "2.0", "id": m["id"], "result": handle(b, m)}
        except KeyError as e:
            out = {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "method not found: %s" % e}}
        except RuntimeError as e:
            out = {"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32000, "message": str(e)}}
        stdout.write(json.dumps(out) + "\n")
        stdout.flush()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--allow", default="", help="comma list of tool names, or 'all' (default: none)")
    ap.add_argument("--key-file", default=None, help="path of the instance key file (default: the port's own)")
    a = ap.parse_args(argv)
    allow = "all" if a.allow == "all" else {x for x in a.allow.split(",") if x}
    key_file = a.key_file or familia_auth.instance_key_file(port=a.port)
    serve(Bridge(a.host, a.port, allow, key_file))


if __name__ == "__main__":
    main()
