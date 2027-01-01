#!/bin/sh
# List Vulkan llama-server candidates on miryam (GPU auto-select inputs).
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
GRAPH=${GRAPH:-$ROOT/graph.yaml}
PYTHON=${PYTHON:-python3}
exec "$PYTHON" "$ROOT/scripts/miryam_perf_seatbelts.py" probe --graph "$GRAPH"