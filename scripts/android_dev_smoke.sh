#!/bin/sh
# Host smoke test for Android dev stack (adbmcp pin + adb + optional zword port). See docs/android-adb-mcp.md.
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
ADB="${ADB_PATH:-}"
if [ -z "$ADB" ]; then
  ADB=$(command -v adb 2>/dev/null || true)
fi
if [ -z "$ADB" ] && [ -x "$HOME/Android/Sdk/platform-tools/adb" ]; then
  ADB="$HOME/Android/Sdk/platform-tools/adb"
fi

ok=0
fail() { echo "FAIL: $*" >&2; ok=1; }

echo "== familia android dev smoke =="
PY="${FAMILIA_PYTHON:-/usr/local/bin/python3.12}"
if ! command -v "$PY" >/dev/null 2>&1; then PY=python3; fi
"$PY" -m pytest -q "$ROOT/tests/test_graph_adbmcp.py" || fail "test_graph_adbmcp.py"

if [ ! -x "$ROOT/scripts/adbmcp-mcp.sh" ]; then
  fail "scripts/adbmcp-mcp.sh not executable (chmod +x)"
fi

if ! command -v node >/dev/null 2>&1; then
  fail "node not on PATH (need >= 20 for adbmcp)"
else
  major=$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)
  [ "$major" -ge 20 ] 2>/dev/null || fail "node $major < 20"
fi

if [ -n "$ADB" ] && [ -x "$ADB" ]; then
  echo "adb: $ADB"
  "$ADB" version | head -1
  echo "devices:"
  "$ADB" devices -l || fail "adb devices"
else
  echo "SKIP: adb not found (set ADB_PATH)"
fi

ZPORT="${ZWORD_MCP_PORT:-8765}"
if command -v curl >/dev/null 2>&1; then
  if curl -fsS -o /dev/null --max-time 1 "http://127.0.0.1:${ZPORT}/" 2>/dev/null; then
    echo "zword: something listening on 127.0.0.1:${ZPORT} (optional)"
  else
    echo "zword: not listening on 127.0.0.1:${ZPORT} (optional; start zword-mcp separately)"
  fi
fi

if command -v npx >/dev/null 2>&1; then
  echo "adbmcp npm pin:"
  npm view @yhuangsh/adbmcp@0.8.0 version 2>/dev/null || fail "npm cannot resolve @yhuangsh/adbmcp@0.8.0"
fi

if [ "$ok" -ne 0 ]; then
  exit 1
fi
echo "PASS: smoke checks"
exit 0