# MCP servers for Hermes agents (graph.yaml `agents.<a>.mcp`)

```yaml
agents:
  hermes:
    mcp:
      github:
        command: github-mcp-server
        args: [stdio]
        env_from: [GITHUB_PERSONAL_ACCESS_TOKEN]   # names only; never values
      web:
        url: https://mcp.example/sse
        headers_from: {Authorization: WEB_MCP_TOKEN} # -> "Bearer ${WEB_MCP_TOKEN}"
```

- `scripts/hermes_harness.py` renders these into `HERMES_HOME/config.yaml` `mcp_servers`
  as `${VAR}` refs; hermes-agent interpolates them at load (`tools/mcp_tool_config.py`).
  No secret value is written to disk. The user's `~/.hermes` mcp_servers still have
  secret-looking keys stripped; a graph entry with the same name replaces it.
- Only the declared variables reach MCP subprocesses (hermes builds a filtered env plus
  the entry's `env`), so `env_from` is the allowlist.
- Lean prompt profile keeps `mcp-<name>` toolsets for declared servers.
- Literal `env:` / `headers:` are rejected by the validator.
- Proof test: `tests/test_hermes_mcp.py::test_hermes_agent_loads_rendered_mcp` (runs against
  installed hermes-agent, or `FAMILIA_HERMES_TEST_PY` + `FAMILIA_HERMES_SRC`).

## Server Tools bridge (`agents.<a>.server_tools_mcp`)

llama-server's Server Tools (`--tools`, REST `GET`/`POST /tools`) are not MCP, and Hermes only
takes tools over MCP. Set `agents.<a>.server_tools_mcp: true` and the render adds one stdio MCP
server, `server_tools` (`scripts/server_tools_mcp.py`, stdlib only), that lists and forwards the
routed node's server tools.

- Opt-in per agent; off by default. No `server_tools` widening: the bridge exposes exactly the
  node's `tool_policy` grant (the loopback read-only default, a `server_tools` list, or `all`).
- Only for a route to a node bound to loopback on the agent's own host, with a non-empty grant.
  Route mode none (tool-free nodes, `server_tools` opt-out, off-loopback without a grant) renders
  no bridge, and the bridge itself refuses a non-loopback host.
- The rendered entry carries the instance key file PATH of the node's own port, never the key.
  The bridge reads the file on each call; the key is not written to config or logs.
- The model cannot set `resp_type`, `cwd` or `runtime`; those params are dropped.
- Lean prompt profile keeps the `mcp-server_tools` toolset like any declared server.
- Tests: `tests/test_server_tools_mcp.py`.
