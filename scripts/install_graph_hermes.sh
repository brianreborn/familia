#!/bin/sh
# Install the pinned Hermes browser renderer and select its server interpreter.
# Private runtimes live under FAMILIA_HERMES_PREFIX/runtime; system runtimes are unchanged.
set -eu
umask 077
self_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
cd "${1:?usage: install_graph_hermes.sh HERMES_SOURCE_DIR}"
test -f gateway/webapp_listener.py
test -f apps/desktop/scripts/build-webapp.mjs
mkdir -p .build

prefix=${FAMILIA_HERMES_PREFIX:-${INSTALL_PREFIX:-${FAMILIA_PREFIX:-}}}
if [ -z "$prefix" ]; then
    case "$(pwd)" in
        */src/hermes-agent) prefix=$(CDPATH='' cd ../.. && pwd) ;;
        *)
            repo_dir=$(CDPATH='' cd -- "$self_dir/.." && pwd)
            case "$repo_dir" in
                */src/familia) prefix=$(CDPATH='' cd -- "$repo_dir/../.." && pwd) ;;
                *) prefix=$repo_dir ;;
            esac ;;
    esac
fi
case "$prefix" in /*) ;; *) prefix=$(CDPATH='' cd -- "$prefix" && pwd) ;; esac

say() { printf 'hermes-webapp: %s\n' "$*" >&2; }
work=
cleanup() { [ -z "$work" ] || rm -rf -- "$work"; }
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
work=$(mktemp -d "${TMPDIR:-/tmp}/familia-hermes.XXXXXX")

# Hermes source releases only declare core dependencies to pip on Python
# 3.14. On FreeBSD the port supplies these, including native SQLite and
# pydantic modules, for a specific Python that may differ from python3.
probe='import sqlite3, fastapi, uvicorn, websockets, openai, httpx, ruamel.yaml, yaml, croniter, psutil, dotenv, multipart'
usable() {
    [ -n "$1" ] && command -v "$1" >/dev/null 2>&1 && "$1" -c "$probe" >/dev/null 2>&1
}

private_py="$(pwd)/.build/familia-venv/bin/python"
runtime=
recorded=
if [ -s .build/familia-python ]; then IFS= read -r recorded < .build/familia-python || true; fi
head_commit=
if [ -d .git ] || [ -f .git ]; then
    head_commit=$(git rev-parse HEAD 2>/dev/null || true)
fi
recorded_commit=
if [ -s .build/familia-hermes-commit ]; then IFS= read -r recorded_commit < .build/familia-hermes-commit || true; fi
# A venv built for another Hermes commit can still import the old modules.
# Rebuild the Familia-managed environment when the checkout moved.
stale_env=0
if [ -n "$head_commit" ] && [ "$recorded_commit" != "$head_commit" ]; then
    stale_env=1
fi
if [ "$stale_env" = 0 ]; then
    for py in "${FAMILIA_HERMES_WEBAPP_PYTHON:-}" "$private_py" "$recorded" venv/bin/python; do
        [ -n "$py" ] || continue
        if usable "$py"; then runtime=$py; break; fi
    done
fi
# FreeBSD uses packages supplied by its ports; keep accepting a prepared system Python there.
if [ -z "$runtime" ] && { [ "$(uname -s)" = FreeBSD ] || [ ! -f uv.lock ]; }; then
    for py in python3.14 python3.15 python3; do
        if usable "$py"; then runtime=$py; break; fi
    done
fi

find_uv() {
    if [ -x "$prefix/runtime/hermes-uv/bin/uv" ]; then
        uv_bin="$prefix/runtime/hermes-uv/bin/uv"
    elif command -v uv >/dev/null 2>&1; then
        uv_bin=$(command -v uv)
    elif command -v python3 >/dev/null 2>&1; then
        say "installing private uv into $prefix/runtime/hermes-uv"
        mkdir -p "$prefix/runtime" || return 1
        python3 -m venv "$prefix/runtime/hermes-uv" >&2 || return 1
        "$prefix/runtime/hermes-uv/bin/python" -m pip install --disable-pip-version-check uv >&2 || return 1
        uv_bin="$prefix/runtime/hermes-uv/bin/uv"
    else
        return 1
    fi
}

# Fallback for hosts where uv cannot be installed but Python 3.14 is present.
export_lock() {
    "$private_py" - "$work/requirements.txt" <<'PY'
import sys, tomllib

with open("uv.lock", "rb") as f:
    lock = tomllib.load(f)
packages = {}
for p in lock["package"]:
    packages.setdefault(p["name"], []).append(p)
root = next((p for p in lock["package"] if p["name"] == "hermes-agent"), None)
if root is None:
    raise SystemExit("uv.lock does not contain hermes-agent")

def combine(a, b):
    if not a: return b
    if not b or a == b: return a
    return f"({a}) and ({b})"

queue = [(d, "") for d in root.get("dependencies", [])]
seen = set()
lines = set()
while queue:
    dep, parent = queue.pop()
    marker = combine(parent, dep.get("marker", ""))
    matches = packages.get(dep["name"], [])
    if dep.get("version"):
        matches = [p for p in matches if p.get("version") == dep["version"]]
    if dep.get("source"):
        matches = [p for p in matches if p.get("source") == dep["source"]]
    for p in matches:
        name, version = p["name"], p.get("version", "")
        source = p.get("source", {})
        if "registry" in source:
            req = f"{name}=={version}"
        elif "git" in source:
            req = f"{name} @ git+{source['git']}"
        else:
            continue
        lines.add(req + (f" ; {marker}" if marker else ""))
        key = (name, version, marker, "")
        if key not in seen:
            seen.add(key)
            queue.extend((d, marker) for d in p.get("dependencies", []))
        for extra in dep.get("extra", []):
            ek = (name, version, marker, extra)
            if ek not in seen:
                seen.add(ek)
                queue.extend((d, marker) for d in p.get("optional-dependencies", {}).get(extra, []))
with open(sys.argv[1], "w", encoding="utf-8") as f:
    for line in sorted(lines):
        f.write(line + "\n")
PY
}

if [ -z "$runtime" ]; then
    uv_bin=
    find_uv || uv_bin=
    extras='fastapi uvicorn websockets openai httpx ruamel.yaml PyYAML croniter psutil python-dotenv python-multipart'
    if [ -n "$uv_bin" ]; then
        if [ ! -x "$private_py" ]; then
            say "creating private Python 3.14 environment"
            UV_PYTHON_INSTALL_DIR="${UV_PYTHON_INSTALL_DIR:-$prefix/runtime/hermes-python}" \
                "$uv_bin" venv --python 3.14 .build/familia-venv >&2
        fi
        UV_LINK_MODE=copy
        export UV_LINK_MODE
        if [ -f uv.lock ]; then
            say "installing locked Hermes dependencies"
            "$uv_bin" export --frozen --no-dev --no-emit-project --no-hashes --no-header --no-annotate -o "$work/requirements.txt" >/dev/null
            "$uv_bin" pip install --python "$private_py" -r "$work/requirements.txt" >&2
        else
            "$uv_bin" pip install --python "$private_py" --editable . PyYAML >&2
        fi
        if ! usable "$private_py"; then
            # shellcheck disable=SC2086
            "$uv_bin" pip install --python "$private_py" $extras >&2
        fi
    else
        if ! command -v python3.14 >/dev/null 2>&1; then
            say "Hermes Webapp requires Python 3.14, uv, or a prepared Hermes Python (FAMILIA_HERMES_WEBAPP_PYTHON)"
            exit 1
        fi
        [ -x "$private_py" ] || python3.14 -m venv .build/familia-venv
        if [ -f uv.lock ]; then
            export_lock
            "$private_py" -m pip install --disable-pip-version-check -r "$work/requirements.txt" >&2
        else
            "$private_py" -m pip install --disable-pip-version-check --editable . PyYAML >&2
        fi
        if ! usable "$private_py"; then
            # shellcheck disable=SC2086
            "$private_py" -m pip install --disable-pip-version-check $extras >&2
        fi
    fi
    runtime=$private_py
    "$runtime" -c "$probe"
fi
if [ -n "$head_commit" ]; then
    printf '%s\n' "$head_commit" > .build/familia-hermes-commit
fi

node_ok() {
    command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 &&
        node -e '
const fs = require("fs");
let range = "";
try { range = JSON.parse(fs.readFileSync("package.json", "utf8")).engines?.node || ""; } catch {}
const m = /^>=\s*(\d+)(\.\d+)?(\.\d+)?$/.exec(range.trim());
const min = m ? Number(m[1]) : 26;
const current = Number(process.versions.node.split(".")[0]);
process.exit(!range || current >= min ? 0 : 1);
' >/dev/null 2>&1
}

private_node="$prefix/runtime/node26"
if ! node_ok; then
    if [ -x "$private_node/bin/node" ] && [ -x "$private_node/bin/npm" ]; then
        PATH="$private_node/bin:$PATH"
        export PATH
    fi
fi

pnpm_version_of() {
    "$1" --version 2>/dev/null | tr -d '\r' | awk 'NF { print; exit }'
}

ensure_pnpm() {
    [ -f pnpm-lock.yaml ] || return 0
    pinned=
    if [ -f pm/lock.json ]; then
        pinned=$("$runtime" -c 'import json; print(json.load(open("pm/lock.json")).get("packages", {}).get("pnpm", {}).get("version", ""))' 2>/dev/null || true)
    fi
    if command -v pnpm >/dev/null 2>&1; then
        have=$(pnpm_version_of pnpm || true)
        if [ -z "$pinned" ] || [ "$have" = "$pinned" ]; then
            return 0
        fi
    fi
    [ -n "$pinned" ] || { say "pnpm is required to build Hermes Webapp"; exit 1; }
    case "$(uname -s)" in
        Linux) pos=linux ;;
        Darwin) pos=darwin ;;
        *) say "no pnpm download for $(uname -s)"; exit 1 ;;
    esac
    case "$(uname -m)" in
        x86_64|amd64) parch=x64 ;;
        aarch64|arm64) parch=arm64 ;;
        *) say "no pnpm download for $(uname -m)"; exit 1 ;;
    esac
    pnpm_dir="$prefix/runtime/hermes-pnpm"
    if [ -x "$pnpm_dir/pnpm" ] && [ "$(pnpm_version_of "$pnpm_dir/pnpm" || true)" = "$pinned" ]; then
        PATH="$pnpm_dir:$PATH"
        export PATH
        return 0
    fi
    expected=$("$runtime" - "$pos-$parch" <<'PY'
import json, sys
data = json.load(open("pm/lock.json"))
arts = data.get("packages", {}).get("pnpm", {}).get("artifacts", {}).get(sys.argv[1], [])
for art in arts:
    url = art.get("url", "")
    if "/@pnpm/exe." in url and art.get("sha256"):
        print(art["sha256"])
        break
PY
)
    [ -n "$expected" ] || { say "pm/lock.json has no pnpm checksum for $pos-$parch"; exit 1; }
    url="https://registry.npmjs.org/@pnpm/exe.$pos-$parch/-/exe.$pos-$parch-$pinned.tgz"
    say "installing private pnpm $pinned into $pnpm_dir"
    curl -fsSL --retry 3 "$url" -o "$work/pnpm.tgz"
    "$runtime" - "$work/pnpm.tgz" "$expected" <<'PY'
import hashlib, sys
h = hashlib.sha256()
with open(sys.argv[1], "rb") as f:
    for chunk in iter(lambda: f.read(1024 * 1024), b""):
        h.update(chunk)
if h.hexdigest() != sys.argv[2]:
    raise SystemExit("pnpm archive checksum mismatch")
PY
    rm -rf -- "$work/pnpm" "$pnpm_dir"
    mkdir -p "$work/pnpm" "$pnpm_dir"
    tar -xzf "$work/pnpm.tgz" -C "$work/pnpm"
    bin=$(find "$work/pnpm" -type f -name pnpm | head -n 1)
    [ -n "$bin" ] || { say "pnpm archive did not contain pnpm"; exit 1; }
    cp "$bin" "$pnpm_dir/pnpm"
    chmod 755 "$pnpm_dir/pnpm"
    PATH="$pnpm_dir:$PATH"
    export PATH
    [ "$(pnpm_version_of pnpm || true)" = "$pinned" ] || { say "private pnpm is not $pinned"; exit 1; }
}

# The upstream builder uses npm ci in its own private workspace, skipping
# Electron and node-pty install scripts. Its output is dist-webapp, not web/dist.
current=0
if command -v node >/dev/null 2>&1 && [ -s apps/desktop/dist-webapp/index.html ]; then
    if node --input-type=module -e '
        import { productCurrent } from "./scripts/build/freshness.mjs"
        process.exitCode = productCurrent({source: process.cwd(), product: "webapp",
            out: "apps/desktop/dist-webapp"}) ? 0 : 1
    '; then current=1; fi
fi

if [ "$current" != 1 ]; then
    if ! node_ok; then
        case "$(uname -s)" in
            Linux) nos=linux ;;
            Darwin) nos=darwin ;;
            *) say "Node.js 26 or newer is required to build Hermes Webapp"; exit 1 ;;
        esac
        case "$(uname -m)" in
            x86_64|amd64) narch=x64 ;;
            aarch64|arm64) narch=arm64 ;;
            *) say "no Node.js download for $(uname -m)"; exit 1 ;;
        esac
        base=${FAMILIA_NODE_DIST_URL:-https://nodejs.org/dist/latest-v26.x}
        say "installing private Node.js 26 into $private_node"
        curl -fsSL --retry 3 "$base/SHASUMS256.txt" -o "$work/SHASUMS256.txt"
        suffix="-$nos-$narch.tar.gz"
        file=$(awk -v s="$suffix" '$2 ~ /^node-v26\./ && substr($2, length($2)-length(s)+1) == s { print $2; exit }' "$work/SHASUMS256.txt")
        [ -n "$file" ] || { say "Node.js archive not found for $nos-$narch"; exit 1; }
        curl -fsSL --retry 3 "$base/$file" -o "$work/$file"
        "$runtime" - "$work/SHASUMS256.txt" "$work/$file" <<'PY'
import hashlib, os, sys
expected = ""
with open(sys.argv[1], encoding="utf-8") as f:
    for line in f:
        parts = line.split()
        if len(parts) == 2 and parts[1] == os.path.basename(sys.argv[2]):
            expected = parts[0]
h = hashlib.sha256()
with open(sys.argv[2], "rb") as f:
    for chunk in iter(lambda: f.read(1024 * 1024), b""):
        h.update(chunk)
if not expected or h.hexdigest() != expected:
    raise SystemExit("Node.js archive checksum mismatch")
PY
        mkdir -p "$prefix/runtime" "$work/node"
        tar -xzf "$work/$file" -C "$work/node" --strip-components=1
        test -x "$work/node/bin/node"
        rm -rf -- "$private_node"
        if ! mv "$work/node" "$private_node" 2>/dev/null; then
            # TMPDIR may be on another filesystem; mv normally copies across devices itself.
            [ -x "$private_node/bin/node" ] || { mkdir -p "$private_node"; cp -R "$work/node/." "$private_node/"; }
        fi
        PATH="$private_node/bin:$PATH"
        export PATH
        node_ok || { say "private Node.js is not usable"; exit 1; }
    fi
    ensure_pnpm
    node apps/desktop/scripts/build-webapp.mjs >&2
fi
test -s apps/desktop/dist-webapp/index.html
"$runtime" -c 'import sys; print(sys.executable)' > .build/familia-python.tmp.$$
mv .build/familia-python.tmp.$$ .build/familia-python
