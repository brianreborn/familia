#!/bin/sh
# After sudo kldload nvso.ko: build nvsoctl and run device round-trip (+ optional full validate).
# Usage:
#   sudo kldload gpu-legacy/nvso/nvso.ko
#   sh gpu-legacy/scripts/post-kldload.sh
#   sh gpu-legacy/scripts/post-kldload.sh --full   # runs post-reboot-validate.sh
set -eu

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
NVSO=${NVSO:-$ROOT/nvso}
# shellcheck source=/dev/null
. "$(dirname -- "$0")/nvsoctl-bin.sh"

[ -e /dev/nvso0 ] || {
  echo "post-kldload: /dev/nvso0 missing — check nvso_load or kldload nvso.ko" >&2
  exit 1
}

NVSOCTL_BIN=$(ensure_nvsoctl) || {
  echo "post-kldload: nvsoctl missing (install-angel-kmods or make tools)" >&2
  exit 1
}

echo "post-kldload: ABI dry-run (-n)"
"$NVSOCTL_BIN" -n

echo "post-kldload: soft ioctl round-trip"
"$NVSOCTL_BIN" -d /dev/nvso0

case "${1:-}" in
  --full)
    exec sh "$(dirname -- "$0")/post-reboot-validate.sh"
    ;;
esac

echo "post-kldload: OK"