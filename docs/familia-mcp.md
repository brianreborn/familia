# familia MCP server (read-only tools, 0.3.0 scaffold)

`scripts/mcp/familia_mcp_server.py` is a small [MCP](https://modelcontextprotocol.io) server
that lets an agent read familia's own state: the model database, `graph.yaml`, and host
status. It speaks MCP over stdio (one JSON-RPC 2.0 message per line) and needs only the
Python standard library. It never runs a shell, opens a socket, or writes a file.

| Tool | Reads | Arguments |
|---|---|---|
| `familia_list_models` | `registry/models/*.json` (`$FAMILIA_MODEL_DB_DIR`) | `query` (substring of id/repo/file), `role`, `limit` (1-200, default 50) |
| `familia_graph_lookup` | `graph.yaml` (`$FAMILIA_GRAPH`) sections `nodes`, `models`, `options`, `aliases`, `runtimes`, `speculative` | `section` (required), `name` (omit to list) |
| `familia_host_status` | `graph.yaml` hosts and nodes; on this machine also `/proc/meminfo` and the launch admission ledger (`scripts/launch_status.py`, read without locking or rewriting it) | `host` (omit to list every host) |

The local host is resolved the same way as `start_graph.py`: `$FAMILIA_HOST`, then the
host pin (`scripts/hostname_pin.py`), then the OS hostname or a host's `local_names`.

Never returned: host `addr`, `user`, `port` and `local_names` (those live in the
untracked hosts overlay, see [config/credentials.md](config/credentials.md)), and any key
that looks like a secret (`api_key`, `token`, `password`, `auth`, ...). There is no SSH:
for other hosts the tool reports only what the graph declares. Use `familia-monitor`
for live remote state.

## Try it

```sh
python3 scripts/mcp/familia_mcp_server.py --list
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"sh","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"familia_graph_lookup","arguments":{"section":"nodes"}}}' \
  | python3 scripts/mcp/familia_mcp_server.py
```

## Wire it into a client

llama UI / code-bootstraps: merge `config/mcp-servers.familia.example.json` into that
repo's `config/mcp-servers.json` and replace `@FAMILIA_ROOT@` with the checkout path (the
same pattern as `config/mcp-servers.agent-reach.example.json`, [agent-reach.md](agent-reach.md)).

Hermes: declare it under the agent in `graph.yaml` ([hermes-mcp.md](hermes-mcp.md)). It
needs no `env_from`, since there are no secrets. It is not enabled in the tracked
`graph.yaml`, because every MCP server adds its tool schemas to the fixed prompt (#85):

```yaml
agents:
  hermes:
    mcp:
      familia:
        command: python3
        args: [/path/to/familia/scripts/mcp/familia_mcp_server.py]   # absolute path to your checkout
        enabled: false        # flip to true to try it
```

Guardian, pentest and defender agents still get no tools, MCP included
(`scripts/hermes_harness.py`, [config/pentest-policy.md](config/pentest-policy.md)).

## Protocol notes

- `initialize` echoes the client's `protocolVersion` if it is one of `2025-06-18`,
  `2025-03-26` or `2024-11-05`, and otherwise offers `2025-06-18`. Capabilities: `tools` only.
- Bad tool arguments, an unknown section or a missing name come back as a tool result
  with `isError: true`. An unknown tool or method is a JSON-RPC error (-32602 / -32601),
  and an unparseable line gets -32700 with `id: null`. The server keeps running after any of them.
- Results carry the JSON as text content and as `structuredContent`.
- stdout carries protocol messages only. Diagnostics go to stderr.

Tests: `tests/test_familia_mcp_server.py` drives the server over stdio pipes, against a
temporary graph, model database and ledger, and against the tracked repo files.
