#!/bin/sh
# One-shot on miryam (interactive SSH): NSD on 192.168.4.29:53 + systemd-resolved ~familia.
# Agent/automation cannot sudo; run this yourself on a TTY.
set -eu
ROOT=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
export PATH="${HOME}/.local/bin:${PATH}"
cd "$ROOT"
export FAMILIA_HOSTS_OVERLAY="${FAMILIA_HOSTS_OVERLAY:-$HOME/.config/familia/hosts.local.yaml}"
exec sh install/lib/dns-hub-local.sh --graph graph.yaml --listen 192.168.4.29 "$@"