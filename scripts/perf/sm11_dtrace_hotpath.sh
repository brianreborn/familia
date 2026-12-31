#!/bin/sh
# Drive one short chat completion while DTrace aggregates SM11 hot paths.
# No rebuild; attach to a running llama-server PID (wrapper child, not shell).
set -e
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
PY="${PY:-/home/green/.pyenv/versions/3.11.15/bin/python3.11}"
export PORT="${PORT:-18510}"
PID="${1:-}"
DURATION="${DURATION:-25}"
OUT="${OUT:-/tmp/sm11-profile/dtrace-hotpath-$(date -u +%Y%m%dT%H%M%S).txt}"

if [ -z "$PID" ]; then
	echo "usage: $0 LLAMA_SERVER_PID [OUT=file]" >&2
	exit 1
fi

mkdir -p "$(dirname "$OUT")"
echo "pid=$PID port=$PORT duration=${DURATION}s -> $OUT"

(
	sleep 2
	ROOT="$ROOT" PORT="$PORT" "$PY" - <<'PY'
import json
import os
import sys
import urllib.request
from pathlib import Path

root = Path(os.environ["ROOT"])
sys.path.insert(0, str(root / "scripts"))
import familia_auth  # noqa: E402

port = os.environ.get("PORT", "18510")
body = {
    "messages": [
        {
            "role": "user",
            "content": "Write a Python function roman_to_int(s) with a docstring. Code only.",
        }
    ],
    "max_tokens": 96,
    "temperature": 0,
    "stream": False,
}
headers = {"Content-Type": "application/json", **familia_auth.auth_headers()}
req = urllib.request.Request(
    f"http://127.0.0.1:{port}/v1/chat/completions",
    data=json.dumps(body).encode(),
    headers=headers,
    method="POST",
)
with urllib.request.urlopen(req, timeout=120) as r:
    data = json.loads(r.read())
tok = data.get("usage", {}).get("completion_tokens", "?")
print(f"completion_tokens={tok}")
PY
) &
DRIVE=$!

DUR="${DURATION:-20}"
DTMP="$(mktemp /tmp/sm11-dtrace.XXXXXX.d)"
sed "s/__DURATION_SEC__/${DUR}/g" "$ROOT/scripts/perf/sm11_dtrace_hotpath.d" >"$DTMP"
dtrace -s "$DTMP" -p "$PID" >"$OUT" 2>&1 || true
rm -f "$DTMP"
wait "$DRIVE" || true

echo "wrote $OUT"
tail -40 "$OUT"