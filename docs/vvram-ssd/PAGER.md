# HVVRAM device pager (ggml-sm11 + nvso)

**Policy:** On FreeBSD, weight tiles bound for the G84 arena are **pinned and accounted through `nvso(4)`** (`NVSO_TILE_PIN` / `UNPIN` / `STATS`, plus map/export/post). The OS pager owns mmap, page cache, and swap. CUDA `cuMemcpyHtoD` still moves bytes. Peer DMA is later.

This is **not** the proprietary NVIDIA kernel module. HVVRAM lives in the in-tree research module `gpu-legacy/nvso/` → `/dev/nvso0` (ABI 2).

### Hybrid architecture (angel)

Angel is **FreeBSD-first** for the kernel and operators (`nvso.ko`, mmap pager, serve scripts), but **CUDA userland is Linux/glibc**: NVIDIA’s `libcuda.so` and GGML SM11’s driver-API `dlopen` path run inside **`nv-sglrun`**, with **`libc6-shim`** when glibc symbols are required. Do not call `cuInit` from a plain FreeBSD-linked binary; use `nv_sglrun` from `gpu-legacy/scripts/nv-sglrun-env.sh` (or `scripts/serve.sh`, which sets `FAMILIA_LLAMA_WRAPPER=nv-sglrun`). **Do not** export `LIBC6_SHIM` via host `LD_PRELOAD` — the shim is Linux ELF and loads inside the executor only. Host compat copies live under `/compat/linux/…`; inside the executor, `SM11_LIBCUDA=/usr/lib/libcuda.so.1` is usual.

## Architecture (aligned with [HVVRAM-ARCHITECTURE.md](./HVVRAM-ARCHITECTURE.md))

```mermaid
flowchart TB
  subgraph stage0 [Stage 0 — host]
    GGUF[mmap GGUF on /hvvram]
    LAYER[swap + spill — LAYER.md]
  end
  subgraph stage1 [Stage 1 — nvso soft kmod]
    MAP[nvso_map NVSO_MAP_NVM]
    EXP[nvssd_queue_export geom]
    POST[nvgpu_dma_post descriptors]
  end
  subgraph sm11 [SM11 userspace]
    PAGER[sm11_hvvram stats + prefetch]
    NVCLI[nvso_client.c ioctl path]
    CUDA[cuMemcpyHtoD bounce until PEER DMA]
    PTX[k_q4 / k_matvec on arena]
  end
  GGUF --> MAP
  MAP --> POST
  PAGER --> NVCLI
  NVCLI --> POST
  NVCLI --> CUDA
  CUDA --> PTX
  POST -.->|Stage 3: hardware PEER| PTX
```

| Layer | Role today | Code |
|-------|------------|------|
| Host weights | mmap / page cache | graph `load_mode`, LAYER |
| **nvso** | Domain + NVM map + **DMA post bookkeeping** | `gpu-legacy/nvso/sys/*.c` |
| **nvso_client** | SM11 opens `/dev/nvso0`, posts per-tile H2D descs | `gpu-legacy/nvso_client.c` |
| **sm11_shim** | GPU arena + PTX; calls nvso then CUDA copy on soft path | `wmatvec_staged` |
| Future Stage 3 | Kernel/FW services `NVGPU_DMA_PEER` without host bounce | FIRMWARE-PLAN, DESCRIPTOR-FORMAT |

Reference simulator (no kmod): `gpu-legacy/nvso/tools/nvso_stage2_sim.c` implements map + post semantics against an in-memory LBA store.

## Mapping (hybrid)

An SM11 buffer is not required to be one full `cuMemAlloc`. Mapping is a strategy, not a single hard rule. `SM11_HVVVRAM_MAP` selects the strategy:

| Mode | Rule |
|------|------|
| `hybrid` (default) | Mix mappings. A size-only buffer is device-mapped when it fits free VRAM after `SM11_VRAM_RESERVE_MIB` (default 16); otherwise it is host-backed. `alloc_buffer_n` may split one weight set into a device buffer plus a host-backed HVVRAM buffer. |
| `device` | Every SM11 buffer is a full VRAM mapping, and alloc fails if that mapping does not fit. |
| `host` | Host-back SM11 buffers and stage touched spans. |

Hybrid packing for `alloc_buffer_n`:

1. If the whole tensor set fits the device budget, every tensor may stay on device, including tall row tables.
2. If the set does not fit, tall tables (`ne[1] >= 32768`, at least 1 MiB) go host first. `GET_ROWS` then touches only selected rows, so unused rows stay off the GPU. DFlash2 selector tables are this shape.
3. Remaining tensors pack onto device until the budget is used; overflow host-backs.
4. A device-group `cuMemAlloc` miss falls back to host-backed HVVRAM for that group.

ggml still gives each buffer one base pointer, so mixed placement uses a multi-buffer. The SM11 buffer type stays a device buft; host-backed status is per buffer. Whole-tensor GPU upload is used only when that span fits free VRAM. Larger host tensors stay on the row or tile path.

Host-backed storage is an anonymous `mmap`. Load writes only the tensor bytes that exist. GPU residency is a cache of **touched** spans (`SM11_HVVVRAM_CACHE_MIB`, default 64): a `GET_ROWS` row, a `MUL_MAT` weight that fits, or another op's tensor. Unused pages and rows stay unmapped on the GPU. If a touched span does not fit the cache, that op stages through the arena.

`get_max_size` is `SIZE_MAX` while HVVRAM is enabled, so a 262 MiB draft allocation is not rejected for exceeding 255 MiB VRAM.

DEBUG builds (`NDEBUG` unset) account guard pages and one guard row after each tensor. Those guards are never allocated as usable storage: host mappings `mprotect` them `PROT_NONE`, and device packing counts them against the VRAM budget without `cuMemAlloc`. An overrun then faults or fails a range check instead of silently landing in the next tensor. Release builds omit the guards.

## Mechanism (per touched tile)

1. **Weights stay host- or NVM-mapped** when the buffer is HVVRAM-backed (Stage 0; see [LAYER.md](./LAYER.md)). Device-mapped tensors keep their VRAM pointers.
2. **`nvso_client`** ensures domain + queue export + NVM map (`SM11_NVSO=1` default on FreeBSD).
3. Each staged tile: **`NVSO_TILE_PIN`** wires the host pages, then **`NVGPU_DMA_POST`** records the H2D descriptor.
4. **Soft kmod today:** pin keeps pages resident; DMA post sets `NVSO_POST_SOFT`; **physical copy** is CUDA H2D. Then **`NVSO_TILE_UNPIN`**.
5. PTX runs on the resident span or the GPU arena (`SM11_ARENA_MIB`, default 192). Host-backed `MUL_MAT`, `GET_ROWS`, and the other DFlash2 ops stage only the bytes they touch.
6. **Stream-ahead.** G84 cannot hold LFM3 weights in ~255 MiB. The resident cache keeps spans that fit and are reused. The next host MUL_MAT weight is predicted from graph order and the locked decode sequence, then copied into a one-weight ahead slot (`SM11_STREAM_AHEAD_MIB`, default 16) before that MUL_MAT runs. `SM11_PAGER_PREFETCH` only `__builtin_prefetch`es the next host tile of the same op. Copies remain synchronous `cuMemcpyHtoD`. Disable the predictor with `SM11_STREAM_AHEAD=0`.

Pager counters (stderr on `SM11_PAGER_STATS=1` or `GGML_SM11_PAGER_STATS=1`):

| Field | Meaning |
|-------|---------|
| `blocks_staged` | Tiles staged to GPU arena |
| `bytes_staged` | Bytes copied (CUDA path) |
| `prefetch_hits` | Software prefetch hits |
| `resident_hits` | Touched spans already in the GPU cache |
| `cache_used` | Bytes currently held for touched spans |
| `stall_ms` | Host/SSD wait before copy |
| `ahead_ops` | Predicted weights copied into the ahead slot |
| `ahead_hits` | MUL_MAT used the ahead slot because the resident cache missed |

Kernel soft summaries: `nvso` softc `dma_sum` after each post (see `nvso_gpu.c`).

## Environment

| Variable | Default | Role |
|----------|---------|------|
| `SM11_NVSO` | `1` on FreeBSD, else `0` | Use `/dev/nvso0` ioctl path for tiles |
| `NVSO_DEVICE` | `/dev/nvso0` | nvso control device |
| `NVSO_LBA_COUNT` | large | Exported queue window (bytes/512 LBA geometry) |
| `SM11_HVVVRAM` | `1` | Hybrid HVVRAM mapping and staged ops when a span is not device-resident |
| `SM11_HVVVRAM_MAP` | `hybrid` | `hybrid`, `device`, or `host` |
| `SM11_HVVVRAM_CACHE_MIB` | `64` | GPU cache of touched host spans |
| `SM11_STREAM_AHEAD` | on | Predict and stage the next host MUL_MAT weight. `0` disables. |
| `SM11_STREAM_AHEAD_MIB` | `16` | One-weight ahead slot. `0` leaves host `WILLNEED` only. Fleet arena is 32 MiB so this slot plus the 64 MiB cache still fit G84. |
| `SM11_VRAM_RESERVE_MIB` | `16` | Free VRAM kept for compute when deciding a device mapping |
| `SM11_ARENA_MIB` | `192` | GPU arena size. `nv-sglrun-env.sh` defaults fleet G84 to **32**. |
| `SM11_PAGER_PREFETCH` | `1` | `__builtin_prefetch` on next host tile of the same op |
| `SM11_PAGER_TIMING_PAD` | `0` | Research timing pad |
| `SM11_PAGER_STATS` | `0` | Userspace pager stats at exit |

**Operator:** `kldload gpu-legacy/nvso/nvso.ko` (FreeBSD 15.1+ build per `nvso/README.md`), then `nvsoctl` soft round-trip (no `-n`) before `ngl>0` serve.

**FreeBSD launcher:** `nv-sglrun` + optional `LIBC6_SHIM` — see `scripts/serve.sh`.

## Validation checklist (design vs tree)

| Claim | Status |
|-------|--------|
| HVVRAM device spine is nvso ioctls | **Yes** — ABI 2 in `include/nvso.h` |
| SM11 pager uses nvso for tiles | **Yes** — pin + post + CUDA H2D; nvso does not move GPU bytes |
| nvso performs real GPU↔SSD DMA | **No** — Stage 1 soft only; `NVSO_POST_SOFT` |
| Stage 0 mmap works without nvso | **Yes** — LAYER / named large model |
| Live angel `kldload` recorded in repo | **No** — build note `c3d9834`; host round-trip still operator-verified |
| Graph stream-ahead of the next MUL_MAT weight | **Scored 2026-12-24 (`dfeb10d`)** — unprofiled 768 **13.98** vs CPU **15.07** tok/s (5/6); greedy text ≠ CPU (SM11-R020); `SM11_GPU_MULMAT=1` run **`ahead_ops=0`** — see SM11-TUNING.md |

## Latency variation, emergent behavior, and timing side-channels

(Unchanged — see prior revision.) Pager + mmap + future PEER DMA introduce variable latency; treat stall histograms as sensitive on shared hosts. See [SPARSE-GATHER.md](./SPARSE-GATHER.md), [BENCH.md](./BENCH.md).

## Related

- [HVVRAM-ARCHITECTURE.md](./HVVRAM-ARCHITECTURE.md) — stages 0–4
- [G84-BRIDGE.md](./G84-BRIDGE.md) — nvso ↔ sm11_shim
- [GGML_SM11_REQUIREMENTS.md](../perf/GGML_SM11_REQUIREMENTS.md) — official SM11/HVVRAM contract
- [SM11-TUNING.md](../perf/SM11-TUNING.md) — measurements
- `gpu-legacy/nvso/README.md` — build, smoke, evidence split