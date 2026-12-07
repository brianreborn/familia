# Rescued Copilot gpu-legacy snapshots (2026-12-06)

Tarball of in-progress Copilot work dated 2026-12-06 8:51-8:54 AM PT. Paths kept as `.orig`. Secret scan was clean.

These are not patch(1) pre-images of current main. All five files are newer than `origin/main` (268818a, 2026-12-06 1:19 AM PT). Those paths are unchanged on main since #663 (4ebae0d).

## What each file adds versus main

- `gpu-legacy/sm11_shim.c.orig`: caps the async event fence at 5000 ms (`SM11_FENCE_TIMEOUT_MS`). On timeout or event error, returns -1, clears `g_ready` (disables the GPU path), and does not reset `g_pinoff` (pinned staging is not reused).
- `gpu-legacy/README.md.orig`: documents that bound and `SM11_SYNC=1`.
- `tests/test_gpu_legacy.py.orig`: adds `test_async_fence_has_a_bounded_failure_path`. Other tests already match main.
- `gpu-legacy/nvso/tools/nvsoctl.c.orig`: adds read-only `nvsoctl -l` NVIDIA PCI inventory (Linux sysfs, FreeBSD pciconf). Does not bind a driver or claim CUDA/runtime availability. Optional `NVSO_PCI_SYSFS_ROOT` for fixtures.
- `gpu-legacy/nvso/README.md.orig`: documents `-l` and that PCI identity is not a runtime claim. Based on current main (includes the "named large model" heading). Mentions #365 / #534 only to say they do not establish a probe.

## Issue mapping

- Open #665 is the live issue: PCI inventory versus verified runtime, and bounded fallback.
- Closed #627 is the original unbounded fence-spin bug. The earlier hardening at f6db674 (require `cuEventSynchronize`, timer/OpenMP/Makefile tests) is already on main via #663. This archive is later unpublished work; main still has the 64-poll spin and no wall-clock cap.
- Not a match for #622/#678 (Windows DLL / Makefile / fopen), #687 (bmake `override CFLAGS`), or #606 (revert).

No PR. This tree is a snapshot of unfinished work, filed as-is; do not merge it onto main as a substitute for a reviewed patch.
