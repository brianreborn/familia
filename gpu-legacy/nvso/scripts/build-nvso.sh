#!/bin/sh
# Unprivileged nvso userspace + optional kmod build. Does not kldload.
set -eu
cd "$(dirname -- "$0")/.."
make tools
./tools/nvsoctl -n
if [ -f /usr/share/mk/bsd.kmod.mk ] && [ -d /usr/src/sys ]; then
  make -f Makefile.kmod
  echo "build-nvso: nvso.ko ready; load later with: sudo kldload $(pwd)/nvso.ko"
else
  echo "build-nvso: kmod skipped (need FreeBSD bsd.kmod.mk and /usr/src/sys)"
fi
