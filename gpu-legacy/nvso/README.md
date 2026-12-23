# nvso — FreeBSD-first SO domain + soft HVVRAM bookkeeping

Research ABI for the Grok design thread (G84 independent SO domains + zero-copy SSD DMA).

**Soft domain path (ABI 2):** in-kernel domain table — `domain_create` / `map` / `gate` /
`irq_attach` return 0; `nvssd_queue_export` and `nvgpu_dma_post` accept geom/descriptors
into softc summaries (`NVSO_POST_SOFT`). Tile pin/unpin/stats wire OS-pager host pages
for one GPU H2D tile (`NVSO_CAP_TILES`). CUDA still moves bytes. **Does not claim working
hardware SO domains, open SandForce FW, or real GPU↔SSD DMA.**

Design notes: `docs/vvram-ssd/` — [HVVRAM-ARCHITECTURE.md](../../docs/vvram-ssd/HVVRAM-ARCHITECTURE.md),
[FIRMWARE-PLAN.md](../../docs/vvram-ssd/FIRMWARE-PLAN.md),
[DESCRIPTOR-FORMAT.md](../../docs/vvram-ssd/DESCRIPTOR-FORMAT.md),
[G84-BRIDGE.md](../../docs/vvram-ssd/G84-BRIDGE.md), [LAYER.md](../../docs/vvram-ssd/LAYER.md).

Also mirrored under `/workspace/familia-install-notes/vvram-ssd/` when present.

## Layout

| Path | Purpose |
|------|---------|
| `include/nvso.h` | Shared structs / flags (ABI 2) |
| `include/nvso_ioctl.h` | `_IOWR` ioctls + name aliases (numbers stable) |
| `sys/nvso_var.h` | softc + domain / map tables (kernel private) |
| `sys/nvso.c` | newbus + `/dev/nvso0` + soft domain ops |
| `sys/nvso_ssd.c` | `nvssd_queue_export` → soft geom store |
| `sys/nvso_gpu.c` | `nvgpu_dma_post` → soft copyin + summary |
| `sys/nvso_tile.c` | host-page tile pin / unpin / stats |
| `sys/nvso_if.h` | method table |
| `man/man4/nvso.4` | device + ioctls |
| `man/man9/nvso.9` | kernel methods + aliases |
| `man/man1/nvsoctl.1` | nvsoctl |
| `tools/nvsoctl.c` | ABI smoker (`-n`) + soft round-trip including tiles |
| `scripts/build-nvso.sh` | unprivileged tools + kmod build |

## Build and userspace smoke

```sh
# Linux or anywhere with a C compiler. Does not build nvso.ko.
make tools
./tools/nvsoctl -n          # exit 0: ABI and ioctl numbers
./tools/nvsoctl -l          # read-only NVIDIA PCI inventory (Linux / FreeBSD)
sh smoke-userspace.sh       # or: make smoke
```

`nvsoctl -n` prints the ABI and returns before `open`. A missing device without
`-n` exits 2. A round-trip step whose ioctl fails, or whose `status` is
non-zero, exits 3. `-h` exits 0. An unknown option exits 1.

`nvsoctl -l` reads the OS PCI inventory (`/sys/bus/pci/devices` on Linux,
`/sbin/pciconf -l` on FreeBSD) and prints the vendor and device IDs of
functions with NVIDIA vendor ID `0x10de`, plus a count. It prints no bus
address, device name, or subsystem ID. It is static PCI discovery only: it does not bind or load a driver,
open `/dev/nvso0`, call CUDA, or establish that a device is usable. On Linux,
`NVSO_PCI_SYSFS_ROOT` can point at a fixture tree for offline tests.

`make all` is the same userspace build as `make tools`. `depend` is a no-op.
`make -f Makefile.kmod` is the FreeBSD module build. `make kmod` on a host
without `bsd.kmod.mk` prints a skip and exits 0 without producing `nvso.ko`;
that exit is not a module build. The userspace smoke does not run either kmod
target.

The `-Iinclude` path is supplied separately from `CFLAGS`, so a command-line
override such as `make CFLAGS=-O0 tools` keeps the public headers available.

## Evidence

Three different claims stay separate.

**Userspace CI.** `.github/workflows/nvso-userspace-smoke.yml` runs
`smoke-userspace.sh` on pull requests into `development`. It builds
`tools/nvsoctl` with `-Wall -Wextra -Werror`, checks `nvsoctl -n` against the
header ioctl numbers (the FreeBSD `_IOWR` layout for these structs), and
checks client exit codes. The dry-run is run under a preload that aborts if
`open` or `ioctl` is called. The non-dry failure checks use a missing path, or
a regular file whose `ioctl` is answered inside the test process. That is not
a kernel domain, not `/dev/nvso0`, and not a module load.

**FreeBSD build note.** Commit `c3d9834` (2026-10-26,
`docs(nvso): note angel FreeBSD 15.1 nvso.ko build success`) records that
`make -f Makefile.kmod` produced `nvso.ko` on FreeBSD 15.1. The repository
contains that commit message and the paragraph it added. It does not contain
the compiler log or a `kldstat` transcript.

**Live integration still pending.** Loading `nvso.ko`, the presence of
`/dev/nvso0`, and a create→map→gate round-trip against a live softc are not
established by `c3d9834`. Issue #365 says a module was loaded and a domain was
created on a FreeBSD host. The issue body does not name the host, the path, or
the branch, so that report stays unverified. This CI and doc pass does not
complete #365.

**NVIDIA PCI discovery is separate from the NVSO control device.** `sys/nvso.c`
registers a nexus-attached soft control device and creates `/dev/nvso0`; it
does not match or probe NVIDIA PCI functions. `nvsoctl -l` now exposes the
operating system's static PCI inventory without claiming runtime availability.
Issue #365's reported device-node/domain progress and its open draft PR #534
(which changes only `docs/research/swarm-365-galaxy1.md`) do not establish an
NVIDIA probe or usable GPU runtime.

Soft ABI 2 stores domain, map, queue-geometry, and descriptor summaries in the
softc (`NVSO_POST_SOFT` on the DMA post path). SandForce/Vertex2 firmware and
GPU↔SSD DMA are not implemented by that bookkeeping.

## Software track (angel named large model)

Use mmap + swap + spill — see LAYER.md. That path does **not** require `nvso.ko`.

## What the FreeBSD sources return 0 for (soft)

These are the in-tree softc handlers. The userspace CI does not execute them.

| Op | Soft behavior |
|----|---------------|
| `NVSO_DOMAIN_CREATE` | Allocate domain id; store pll/flags |
| `NVSO_MAP` | Record VA/size/flags/nvm_off (no wire) |
| `NVSO_DOMAIN_GATE` | Toggle gated flag |
| `NVSO_IRQ_ATTACH` | Store cookie/hint |
| `NVSSD_QUEUE_EXPORT` | Store geom on domain |
| `NVGPU_DMA_POST` | copyin descs; update `dma_sum`; `soft_flags=NVSO_POST_SOFT` |
| `NVSO_TILE_PIN` | `vm_map_wire` host pages; record tile (no GPU copy) |
| `NVSO_TILE_UNPIN` | unwire one tile or all tiles in the domain |
| `NVSO_TILE_STATS` | live tiles, bytes pinned, pin/unpin counts |

## Bridge

`nvso_gpu.c` is the eventual peer of `gpu-legacy` sm11 descriptor posting on qodesh; see G84-BRIDGE.md.

## Angel kmod notes

**Device node:** `sys/nvso.c` follows the usual nexus singleton pattern (see
`crypto/ossl`, `padlock`): `device_identify` → `BUS_ADD_CHILD`, `attach` →
`make_dev_s` → `/dev/nvso0`. A bare `kldload` of an older module without
identify left no cdev; rebuild, `kldunload nvso`, and `kldload` again. Optional
`hint.nvso.0.disabled=1` skips attachment via `resource_disabled()`.

`Makefile.kmod` lists `device_if.h` `bus_if.h` in `SRCS` so `bsd.kmod.mk` generates them.
Without those entries, compile fails with:

```
sys/bus.h: fatal error: 'device_if.h' file not found
```

Kernel sources (`/usr/src/sys`) and `bsd.kmod.mk` are required on the FreeBSD
build host.

The FreeBSD 15.1 `nvso.ko` result recorded in `c3d9834` is a build note. A
later `kldload` and `nvsoctl` round-trip on that host are live integration,
still pending, and are not part of the userspace smoke above.

