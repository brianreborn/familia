#!/bin/sh
# Smoke: zword + adbmcp toolchain for IDE local dev (docs/local-dev-zword-adbmcp.md).
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
ok=0
fail() { echo "FAIL: $*" >&2; ok=1; }

echo "== familia local dev smoke (zword + adbmcp) =="

ZWORD_BIN="${ZWORD_MCP_BIN:-${ZWORD_BIN:-}}"
if [ -z "$ZWORD_BIN" ] && [ -x "$HOME/workspace/zword/target/release/zword-mcp" ]; then
  ZWORD_BIN="$HOME/workspace/zword/target/release/zword-mcp"
fi
if [ -n "$ZWORD_BIN" ] && [ -x "$ZWORD_BIN" ]; then
  echo "zword-mcp: $ZWORD_BIN"
else
  echo "SKIP: zword-mcp binary (set ZWORD_MCP_BIN)"
fi

ADB="${ADB_PATH:-}"
if [ -z "$ADB" ]; then ADB=$(command -v adb 2>/dev/null || true); fi
if [ -z "$ADB" ] && [ -x "$HOME/Android/Sdk/platform-tools/adb" ]; then
  ADB="$HOME/Android/Sdk/platform-tools/adb"
fi
if [ -n "$ADB" ] && [ -x "$ADB" ]; then
  echo "adb: $ADB"
  "$ADB" devices -l 2>/dev/null | head -5
else
  echo "SKIP: adb (set ADB_PATH)"
fi

ZPORT="${ZWORD_MCP_PORT:-8765}"
if command -v curl >/dev/null 2>&1; then
  if curl -fsS -o /dev/null --max-time 1 "http://127.0.0.1:${ZPORT}/" 2>/dev/null; then
    echo "zword: listener on 127.0.0.1:${ZPORT}"
  else
    echo "zword: not listening on 127.0.0.1:${ZPORT} (start separately)"
  fi
fi

if command -v npm >/dev/null 2>&1; then
  ver=$(npm view @yhuangsh/adbmcp@0.8.0 version 2>/dev/null || true)
  if [ "$ver" = "0.8.0" ]; then
    echo "adbmcp npm: 0.8.0"
  else
    fail "npm cannot resolve @yhuangsh/adbmcp@0.8.0 (got ${ver:-none})"
  fi
else
  fail "npm not on PATH (need Node >= 20)"
fi

[ -f "$ROOT/mcp-servers/catalog.json" ] || fail "missing mcp-servers/catalog.json"
[ -f "$ROOT/config/mcp-adb.example.json" ] || fail "missing config/mcp-adb.example.json"

[ "$ok" -eq 0 ] || exit 1
echo "PASS"
exit 0