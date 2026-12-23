# HVVRAM device pager (ggml-sm11 + nvso)

**Policy:** On FreeBSD, weight tiles bound for the G84 arena should be **accounted through `nvso(4)` ioctls** (`nvso_map`, `nvssd_queue_export`, `nvgpu_dma_post`). Direct `cuMemcpyHtoD` from userspace is a **bring-up fallback** while the soft kmod only bookkeeps (`NVSO_POST_SOFT`) and until Stage 3 peer DMA exists.

This is **not** the proprietary NVIDIA kernel module. HVVRAM lives in the in-tree research module `gpu-legacy/nvso/` → `/dev/nvso0` (ABI 2). Inference still uses Linux-compat **`libcuda`** under **`nv-sglrun`** (+ **`libc6-shim`** when needed).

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

## Mechanism (per `MUL_MAT` tile)

1. **Weights stay host- or NVM-mapped** (Stage 0; see [LAYER.md](./LAYER.md)).
2. **`nvso_client`** ensures domain + queue export + NVM map (`SM11_NVSO=1` default on FreeBSD).
3. Each tile: build `nvgpu_dma_desc` (`NVGPU_DMA_H2D` today; `PEER` later) → **`NVGPU_DMA_POST`**.
4. **Soft kmod today:** ioctl accepts desc, sets `soft_flags=NVSO_POST_SOFT`; **physical copy** still via `sm11_htod` / CUDA until hardware path lands (`nvso_gpu.c` documents this).
5. PTX matmul runs on the GPU arena (`SM11_ARENA_MIB`, default 192).

Pager counters (stderr on `SM11_PAGER_STATS=1` or `GGML_SM11_PAGER_STATS=1`):

| Field | Meaning |
|-------|---------|
| `blocks_staged` | Tiles staged to GPU arena |
| `bytes_staged` | Bytes copied (CUDA path) |
| `prefetch_hits` | Software prefetch hits |
| `stall_ms` | Host/SSD wait before copy |

Kernel soft summaries: `nvso` softc `dma_sum` after each post (see `nvso_gpu.c`).

## Environment

| Variable | Default | Role |
|----------|---------|------|
| `SM11_NVSO` | `1` on FreeBSD, else `0` | Use `/dev/nvso0` ioctl path for tiles |
| `NVSO_DEVICE` | `/dev/nvso0` | nvso control device |
| `NVSO_LBA_COUNT` | large | Exported queue window (bytes/512 LBA geometry) |
| `SM11_HVVVRAM` | `1` | Staged matvec when weight cache misses |
| `SM11_ARENA_MIB` | `192` | GPU arena size |
| `SM11_PAGER_PREFETCH` | `1` | `__builtin_prefetch` on next host tile |
| `SM11_PAGER_TIMING_PAD` | `0` | Research timing pad |
| `SM11_PAGER_STATS` | `0` | Userspace pager stats at exit |

**Operator:** `kldload gpu-legacy/nvso/nvso.ko` (FreeBSD 15.1+ build per `nvso/README.md`), then `nvsoctl` soft round-trip (no `-n`) before `ngl>0` serve.

**FreeBSD launcher:** `nv-sglrun` + optional `LIBC6_SHIM` — see `scripts/serve.sh`.

## Validation checklist (design vs tree)

| Claim | Status |
|-------|--------|
| HVVRAM device spine is nvso ioctls | **Yes** — ABI 2 in `include/nvso.h` |
| SM11 pager uses nvso for tiles | **Partial** — `nvso_client.c` posts descs; CUDA still moves bytes on soft kmod |
| nvso performs real GPU↔SSD DMA | **No** — Stage 1 soft only; `NVSO_POST_SOFT` |
| Stage 0 mmap works without nvso | **Yes** — LAYER / named large model |
| Live angel `kldload` recorded in repo | **No** — build note `c3d9834`; host round-trip still operator-verified |

## Latency variation, emergent behavior, and timing side-channels

(Unchanged — see prior revision.) Pager + mmap + future PEER DMA introduce variable latency; treat stall histograms as sensitive on shared hosts. See [SPARSE-GATHER.md](./SPARSE-GATHER.md), [BENCH.md](./BENCH.md).

## Related

- [HVVRAM-ARCHITECTURE.md](./HVVRAM-ARCHITECTURE.md) — stages 0–4
- [G84-BRIDGE.md](./G84-BRIDGE.md) — nvso ↔ sm11_shim
- `gpu-legacy/nvso/README.md` — build, smoke, evidence split