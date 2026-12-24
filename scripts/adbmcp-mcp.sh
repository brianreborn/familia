#!/bin/sh
# Stdio MCP entrypoint for graph agents.*.mcp.adb (docs/android-adb-mcp.md).
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
PIN=$(sed -n 's/.*"version": *"\([^"]*\)".*/\1/p' "$ROOT/mcp-servers/catalog.json" | head -1)
PKG="@yhuangsh/adbmcp"
VER="${FAMILIA_ADBMCP_VERSION:-${PIN:-0.8.0}}"
if command -v npx >/dev/null 2>&1; then
  exec npx -y "${PKG}@${VER}"
fi
if command -v npm >/dev/null 2>&1; then
  exec npm exec -y --package="${PKG}@${VER}" -- adbmcp
fi
echo "adbmcp-mcp: need Node.js npx (Node >= 20) on PATH" >&2
exit 127