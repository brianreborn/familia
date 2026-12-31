#!/bin/sh
# Redeemable once, by hand. Never put the link in a browser launch command.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
source_dir=${FAMILIA_HERMES_DIR:-"$here/../../hermes-agent"}
py=${FAMILIA_HERMES_WEBAPP_PYTHON:-}
if [ -z "$py" ]; then
    if [ ! -s "$source_dir/.build/familia-python" ]; then
        printf '%s\n' 'Hermes Webapp is not installed. Run scripts/install_graph_hermes.sh with the Hermes source directory.' >&2
        exit 1
    fi
    IFS= read -r py < "$source_dir/.build/familia-python"
fi
exec "$py" "$here/graph_hermes.py" --link "${1:-18080}" "$source_dir"
