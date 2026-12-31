#!/bin/sh
# Fresh Familia install for Angel with the LFM3 + DFlash2 graph.
# Set INSTALL_PREFIX to choose a new, empty install directory.
set -eu

die() { printf 'reinstall: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = FreeBSD ] || die "this install script targets FreeBSD/Angel"
command -v curl >/dev/null 2>&1 || die "curl is required"
command -v python3 >/dev/null 2>&1 || die "python3 is required"
command -v screen >/dev/null 2>&1 || die "screen is required for the detached graph"

PREFIX=${INSTALL_PREFIX:-"$HOME/familia"}
[ ! -e "$PREFIX" ] || die "$PREFIX already exists; choose a new INSTALL_PREFIX (existing data is preserved)"
TMP=${TMPDIR:-/tmp}/familia-reinstall.$$
umask 077
mkdir "$TMP" || die "cannot create temporary directory: $TMP"
trap 'rm -rf "$TMP"' EXIT HUP INT TERM

URL=${FAMILIA_INSTALL_URL:-https://raw.githubusercontent.com/brianreborn/familia/main/install/unix/install.sh}
curl -fL --retry 3 -o "$TMP/install-unix.sh" "$URL"

# --yes records the user's license acceptance. FreeBSD's installer builds the
# pinned llama.cpp runtime; graph startup fetches every missing model selected
# by the Angel graph, including LFM3 and its DFlash2 draft.
INSTALL_PREFIX="$PREFIX" FAMILIA_HOST=angel FAMILIA_BACKEND=auto FAMILIA_START_GRAPH=yes \
  DETACH_MODE=screen sh "$TMP/install-unix.sh" --yes --no-path

REPO="$PREFIX/src/familia"
[ -f "$REPO/scripts/start_graph.py" ] || die "installer did not create $REPO"
[ -f "$REPO/generated/graph-angel.yaml" ] || die "installer did not generate the Angel graph"

# The router becomes ready only after start_graph.py has loaded and health-checked
# the local graph nodes. Then send one authenticated real completion through it.
python3 - "$REPO" <<'PY'
import json, os, pathlib, sys, time, urllib.error, urllib.request

repo = pathlib.Path(sys.argv[1])
base = pathlib.Path(os.environ.get("XDG_CONFIG_HOME", pathlib.Path.home() / ".config"))
key_file = base / "familia/instances/18080/api-keys"
deadline = time.monotonic() + 300
last_error = "gateway did not become ready"
while time.monotonic() < deadline:
    try:
        with urllib.request.urlopen("http://127.0.0.1:18080/health", timeout=3) as response:
            if response.status == 200:
                break
    except Exception as exc:
        last_error = str(exc)
    time.sleep(2)
else:
    raise SystemExit("reinstall: graph gateway readiness timed out: " + last_error)

if not key_file.is_file():
    raise SystemExit("reinstall: graph gateway API key file is missing: " + str(key_file))
key = next((line.strip() for line in key_file.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")), "")
if not key:
    raise SystemExit("reinstall: graph gateway API key file is empty")
body = {"model": "chat", "messages": [{"role": "user", "content":
        "Reply with exactly: graph ready"}], "max_tokens": 96, "temperature": 0}
request = urllib.request.Request(
    "http://127.0.0.1:18080/v1/chat/completions",
    data=json.dumps(body).encode(),
    headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
)
try:
    with urllib.request.urlopen(request, timeout=180) as response:
        result = json.load(response)
except (OSError, urllib.error.HTTPError) as exc:
    raise SystemExit("reinstall: authenticated graph inference failed: " + str(exc))
content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
if "graph ready" not in content.lower():
    raise SystemExit("reinstall: graph started but inference probe returned no expected text")
print("reinstall: graph ready; authenticated chat probe passed")
PY

printf 'Familia installed and tested. Reattach with: screen -r familia-server\n'
