
## 2026-11-02: Agent tool sets missing at startup (recurring)

Signed: Other Grok Bot ASSIST

Symptom: agents launch, but MCP tools (GitHub etc.) are missing, with no error.

Root causes in `scripts/hermes_harness.py` (main @ 5da1d33):
1. `strip_secrets` dropped every secret-named key from the inherited `~/.hermes/config.yaml`,
   including `${VAR}` placeholders like `Authorization: Bearer ${TOKEN}` or `env: {GITHUB_TOKEN: ${GITHUB_TOKEN}}`.
   Those are not secrets. The MCP server still started, but unauthenticated, so it listed no tools. Nothing was logged.
2. The lean profile (every phone or host under 8 GiB, which is all current agents) rebuilt `platform_toolsets.cli`
   keeping only `mcp-*` for graph-declared servers. User-level MCP servers were configured but their toolset was off.
3. No startup preflight. An unset `env_from` variable, or a stripped key, gave a silently empty tool set.
4. Routing: the tool-routing work (`swarm/hermes/tool-routing` 45e5706, PR #251 `escalation_proxy` forward) is not on main.
   On main, no agent has `tool_route`/`tool_policy`, and `pentest-ops` gets the same terminal/file tools as `hermes`.

Fix (branch `fix/startup-toolsets`): keep `${VAR}` refs, keep every configured `mcp-*` toolset in lean,
print a `TOOLS WARNING` per MCP problem at render (names only, never values), and with `FAMILIA_STRICT_TOOLS=1`, refuse to launch.
Tests: `tests/test_startup_toolsets.py`.
Rule: never drop config silently. If something would lose tools, say so at startup.
