#!/bin/sh
# Install the pinned Hermes browser renderer and select its server interpreter.
set -eu
umask 077
cd "${1:?usage: install_graph_hermes.sh HERMES_SOURCE_DIR}"
test -f gateway/webapp_listener.py
test -f apps/desktop/scripts/build-webapp.mjs
mkdir -p .build

# Hermes source releases only declare core dependencies to pip on Python
# 3.14. On FreeBSD the port supplies these, including native SQLite and
# pydantic modules, for a specific Python that may differ from python3.
probe='import sqlite3, fastapi, uvicorn, websockets, openai, httpx, ruamel.yaml, yaml, croniter, psutil, dotenv, multipart'
runtime=
for py in "${FAMILIA_HERMES_WEBAPP_PYTHON:-}" .build/familia-venv/bin/python venv/bin/python python3.14 python3.15 python3; do
    [ -n "$py" ] || continue
    if command -v "$py" >/dev/null 2>&1 && "$py" -c "$probe" 2>/dev/null; then
        runtime=$py
        break
    fi
done
if [ -z "$runtime" ]; then
    if ! command -v python3.14 >/dev/null 2>&1; then
        printf '%s\n' 'Hermes Webapp requires Python 3.14 or a prepared Hermes Python (FAMILIA_HERMES_WEBAPP_PYTHON).' >&2
        exit 1
    fi
    python3.14 -m venv .build/familia-venv
    runtime=.build/familia-venv/bin/python
    "$runtime" -m pip install --disable-pip-version-check . PyYAML
    "$runtime" -c "$probe"
fi
# The upstream builder uses npm ci in its own private workspace, skipping
# Electron and node-pty install scripts. Its output is dist-webapp, not web/dist.
if ! node --input-type=module -e '
    import { productCurrent } from "./scripts/build/freshness.mjs"
    process.exitCode = productCurrent({source: process.cwd(), product: "webapp",
        out: "apps/desktop/dist-webapp"}) ? 0 : 1
'; then
    node apps/desktop/scripts/build-webapp.mjs
fi
test -s apps/desktop/dist-webapp/index.html
"$runtime" -c 'import sys; print(sys.executable)' > .build/familia-python.tmp.$$
mv .build/familia-python.tmp.$$ .build/familia-python
